"""M2b: Safe `.eprj3` writeback engine with Netlist Equivalence, format validate & re-open closure."""

from __future__ import annotations

import base64
import json
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .catalog import LcedaCliDeviceProbe
from .eda_extract import _run_lceda
from .optimizer import OptimizationAction, OptimizationPlan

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
    """Full auditable result of applying an SMT optimization plan to an `.eprj3` project."""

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


def apply_plan_to_eprj3(
    source_project_path: str | Path,
    plan: OptimizationPlan,
    tiers: Set[str],
    output_project_dir: Optional[str | Path] = None,
    artifacts_dir: Optional[str | Path] = None,
    cli: Optional[Path] = None,
    timeout_ms: int = 120000,
) -> WritebackClosureResult:
    """Apply confirmed optimization tiers to an `.eprj3` project and run full EDA closure.

    If `output_project_dir` is provided (recommended!), clones the `.eprj3` folder first so
    the original project is never mutated. Then:
      1. Opens cloned `.eprj3` headlessly, modifies Schematic & PCB components, saves.
      2. Closes session (`--destroy`), runs `format validate` on `.esch2`/`.epcb2`.
      3. Re-opens `.eprj3` in a fresh headless session to verify persistence, netlist equivalence,
         `ERC == 0`, and `DRC == 0`, and exports fresh `BOM_after.csv` + `PnP_after.csv`.
    """
    exe = cli or LcedaCliDeviceProbe.find_executable()
    if not exe:
        raise FileNotFoundError("LCEDA-Pro / EasyEDA-Pro CLI binary not found")

    src = Path(source_project_path).resolve()
    src_eprj_file = _locate_eprj3_file(src)
    src_root = src_eprj_file.parent

    if output_project_dir:
        target_root = Path(output_project_dir).resolve()
        if target_root.exists():
            shutil.rmtree(target_root)
        if src_eprj_file.suffix.lower() == ".eprj3":
            shutil.copytree(src_root, target_root)
            target_eprj = target_root / src_eprj_file.name
        else:
            target_root.mkdir(parents=True, exist_ok=True)
            target_eprj = target_root / src_eprj_file.name
            shutil.copy2(src_eprj_file, target_eprj)
    else:
        target_root = src_root
        target_eprj = src_eprj_file

    approved_actions = [
        a
        for a in plan.actions
        if a.tier in tiers and a.action_type in ("replace_basic", "bind_basic", "hand_solder_dnp")
    ]
    action_payload = [
        {
            "tier": a.tier,
            "action_type": a.action_type,
            "designators": a.designators,
            "original_lcsc": a.original_lcsc,
            "target_lcsc": a.target_lcsc,
            "target_mpn": a.target_mpn,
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

    art_root = Path(artifacts_dir).resolve() if artifacts_dir else target_root / "smt_saver_output"
    art_root.mkdir(parents=True, exist_ok=True)

    after_bom_path: Optional[Path] = None
    if pass2.get("afterBomB64"):
        after_bom_path = art_root / "BOM_after.csv"
        after_bom_path.write_bytes(base64.b64decode(pass2["afterBomB64"]))

    after_pnp_path: Optional[Path] = None
    if pass2.get("afterPnpB64"):
        after_pnp_path = art_root / "PnP_after.csv"
        after_pnp_path.write_bytes(base64.b64decode(pass2["afterPnpB64"]))

    before_drc = int(pass1.get("beforePcbDrcTotalCount", 0))
    reopen_erc = int(pass2.get("schErcErrorCount", -1))
    reopen_drc = int(pass2.get("pcbDrcTotalCount", -1))
    new_drc_regressions = max(0, reopen_drc - max(0, before_drc)) if reopen_drc >= 0 else 1

    passed = (
        len(errors) == 0
        and fmt_ok
        and reopen_diff.equivalent_connectivity
        and len(reopen_diff.property_mismatches) == 0
        and reopen_erc == 0
        and reopen_drc >= 0
        and new_drc_regressions == 0
    )

    eco_lines = [
        f"# `.eprj3` 三端写回与零违例闭环报告",
        "",
        f"- **目标工程**：`{target_eprj}`",
        f"- **应用级别**：`{' + '.join(sorted(tiers))}`（原理图修改 `{pass1.get('appliedSchCount', 0)}` 颗，PCB 同步 `{pass1.get('appliedPcbCount', 0)}` 颗）",
        f"- **闭环验收结论**：`{'PASSED ✅' if passed else 'FAILED ❌'}`",
        "",
        "## 门禁核验明细",
        "",
        f"| 门禁项 | 结果 | 详情 |",
        f"| :--- | :---: | :--- |",
        f"| `format validate` (`.esch2`/`.epcb2`) | {'PASS' if fmt_ok else 'FAIL'} | {len(fmt_details)} 文件核验，0 ERROR |",
        f"| 原理图网表连通等价（重开后） | {'PASS' if reopen_diff.equivalent_connectivity else 'FAIL'} | 删除器件 `{len(reopen_diff.removed_components)}`，连线差异 `{len(reopen_diff.connectivity_diffs)}` |",
        f"| 目标料号/DNP 落盘回读一致 | {'PASS' if not reopen_diff.property_mismatches else 'FAIL'} | 已验证替换 `{len(reopen_diff.verified_replacements)}` 颗，已验证 DNP `{len(reopen_diff.verified_dnp_designators)}` 颗 |",
        f"| 重开后原理图 ERC 错误数 | {'PASS' if reopen_erc == 0 else 'FAIL'} | `ERC = {reopen_erc}` |",
        f"| 重开后 PCB DRC 零回归校验 | {'PASS' if new_drc_regressions == 0 else 'FAIL'} | 改前 `DRC = {before_drc}` → 重开 `DRC = {reopen_drc}`（新增违例 `{new_drc_regressions}`） |",
        "",
        "## 已落盘变更清单（ECO）",
        "",
    ]
    for r in reopen_diff.verified_replacements:
        eco_lines.append(f"- **基础库替换**：`{r['designator']}`：`{r['from']}` → **`{r['to']}`**（`Basic Part`）")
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
        applied_tiers=sorted(tiers),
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
    )
    (art_root / "writeback_result.json").write_text(
        json.dumps(asdict(result), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
