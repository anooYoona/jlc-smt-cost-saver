// Extract BOM, Pick-and-Place, and JLCEDA JSON netlist for all boards in an open EasyEDA Pro session.
// Executed via `LCEDA-Pro invoke --session <sid> --code-file extract_project.js`.
// Read-only with respect to design files; does not save or alter the project.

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

const schematics = (await eda.dmt_Schematic.getAllSchematicsInfo()) || [];
const pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];

const netlists = [];
for (const sch of schematics) {
  if (!sch.page || sch.page.length === 0) continue;
  const pageUuid = sch.page[0].uuid;
  const tabId = await eda.dmt_EditorControl.openDocument(pageUuid);
  if (!tabId || !(await eda.dmt_EditorControl.waitForDocumentReady(tabId))) {
    continue;
  }
  let netText = '';
  try {
    const netFile = await eda.sch_ManufactureData.getNetlistFile('JLCEDA');
    if (netFile) {
      netText = await netFile.text();
    }
  } catch (_e) {
    // Fallback to SCH_Netlist.getNetlist
    try {
      netText = await eda.sch_Netlist.getNetlist('JLCEDA');
    } catch (_e2) {
      netText = '';
    }
  }
  netlists.push({
    schematicName: sch.name || 'Schematic',
    schematicUuid: sch.uuid || '',
    boardUuid: sch.board || '',
    pageCount: sch.page.length,
    netlistJson: netText,
  });
}

const boards = [];
for (const pcb of pcbs) {
  const tabId = await eda.dmt_EditorControl.openDocument(pcb.uuid);
  if (!tabId || !(await eda.dmt_EditorControl.waitForDocumentReady(tabId))) {
    continue;
  }
  let bomB64 = null;
  let pnpB64 = null;
  let pcbNetText = '';
  const errors = [];

  try {
    const bomFile = await eda.pcb_ManufactureData.getBomFile('BOM', 'csv');
    bomB64 = await fileToBase64(bomFile);
  } catch (e) {
    errors.push('BOM: ' + String(e));
  }

  try {
    const pnpFile = await eda.pcb_ManufactureData.getPickAndPlaceFile('PnP', 'csv', 'mm');
    pnpB64 = await fileToBase64(pnpFile);
  } catch (e) {
    errors.push('PnP: ' + String(e));
  }

  try {
    const netFile = await eda.pcb_ManufactureData.getNetlistFile('JLCEDA');
    if (netFile) pcbNetText = await netFile.text();
  } catch (_e) {
    // Schematic netlist covers it
  }

  let pcbCompCount = 0;
  try {
    const pcbComps = await eda.pcb_PrimitiveComponent.getAll();
    pcbCompCount = Array.isArray(pcbComps) ? pcbComps.length : 0;
  } catch (_e) {}

  boards.push({
    pcbName: pcb.name || 'PCB',
    pcbUuid: pcb.uuid || '',
    pcbCompCount,
    bomB64,
    pnpB64,
    pcbNetlistJson: pcbNetText,
    errors,
  });
}

return {
  projectTitle: (curProj && (curProj.friendlyName || curProj.name)) || 'Unknown',
  projectUuid: (curProj && curProj.uuid) || '',
  schematicCount: schematics.length,
  pcbCount: pcbs.length,
  netlists,
  boards,
};
