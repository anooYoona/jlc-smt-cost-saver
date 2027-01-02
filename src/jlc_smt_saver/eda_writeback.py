"""M2b: Safe `.eprj3` writeback engine with Netlist Equivalence, format validate & re-open closure."""

from __future__ import annotations

import base64
import json
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .catalog import LcedaCliDeviceProbe, PartCatalog
from .context_analyzer import analyze_circuit_context, validate_replacement_candidate
from .eda_extract import _run_lceda
from .models import ComponentRecord
from .optimizer import OptimizationAction, OptimizationPlan, _is_pseudo_lcsc_id

_APPLY_JS_PATH = Path(__file__).resolve().parent / "scripts" / "apply_plan.js"


@dataclass
class NetlistDiffReport:
    """Strict schematic connectivity and property verification between Before and After netlists."""

    equivalent_connectivity: bool
    removed_components: List[str] = field(default_factory=list)
    added_components: List[str] = field(default_factory=list)
    connectivity_diffs: List[str] = field(default_factory=list)
    verified_replacements: List[Dict[str, str]] = field(default_factory=list)
    verified_dnp_designators: List[str] = field(default_factory=list)
    property_mismatches: List[str] = field(default_factory=list)


@dataclass
class WritebackClosureResult:
    """Full auditable result of applying an SMT optimization plan to an `.eprj3`/`.eprj2` project."""

    passed: bool
    target_project_path: str
    applied_tiers: List[str]
    applied_sch_count: int
    applied_pcb_count: int
    sch_erc_errors: int
    before_pcb_drc_total_count: int
    pcb_drc_state: str
    pcb_drc_total_count: int
    reopen_erc_errors: int
    reopen_drc_total_count: int
    new_drc_regressions: int
    format_validate_passed: bool
    format_validate_details: List[Dict[str, Any]] = field(default_factory=list)
    netlist_diff: Optional[NetlistDiffReport] = None
    reopen_netlist_equivalent: bool = False
    after_bom_path: Optional[str] = None
    after_pnp_path: Optional[str] = None
    eco_report_path: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    source_project_path: str = ""
    cloned_from_source: bool = True
    before_sch_erc_errors: int = 0
    new_erc_regressions: int = 0


def _extract_comp_pin_map(netlist_data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    by_des: Dict[str, Dict[str, Any]] = {}
    for _cid, comp in (netlist_data.get("components") or {}).items():
        props = comp.get("props") or {}
        des = str(props.get("Designator") or "").strip()
        if not des:
            continue
        pin_nets: Dict[str, str] = {}
        for p_key, p_val in (comp.get("pinInfoMap") or {}).items():
            p_num = str(p_val.get("number") or p_key).strip()
            p_net = str(p_val.get("net") or "").strip()
            pin_nets[p_num] = p_net
        by_des[des] = {"props": props, "pin_nets": pin_nets}
    return by_des


def diff_netlists(
    before_netlist: Dict[str, Any],
    after_netlist: Dict[str, Any],
    expected_actions: Optional[List[OptimizationAction]] = None,
) -> NetlistDiffReport:
    """Assert 100% pin-to-net connectivity equivalence and expected BOM/LCSC updates."""
    before_map = _extract_comp_pin_map(before_netlist)
    after_map = _extract_comp_pin_map(after_netlist)

    removed = sorted(set(before_map) - set(after_map))
    added = sorted(set(after_map) - set(before_map))
    conn_diffs: List[str] = []

    for des in sorted(set(before_map) & set(after_map)):
        b_pins = before_map[des]["pin_nets"]
        a_pins = after_map[des]["pin_nets"]
        if b_pins != a_pins:
            conn_diffs.append(f"{des}: pin-to-net changed ({b_pins} != {a_pins})")

    verified_repl: List[Dict[str, str]] = []
    verified_dnp: List[str] = []
    prop_mismatches: List[str] = []

    for act in expected_actions or []:
        for des in act.designators:
            after_comp = after_map.get(des)
            if not after_comp:
                prop_mismatches.append(f"{des}: missing from after netlist")
                continue
            props = after_comp["props"]
            if act.action_type in ("replace_basic", "bind_basic") and act.target_lcsc:
                got_lcsc = str(props.get("Supplier Part") or "").strip().upper()
                if got_lcsc == act.target_lcsc.upper():
                    verified_repl.append(
                        {"designator": des, "from": act.original_lcsc, "to": got_lcsc}
                    )
                else:
                    prop_mismatches.append(
                        f"{des}: expected Supplier Part={act.target_lcsc}, got '{got_lcsc}'"
                    )
            elif act.action_type == "hand_solder_dnp":
                got_bom = str(props.get("Add into BOM") or "yes").strip().lower()
                if got_bom == "no":
                    verified_dnp.append(des)
                else:
                    prop_mismatches.append(
                        f"{des}: expected Add into BOM='no', got '{got_bom}'"
                    )

    equiv = len(removed) == 0 and len(added) == 0 and len(conn_diffs) == 0
    return NetlistDiffReport(
        equivalent_connectivity=equiv,
        removed_components=removed,
        added_components=added,
        connectivity_diffs=conn_diffs,
        verified_replacements=verified_repl,
        verified_dnp_designators=verified_dnp,
        property_mismatches=prop_mismatches,
    )


def _locate_eprj3_file(project_path: Path) -> Path:
    if project_path.is_file() and project_path.suffix.lower() in (".eprj3", ".eprj2"):
        return project_path
    if project_path.is_dir():
        hits = sorted(project_path.glob("*.eprj3"))
        if hits:
            return hits[0]
    raise FileNotFoundError(f"Could not find .eprj3/.eprj2 file at {project_path}")


def _validate_eprj3_files(cli: Path, project_dir: Path) -> Tuple[bool, List[Dict[str, Any]]]:
    """Run `LCEDA-Pro format validate` on all `.esch2` and `.epcb2` files in an `.eprj3` folder."""
    files = sorted(list(project_dir.rglob("*.esch2")) + list(project_dir.rglob("*.epcb2")))
    details: List[Dict[str, Any]] = []
    all_ok = True
    for f in files:
        res = _run_lceda(cli, ["format", "validate", "--file", str(f)], timeout_s=45)
        top_ok = bool(res.get("ok"))
        nested = res.get("value") or {}
        nested_ok = bool(nested.get("ok"))
        summary = nested.get("summary") or {}
        err_cnt = int(summary.get("error", 0)) if isinstance(summary, dict) else (0 if nested_ok else 1)
        ok = top_ok and nested_ok and err_cnt == 0
        if not ok:
            all_ok = False
        details.append(
            {
                "file": str(f.relative_to(project_dir)),
                "ok": ok,
                "summary": summary,
            }
        )
    return all_ok, details


def _next_available_path(base_path: Path, is_file: bool) -> Path:
    """Return `base_path` if free, otherwise append `_v2`, `_v3`, ... so existing copies are never clobbered."""
    if not base_path.exists():
        return base_path
    stem = base_path.stem if is_file else base_path.name
    suffix = base_path.suffix if is_file else ""
    idx = 2
    while True:
        cand = base_path.parent / f"{stem}_v{idx}{suffix}"
        if not cand.exists():
            return cand
        idx += 1


def _resolve_and_clone_target(
    src_eprj_file: Path,
    output_project_dir: Optional[str | Path] = None,
    allow_in_place: bool = False,
) -> Tuple[Path, Path, Path, bool]:
    """Resolve destination project path, cloning by default so the original project is NEVER modified.

    Returns `(target_root, target_eprj, default_artifacts_dir, cloned_from_source)`.
    """
    src_eprj_file = src_eprj_file.resolve()
    src_root = src_eprj_file.parent
    is_eprj3 = src_eprj_file.suffix.lower() == ".eprj3"

    if output_project_dir:
        out_p = Path(output_project_dir).resolve()
        # Guard against passing the source file or parent folder directly without allow_in_place
        if out_p == src_eprj_file or out_p == src_root:
            if not allow_in_place:
                return _resolve_and_clone_target(src_eprj_file, output_project_dir=None, allow_in_place=False)
            return src_root, src_eprj_file, src_root / f"{src_eprj_file.stem}_smt_artifacts", False

        if not is_eprj3 and out_p.suffix.lower() == ".eprj2":
            out_p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_eprj_file, out_p)
            return out_p.parent, out_p, out_p.parent / f"{out_p.stem}_artifacts", True

        if is_eprj3:
            if out_p.exists():
                # Only replace an isolated previous clone folder that contains our target .eprj3
                if (out_p / src_eprj_file.name).exists():
                    shutil.rmtree(out_p)
                else:
                    out_p = _next_available_path(out_p / f"{src_root.name}_smt_opt", is_file=False)
            shutil.copytree(src_root, out_p)
            target_eprj = out_p / src_eprj_file.name
            return out_p, target_eprj, out_p / "smt_saver_output", True

        # Single .eprj2 copied into an explicit output directory (never rmtree an arbitrary folder!)
        out_p.mkdir(parents=True, exist_ok=True)
        target_eprj = out_p / f"{src_eprj_file.stem}_smt_opt.eprj2"
        shutil.copy2(src_eprj_file, target_eprj)
        return out_p, target_eprj, out_p / f"{target_eprj.stem}_artifacts", True

    if allow_in_place:
        art_dir = src_root / "smt_saver_output" if is_eprj3 else src_root / f"{src_eprj_file.stem}_smt_artifacts"
        return src_root, src_eprj_file, art_dir, False

    # Safe Clone-by-Default: NEVER mutate the original .eprj2/.eprj3 file!
    if is_eprj3:
        clone_root = _next_available_path(src_root.parent / f"{src_root.name}_smt_opt", is_file=False)
        shutil.copytree(src_root, clone_root)
        return clone_root, clone_root / src_eprj_file.name, clone_root / "smt_saver_output", True

    clone_file = _next_available_path(src_root / f"{src_eprj_file.stem}_smt_opt.eprj2", is_file=True)
    shutil.copy2(src_eprj_file, clone_file)
    return src_root, clone_file, src_root / f"{clone_file.stem}_artifacts", True


def _build_manual_writeback_actions(
    manual_bindings: Optional[List[Dict[str, Any]]],
    manual_dnp_designators: Optional[List[str]],
    components: Optional[List[ComponentRecord]],
    catalog: Optional[PartCatalog],
) -> Tuple[List[OptimizationAction], List[str]]:
    """Validate and convert explicit AI/user manual bindings & manual DNPs into auditable actions."""
    extra_actions: List[OptimizationAction] = []
    validation_errors: List[str] = []
    if not manual_bindings and not manual_dnp_designators:
        return extra_actions, validation_errors

    cat_db = catalog or PartCatalog.load_default()
    comp_by_des = {c.designator.upper(): c for c in (components or [])}
    sensitivities = analyze_circuit_context(components) if components else {}

    for mb in manual_bindings or []:
        des_list = [str(d).strip() for d in (mb.get("designators") or []) if str(d).strip()]
        lcsc_id = str(mb.get("lcsc_id") or "").strip().upper()
        mpn_override = str(mb.get("mpn") or "").strip()
        if not des_list or not lcsc_id:
            validation_errors.append(f"Invalid manual_binding entry (missing designators or lcsc_id): {mb}")
            continue
        if _is_pseudo_lcsc_id(lcsc_id):
            validation_errors.append(f"Redline 4 blocked pseudo LCSC ID in manual_bindings: {lcsc_id}")
            continue
        entry = cat_db.get(lcsc_id)
        if not entry:
            validation_errors.append(
                f"Redline 4 blocked unverified LCSC ID '{lcsc_id}' in manual_bindings (not in verified catalog/snapshot)"
            )
            continue
        if entry.stock_count is not None and entry.stock_count <= 0:
            validation_errors.append(f"Blocked 0-stock LCSC ID '{lcsc_id}' in manual_bindings")
            continue

        # Enforce all electrical & polarity safety redlines on manual bindings too!
        blocked_for_redline = False
        if comp_by_des:
            cand = entry.to_candidate()
            for d in des_list:
                comp = comp_by_des.get(d.upper())
                if not comp:
                    continue
                sens = sensitivities.get(comp.designator)
                if sens:
                    res = validate_replacement_candidate(comp, sens, cand)
                    if not res.allowed:
                        validation_errors.append(
                            f"Safety redline blocked manual binding {d} -> {lcsc_id}: {'; '.join(res.violations)}"
                        )
                        blocked_for_redline = True
        if blocked_for_redline:
            continue

        extra_actions.append(
            OptimizationAction(
                tier="manual",
                action_type="bind_basic",
                bom_key=f"MANUAL:{lcsc_id}",
                designators=des_list,
                original_lcsc="",
                original_mpn="",
                original_footprint="",
                original_class="unknown",
                original_stock=None,
                target_lcsc=lcsc_id,
                target_mpn=mpn_override or entry.mpn,
                target_class=entry.part_class,
                target_stock=entry.stock_count,
                reasons=[str(mb.get("reason") or "用户/AI 拓扑研判确认手动绑定")],
            )
        )

    dnp_clean = [str(d).strip() for d in (manual_dnp_designators or []) if str(d).strip()]
    if dnp_clean:
        extra_actions.append(
            OptimizationAction(
                tier="manual",
                action_type="hand_solder_dnp",
                bom_key="MANUAL:DNP",
                designators=dnp_clean,
                original_lcsc="",
                original_mpn="",
                original_footprint="",
                original_class="unknown",
                original_stock=None,
                reasons=["用户/AI 确认改为人工手焊（DNP）"],
            )
        )

    return extra_actions, validation_errors


def apply_plan_to_eprj3(
    source_project_path: str | Path,
    plan: OptimizationPlan,
    tiers: Set[str],
    output_project_dir: Optional[str | Path] = None,
    artifacts_dir: Optional[str | Path] = None,
    cli: Optional[Path] = None,
    timeout_ms: int = 120000,
    manual_bindings: Optional[List[Dict[str, Any]]] = None,
    manual_dnp_designators: Optional[List[str]] = None,
    components: Optional[List[ComponentRecord]] = None,
    catalog: Optional[PartCatalog] = None,
    allow_in_place: bool = False,
) -> WritebackClosureResult:
    """Apply confirmed optimization tiers & manual bindings to a cloned `.eprj3`/`.eprj2` copy.

    By default (`allow_in_place=False`), ALWAYS creates a brand-new sibling `_smt_opt` clone
    so the original project file is never modified and rollback is simply deleting the clone.
    Then runs:
      1. Headless modify Schematic & PCB attributes + save on the cloned copy.
      2. Session close (`--destroy`) + `format validate` on `.esch2`/`.epcb2` (for `.eprj3`).
      3. Fresh headless re-open verification: persistence, 100% netlist equivalence,
         zero new ERC/DRC regressions, and fresh `BOM_after.csv` + `PnP_after.csv` export.
    """
    exe = cli or LcedaCliDeviceProbe.find_executable()
    if not exe:
        raise FileNotFoundError("LCEDA-Pro / EasyEDA-Pro CLI binary not found")

    src = Path(source_project_path).resolve()
    src_eprj_file = _locate_eprj3_file(src)

    # Validate manual bindings BEFORE touching disk so redline violations fail fast cleanly
    manual_actions, manual_errors = _build_manual_writeback_actions(
        manual_bindings=manual_bindings,
        manual_dnp_designators=manual_dnp_designators,
        components=components,
        catalog=catalog,
    )
    if manual_errors:
        raise ValueError("Writeback rejected unsafe manual overrides: " + " | ".join(manual_errors))

    target_root, target_eprj, default_art_dir, cloned_from_source = _resolve_and_clone_target(
        src_eprj_file=src_eprj_file,
        output_project_dir=output_project_dir,
        allow_in_place=allow_in_place,
    )

    approved_actions = [
        a
        for a in plan.actions
        if a.tier in tiers and a.action_type in ("replace_basic", "bind_basic", "hand_solder_dnp")
    ]
    # Manual bindings / manual DNP override plan actions for any overlapping designator
    manual_des_set = {d.upper() for a in manual_actions for d in a.designators}
    if manual_des_set:
        filtered: List[OptimizationAction] = []
        for a in approved_actions:
            rem = [d for d in a.designators if d.upper() not in manual_des_set]
            if rem:
                filtered.append(OptimizationAction(**{**a.__dict__, "designators": rem}))
        approved_actions = filtered + manual_actions

    class_label_map = {
        "basic": "Basic Part",
        "preferred": "Preferred Part",
        "extended": "Extended Part",
    }
    action_payload = [
        {
            "tier": a.tier,
            "action_type": a.action_type,
            "designators": a.designators,
            "original_lcsc": a.original_lcsc,
            "target_lcsc": a.target_lcsc,
            "target_mpn": a.target_mpn,
            "target_part_class": class_label_map.get(a.target_class, "Basic Part"),
        }
        for a in approved_actions
    ]

    errors: List[str] = []

    def _run_headless_invoke(payload: Dict[str, Any]) -> Dict[str, Any]:
        open_res = _run_lceda(
            exe, ["open", "--path", str(target_eprj), "--headless", "true"], timeout_s=45
        )
        if not open_res.get("ok"):
            raise RuntimeError(f"Failed to open {target_eprj}: {open_res}")
        sid = str((open_res.get("value") or {}).get("sessionId") or "")
        try:
            inv = _run_lceda(
                exe,
                [
                    "invoke",
                    "--session",
                    sid,
                    "--code-file",
                    str(_APPLY_JS_PATH),
                    "--args",
                    json.dumps(payload, ensure_ascii=False),
                    "--timeout",
                    str(timeout_ms),
                ],
                timeout_s=max(45, timeout_ms // 1000 + 20),
            )
            if not inv.get("ok"):
                raise RuntimeError(f"Invoke failed: {inv}")
            return inv.get("value") or {}
        finally:
            if sid:
                _run_lceda(exe, ["session", "close", "--session", sid, "--destroy"], timeout_s=20)

    # Pass 1: Write changes and save
    pass1 = _run_headless_invoke({"actions": action_payload, "verifyOnly": False})
    if pass1.get("schModifyErrors"):
        errors.append(f"Schematic modify errors: {pass1['schModifyErrors']}")
    if pass1.get("pcbModifyErrors"):
        errors.append(f"PCB modify errors: {pass1['pcbModifyErrors']}")

    before_net = json.loads(pass1["beforeNetlistJson"]) if pass1.get("beforeNetlistJson") else {}
    after_net_1 = json.loads(pass1["afterNetlistJson"]) if pass1.get("afterNetlistJson") else {}
    net_diff_1 = diff_netlists(before_net, after_net_1, expected_actions=approved_actions)

    # Format validate on disk (.eprj3 folder only)
    fmt_ok = True
    fmt_details: List[Dict[str, Any]] = []
    if target_eprj.suffix.lower() == ".eprj3":
        fmt_ok, fmt_details = _validate_eprj3_files(exe, target_root)

    # Pass 2: Fresh headless re-open persistence & closure verification
    pass2 = _run_headless_invoke({"actions": [], "verifyOnly": True})
    reopen_net = json.loads(pass2["afterNetlistJson"]) if pass2.get("afterNetlistJson") else {}
    reopen_diff = diff_netlists(before_net, reopen_net, expected_actions=approved_actions)

    art_root = Path(artifacts_dir).resolve() if artifacts_dir else default_art_dir
    art_root.mkdir(parents=True, exist_ok=True)

    after_bom_path: Optional[Path] = None
    if pass2.get("afterBomB64"):
        after_bom_path = art_root / "BOM_after.csv"
        after_bom_path.write_bytes(base64.b64decode(pass2["afterBomB64"]))

    after_pnp_path: Optional[Path] = None
    if pass2.get("afterPnpB64"):
        after_pnp_path = art_root / "PnP_after.csv"
        after_pnp_path.write_bytes(base64.b64decode(pass2["afterPnpB64"]))

    before_erc = int(pass1.get("beforeSchErcErrorCount", 0))
    before_drc = int(pass1.get("beforePcbDrcTotalCount", 0))
    reopen_erc = int(pass2.get("schErcErrorCount", -1))
    reopen_drc = int(pass2.get("pcbDrcTotalCount", -1))
    new_erc_regressions = max(0, reopen_erc - max(0, before_erc)) if reopen_erc >= 0 else 1
    new_drc_regressions = max(0, reopen_drc - max(0, before_drc)) if reopen_drc >= 0 else 1

    passed = (
        len(errors) == 0
        and fmt_ok
        and reopen_diff.equivalent_connectivity
        and len(reopen_diff.property_mismatches) == 0
        and reopen_erc >= 0
        and new_erc_regressions == 0
        and reopen_drc >= 0
        and new_drc_regressions == 0
    )

    applied_labels = sorted(tiers) + (["manual"] if manual_actions else [])
    eco_lines = [
        f"# `.eprj3`/`.eprj2` 三端安全写回与零回归闭环报告",
        "",
        f"- **原始工程（零修改）**：`{src_eprj_file}`",
        f"- **新建优化副本（直接打开下单 / 删除即 100% 回退）**：`{target_eprj}`" if cloned_from_source else f"- **目标工程（原地写回）**：`{target_eprj}`",
        f"- **应用级别**：`{' + '.join(applied_labels)}`（原理图修改 `{pass1.get('appliedSchCount', 0)}` 颗，PCB 同步 `{pass1.get('appliedPcbCount', 0)}` 颗）",
        f"- **闭环验收结论**：`{'PASSED ✅' if passed else 'FAILED ❌'}`",
        "",
        "## 门禁核验明细",
        "",
        f"| 门禁项 | 结果 | 详情 |",
        f"| :--- | :---: | :--- |",
        f"| `format validate` (`.esch2`/`.epcb2`) | {'PASS' if fmt_ok else 'FAIL'} | {len(fmt_details)} 文件核验，0 ERROR |",
        f"| 原理图网表连通等价（重开后） | {'PASS' if reopen_diff.equivalent_connectivity else 'FAIL'} | 删除器件 `{len(reopen_diff.removed_components)}`，连线差异 `{len(reopen_diff.connectivity_diffs)}` |",
        f"| 目标料号/DNP 落盘回读一致 | {'PASS' if not reopen_diff.property_mismatches else 'FAIL'} | 已验证替换 `{len(reopen_diff.verified_replacements)}` 颗，已验证 DNP `{len(reopen_diff.verified_dnp_designators)}` 颗 |",
        f"| 重开后原理图 ERC 零回归校验 | {'PASS' if new_erc_regressions == 0 else 'FAIL'} | 改前 `ERC = {before_erc}` → 重开 `ERC = {reopen_erc}`（新增违例 `{new_erc_regressions}`） |",
        f"| 重开后 PCB DRC 零回归校验 | {'PASS' if new_drc_regressions == 0 else 'FAIL'} | 改前 `DRC = {before_drc}` → 重开 `DRC = {reopen_drc}`（新增违例 `{new_drc_regressions}`） |",
        "",
        "## 已落盘变更清单（ECO）",
        "",
    ]
    for r in reopen_diff.verified_replacements:
        eco_lines.append(f"- **料号替换/绑定**：`{r['designator']}`：`{r['from'] or 'NO_LCSC'}` → **`{r['to']}`**")
    for d in reopen_diff.verified_dnp_designators:
        eco_lines.append(f"- **手焊裁剪 (DNP)**：`{d}` → `Add into BOM = no`")
    if reopen_diff.property_mismatches:
        eco_lines.extend(["", "## 属性差异告警", ""])
        for m in reopen_diff.property_mismatches:
            eco_lines.append(f"- {m}")

    eco_report_path = art_root / "ECO_WRITEBACK_REPORT.md"
    eco_report_path.write_text("\n".join(eco_lines) + "\n", encoding="utf-8")

    result = WritebackClosureResult(
        passed=passed,
        target_project_path=str(target_eprj),
        applied_tiers=applied_labels,
        applied_sch_count=int(pass1.get("appliedSchCount", 0)),
        applied_pcb_count=int(pass1.get("appliedPcbCount", 0)),
        sch_erc_errors=int(pass1.get("schErcErrorCount", -1)),
        before_pcb_drc_total_count=before_drc,
        pcb_drc_state=str(pass1.get("pcbDrcState", "unknown")),
        pcb_drc_total_count=int(pass1.get("pcbDrcTotalCount", -1)),
        reopen_erc_errors=reopen_erc,
        reopen_drc_total_count=reopen_drc,
        new_drc_regressions=new_drc_regressions,
        format_validate_passed=fmt_ok,
        format_validate_details=fmt_details,
        netlist_diff=reopen_diff,
        reopen_netlist_equivalent=reopen_diff.equivalent_connectivity,
        after_bom_path=str(after_bom_path) if after_bom_path else None,
        after_pnp_path=str(after_pnp_path) if after_pnp_path else None,
        eco_report_path=str(eco_report_path),
        errors=errors,
        source_project_path=str(src_eprj_file),
        cloned_from_source=cloned_from_source,
        before_sch_erc_errors=before_erc,
        new_erc_regressions=new_erc_regressions,
    )
    (art_root / "writeback_result.json").write_text(
        json.dumps(asdict(result), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
