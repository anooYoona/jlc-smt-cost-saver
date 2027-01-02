// M2b: Safe Schematic + PCB writeback of confirmed SMT optimization actions via LCEDA-Pro CLI.
// Invoked with: LCEDA-Pro invoke --session <sid> --code-file apply_plan.js --args '{"actions":[...]}'
// Guarantees: preserves all wires, pads, routing, and footprints; updates supplierId/MPN/Class or addIntoBom.

const args = (typeof __CLI__ !== 'undefined' && __CLI__ && __CLI__.args) ? __CLI__.args : {};
const actions = Array.isArray(args.actions) ? args.actions : [];
const verifyOnly = Boolean(args.verifyOnly);

const deadline = Date.now() + 20000;
let curProj = null;
while (Date.now() < deadline) {
  curProj = await eda.dmt_Project.getCurrentProjectInfo();
  const state = await eda.dmt_Project.getReadyState(curProj ? curProj.uuid : undefined);
  if (curProj && state === 'ready') break;
  await new Promise((r) => setTimeout(r, 250));
}
await eda.dmt_Project.waitForReady(curProj ? curProj.uuid : undefined, 20000);

async function fileToBase64(fileObj) {
  if (!fileObj) return null;
  const buf = await fileObj.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

async function readNetlistText() {
  try {
    const f = await eda.sch_ManufactureData.getNetlistFile('JLCEDA');
    if (f) return await f.text();
  } catch (_e) {}
  try {
    return (await eda.sch_Netlist.getNetlist('JLCEDA')) || '';
  } catch (_e2) {
    return '';
  }
}

// Build fast designator -> action lookup
const actionByDesignator = {};
for (const act of actions) {
  const desList = Array.isArray(act.designators) ? act.designators : [];
  for (const d of desList) {
    actionByDesignator[String(d).trim()] = act;
  }
}

const schematics = (await eda.dmt_Schematic.getAllSchematicsInfo()) || [];
if (schematics.length === 0 || !schematics[0].page || schematics[0].page.length === 0) {
  throw new Error('No schematic pages found in project');
}

const sch = schematics[0];
let beforeNetlistJson = '';
let afterNetlistJson = '';
const appliedSch = [];
const schModifyErrors = [];

// Open first page to snapshot BEFORE netlist & BEFORE schematic ERC baseline
const firstPageTab = await eda.dmt_EditorControl.openDocument(sch.page[0].uuid);
if (!firstPageTab || !(await eda.dmt_EditorControl.waitForDocumentReady(firstPageTab))) {
  throw new Error('Schematic page failed to open: ' + sch.page[0].uuid);
}
beforeNetlistJson = await readNetlistText();
const beforeSchDrcItems = (await eda.sch_Drc.check(true, false, true)) || [];
const beforeSchErrors = beforeSchDrcItems.filter((item) => {
  const t = typeof item === 'object' && item ? String(item.type || item.severity || '') : '';
  return t === 'error' || t === 'fatalError';
});

if (!verifyOnly && actions.length > 0) {
  for (const page of sch.page) {
    const tabId = await eda.dmt_EditorControl.openDocument(page.uuid);
    if (!tabId || !(await eda.dmt_EditorControl.waitForDocumentReady(tabId))) {
      continue;
    }
    const schComps = (await eda.sch_PrimitiveComponent.getAll()) || [];
    let pageChanged = false;
    for (const comp of schComps) {
      const des = comp.getState_Designator ? String(comp.getState_Designator() || '').trim() : '';
      const act = actionByDesignator[des];
      if (!act) continue;
      const primId = comp.getState_PrimitiveId();
      try {
        if (act.action_type === 'hand_solder_dnp') {
          await eda.sch_PrimitiveComponent.modify(primId, { addIntoBom: false });
          const refreshed = await eda.sch_PrimitiveComponent.get(primId);
          appliedSch.push({
            designator: des,
            action_type: 'hand_solder_dnp',
            addIntoBom: refreshed ? refreshed.getState_AddIntoBom() : null,
          });
          pageChanged = true;
        } else if ((act.action_type === 'replace_basic' || act.action_type === 'bind_basic') && act.target_lcsc) {
          // Use typed first-class fields so LCEDA-Pro updates existing ATTR atoms
          // without emitting incomplete custom ATTR records in .esch2.
          const patch = {
            supplier: 'LCSC',
            supplierId: String(act.target_lcsc),
          };
          if (act.target_mpn) {
            patch.manufacturerId = String(act.target_mpn);
          }
          await eda.sch_PrimitiveComponent.modify(primId, patch);
          const refreshed = await eda.sch_PrimitiveComponent.get(primId);
          appliedSch.push({
            designator: des,
            action_type: 'replace_basic',
            supplierId: refreshed ? refreshed.getState_SupplierId() : null,
            manufacturerId: refreshed ? refreshed.getState_ManufacturerId() : null,
          });
          pageChanged = true;
        }
      } catch (e) {
        schModifyErrors.push({ designator: des, error: String(e) });
      }
    }
    if (pageChanged) {
      await eda.sch_Document.save();
    }
  }
}

// Re-check schematic netlist & ERC
const finalSchTab = await eda.dmt_EditorControl.openDocument(sch.page[0].uuid);
if (finalSchTab) {
  await eda.dmt_EditorControl.waitForDocumentReady(finalSchTab);
}
afterNetlistJson = await readNetlistText();

const schDrcItems = (await eda.sch_Drc.check(true, false, true)) || [];
const schErrors = schDrcItems.filter((item) => {
  const t = typeof item === 'object' && item ? String(item.type || item.severity || '') : '';
  return t === 'error' || t === 'fatalError';
});

// Synchronize PCB attributes & run DRC + fresh BOM/PnP export
const pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];
const appliedPcb = [];
const pcbModifyErrors = [];
let pcbDrcState = 'no_pcb';
let beforePcbDrcTotalCount = 0;
let pcbDrcTotalCount = 0;
let pcbDrcGroups = [];
let afterBomB64 = null;
let afterPnpB64 = null;
let pcbName = '';

if (pcbs.length > 0) {
  const pcb = pcbs[0];
  pcbName = pcb.name || 'PCB1';
  const pcbTabId = await eda.dmt_EditorControl.openDocument(pcb.uuid);
  if (!pcbTabId || !(await eda.dmt_EditorControl.waitForDocumentReady(pcbTabId))) {
    throw new Error('PCB document failed to open: ' + pcb.uuid);
  }

  // Record BEFORE PCB DRC baseline so we guarantee 0 new DRC regressions on any existing board
  const beforeDrcRes = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
  beforePcbDrcTotalCount =
    beforeDrcRes && typeof beforeDrcRes.totalCount === 'number' ? beforeDrcRes.totalCount : -1;

  if (!verifyOnly && actions.length > 0) {
    const pcbComps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
    let pcbChanged = false;
    for (const comp of pcbComps) {
      const des = comp.getState_Designator ? String(comp.getState_Designator() || '').trim() : '';
      const act = actionByDesignator[des];
      if (!act) continue;
      const primId = comp.getState_PrimitiveId();
      try {
        if (act.action_type === 'hand_solder_dnp') {
          await eda.pcb_PrimitiveComponent.modify(primId, { addIntoBom: false });
          const refreshed = await eda.pcb_PrimitiveComponent.get(primId);
          appliedPcb.push({
            designator: des,
            action_type: 'hand_solder_dnp',
            addIntoBom: refreshed ? refreshed.getState_AddIntoBom() : null,
          });
          pcbChanged = true;
        } else if ((act.action_type === 'replace_basic' || act.action_type === 'bind_basic') && act.target_lcsc) {
          const patch = {
            supplier: 'LCSC',
            supplierId: String(act.target_lcsc),
            otherProperty: { 'JLCPCB Part Class': String(act.target_part_class || 'Basic Part') },
          };
          if (act.target_mpn) {
            patch.manufacturerId = String(act.target_mpn);
          }
          await eda.pcb_PrimitiveComponent.modify(primId, patch);
          const refreshed = await eda.pcb_PrimitiveComponent.get(primId);
          appliedPcb.push({
            designator: des,
            action_type: 'replace_basic',
            supplierId: refreshed ? refreshed.getState_SupplierId() : null,
            manufacturerId: refreshed ? refreshed.getState_ManufacturerId() : null,
          });
          pcbChanged = true;
        }
      } catch (e) {
        pcbModifyErrors.push({ designator: des, error: String(e) });
      }
    }
    if (pcbChanged) {
      await eda.pcb_Document.save();
    }
  }

  const drcRes = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
  pcbDrcState = drcRes ? String(drcRes.state || 'unknown') : 'unknown';
  pcbDrcTotalCount = drcRes && typeof drcRes.totalCount === 'number' ? drcRes.totalCount : -1;
  pcbDrcGroups = (drcRes && Array.isArray(drcRes.groups)) ? drcRes.groups : [];

  try {
    const bomFile = await eda.pcb_ManufactureData.getBomFile('BOM_after', 'csv');
    afterBomB64 = await fileToBase64(bomFile);
  } catch (_e) {}

  try {
    const pnpFile = await eda.pcb_ManufactureData.getPickAndPlaceFile('PnP_after', 'csv', 'mm');
    afterPnpB64 = await fileToBase64(pnpFile);
  } catch (_e) {}
}

return {
  projectTitle: (curProj && (curProj.friendlyName || curProj.name)) || '',
  pcbName,
  verifyOnly,
  appliedSchCount: appliedSch.length,
  appliedPcbCount: appliedPcb.length,
  appliedSch,
  appliedPcb,
  schModifyErrors,
  pcbModifyErrors,
  beforeSchErcErrorCount: beforeSchErrors.length,
  schErcErrorCount: schErrors.length,
  beforePcbDrcTotalCount,
  pcbDrcState,
  pcbDrcTotalCount,
  pcbDrcGroups,
  beforeNetlistJson,
  afterNetlistJson,
  afterBomB64,
  afterPnpB64,
};
