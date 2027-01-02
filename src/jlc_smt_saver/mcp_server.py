"""Zero-dependency Model Context Protocol (MCP) stdio server for JLC SMT Cost Saver.

Exposes JLC SMT Cost Saver's deterministic engineering engine and `.eprj3` closed-loop
writeback as standard MCP Tools & Resources over JSON-RPC 2.0 stdio transport, enabling
direct integration with Google Antigravity, Claude Code, Codex, Trae, Cursor, DSH,
QoderWork, WorkBuddy, and JLCEDA's dedicated Agent.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, TextIO, Tuple

from .agent import extract_local_topology
from .catalog import JlcpcbSmtClient, LcedaCliDeviceProbe, PartCatalog
from .context_analyzer import analyze_circuit_context
from .cost_engine import build_what_if_scenarios, simulate_quantities
from .eda_extract import extract_project_boards
from .eda_writeback import apply_plan_to_eprj3
from .models import ComponentRecord
from .optimizer import build_optimization_plan
from .parsers import load_board_components
from .pcb_flip import analyze_flip_feasibility
from .rules import DEFAULT_RULES, SmtRuleConfig
from .specs import normalize_package, parse_passive_si

SERVER_NAME = "jlc-smt-cost-saver"
SERVER_VERSION = "0.2.0"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

_BOARD_INPUT_PROPS: Dict[str, Any] = {
    "project": {"type": "string", "description": "Path to EasyEDA Pro project (.eprj3 or .eprj2)"},
    "board_index": {"type": "integer", "description": "Board index for multi-PCB projects (default: 0)"},
    "bom": {"type": "string", "description": "Path to EasyEDA Pro BOM CSV/TSV"},
    "pnp": {"type": "string", "description": "Path to EasyEDA Pro PnP CSV/TSV"},
    "netlist": {"type": "string", "description": "Path to EasyEDA Pro netlist.json"},
    "rules": {"type": "string", "description": "Optional custom calibrated rules JSON path"},
    "snapshot": {"type": "string", "description": "Optional custom Basic Parts snapshot JSON path"},
    "online": {"type": "boolean", "description": "Refresh real-time stock & prices via JLCPCB SMT API (default: false)"},
}


MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "jlc_smt_doctor",
        "description": "Check local LCEDA-Pro CLI availability and return the active calibrated domestic JLC SMT pricing rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "rules": {"type": "string", "description": "Optional custom rules JSON path"},
            },
            "required": [],
        },
    },
    {
        "name": "jlc_smt_analyze_board",
        "description": "Parse a JLCEDA Pro project (.eprj3/.eprj2) or BOM/PnP/Netlist, detect electrical redlines (20V PD, FB, ISENSE, XTAL, NTC, unknown VIN), and compute what-if cost scenarios.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_BOARD_INPUT_PROPS,
                "qty": {"type": "integer", "minimum": 2, "description": "Board assembly quantity (>= 2, default: 5)"},
                "board_area_cm2": {"type": "number", "description": "Single-board area in cm^2 for JLCEDA >1m^2 half-price pad discount"},
                "non_jlceda": {"type": "boolean", "description": "Set true if board was not designed in JLCEDA Pro"},
            },
            "required": [],
        },
    },
    {
        "name": "jlc_smt_optimize_bom",
        "description": "Run the 4-tier (green/yellow/blue/red) SMT cost optimizer with domestic JLC 3-side assembly matrix (top_only / bottom_only / both), calibrated Economic vs Standard breakdown, missing-LCSC Basic auto-binding, and Value/MPN conflict guard. Check `pending_ai_investigations` in the response: if conflicts, missing-LCSC parts, or double-sided SMD appear, proactively follow up with `jlc_smt_inspect_topology` and `jlc_smt_check_flip_space` before replying to the user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_BOARD_INPUT_PROPS,
                "qty": {"type": "integer", "minimum": 2, "description": "Board assembly quantity (>= 2, default: 5)"},
                "allow_plugin_dnp": {"type": "boolean", "description": "Allow moving through-hole plugins to hand-solder DNP (default: true)"},
                "board_area_cm2": {"type": "number", "description": "Single-board area in cm^2"},
                "non_jlceda": {"type": "boolean", "description": "Set true if board was not designed in JLCEDA Pro"},
            },
            "required": [],
        },
    },
    {
        "name": "jlc_smt_inspect_topology",
        "description": "Extract 2-hop schematic netlist neighborhood (pins, connected nets, neighbor components & pin names) for target designators to resolve Value/MPN conflicts (e.g. MOSFET gate pulldown 10K vs 47R), LED polarity, and circuit roles.",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_BOARD_INPUT_PROPS,
                "designators": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Designators to inspect, e.g. ['R2', 'R4', 'LED1']",
                },
            },
            "required": ["designators"],
        },
    },
    {
        "name": "jlc_smt_check_flip_space",
        "description": "Search top-side free Courtyard space (.epcb2 or PnP fallback) for bottom-side SMD parts and output structured AI whole-board review clues.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "epcb2": {"type": "string", "description": "Direct path to .epcb2 file for exact Courtyard flip search"},
                "project": {"type": "string", "description": "Path to .eprj3 or .eprj2 project"},
                "board_index": {"type": "integer", "description": "Board index (default: 0)"},
                "bom": {"type": "string", "description": "Optional BOM CSV/TSV"},
                "pnp": {"type": "string", "description": "Optional PnP CSV/TSV"},
                "netlist": {"type": "string", "description": "Optional netlist.json"},
                "clearance_mm": {"type": "number", "description": "Minimum top-side clearance in mm (default: 0.6)"},
            },
            "required": [],
        },
    },
    {
        "name": "jlc_smt_simulate_quantities",
        "description": "Compare Economic vs Standard SMT cost crossover across multiple board quantities (each >= 2).",
        "inputSchema": {
            "type": "object",
            "properties": {
                **_BOARD_INPUT_PROPS,
                "qtys": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 2},
                    "description": "Quantities to simulate, e.g. [2, 5, 20, 50, 100]",
                },
                "exclude_plugins": {"type": "boolean", "description": "Exclude through-hole plugins (DNP), default: true"},
                "board_area_cm2": {"type": "number", "description": "Single-board area in cm^2"},
                "non_jlceda": {"type": "boolean", "description": "Set true if board was not designed in JLCEDA Pro"},
            },
            "required": [],
        },
    },
    {
        "name": "jlc_smt_lookup_basic_parts",
        "description": "Query verified high-stock JLC Basic/Preferred parts from the built-in 117-part snapshot (prevents fabricated LCSC C-codes).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "Part category: R, C, L, D, LED, Q, U"},
                "package": {"type": "string", "description": "Footprint/package: 0603, R0603, C0603, LED-0805, SOT-23-3, etc."},
                "value": {"type": "string", "description": "Passive nominal value, e.g. 10K, 47R, 100nF"},
                "keyword": {"type": "string", "description": "Substring filter on MPN, description, or LCSC ID"},
                "snapshot": {"type": "string", "description": "Optional custom snapshot JSON path"},
            },
            "required": [],
        },
    },
    {
        "name": "jlc_smt_apply_writeback",
        "description": "Safely clone a .eprj3/.eprj2 project into a NEW sibling `_smt_opt` copy (NEVER mutates the original file so rollback is simply deleting the copy!), write back approved tiers (green/yellow/blue) plus optional AI/user-confirmed `manual_bindings` (redline-validated!) and `manual_dnp_designators`, verify format validate + cold-reopen netlist equivalence + zero new ERC/DRC regressions, and export ready-to-upload `BOM_after.csv` + `PnP_after.csv` + `ECO_WRITEBACK_REPORT.md`.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Path to source .eprj3 or .eprj2 project (original file is NEVER modified)"},
                "board_index": {"type": "integer", "description": "Board index (default: 0)"},
                "out_project": {"type": "string", "description": "Optional destination path/folder for the cloned optimized copy (default: auto sibling `<name>_smt_opt.eprj2` or `<folder>_smt_opt/`)"},
                "artifacts_dir": {"type": "string", "description": "Optional directory to save ECO report and optimized BOM/PnP"},
                "tiers": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["green", "yellow", "blue"]},
                    "description": "Approved tiers to write back (default: ['green','yellow','blue'])",
                },
                "manual_bindings": {
                    "type": "array",
                    "description": "Optional user-confirmed manual LCSC bindings (e.g. topology-resolved conflict resistors or chosen LED colors), validated against catalog & safety redlines.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "designators": {"type": "array", "items": {"type": "string"}},
                            "lcsc_id": {"type": "string"},
                            "mpn": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["designators", "lcsc_id"],
                    },
                },
                "manual_dnp_designators": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional extra designators confirmed for hand-solder DNP (e.g. ['U3'] for plug-in dev board modules)",
                },
                "qty": {"type": "integer", "minimum": 2, "description": "Assembly quantity (>= 2, default: 5)"},
                "rules": {"type": "string", "description": "Optional custom rules JSON path"},
                "snapshot": {"type": "string", "description": "Optional custom snapshot JSON path"},
                "online": {"type": "boolean", "description": "Refresh stock/prices online before planning"},
            },
            "required": ["project"],
        },
    },
]


MCP_RESOURCES: List[Dict[str, Any]] = [
    {
        "uri": "jlc-smt://rules/cn-calibrated",
        "name": "JLC CN SMT Calibrated Rules",
        "description": "Official domestic JLC SMT calibrated fee ruleset (jlc-cn-calibrated-202612, ¥0.00 error vs checkout PDFs).",
        "mimeType": "application/json",
    },
    {
        "uri": "jlc-smt://guide/redlines",
        "name": "7 Non-Negotiable SMT Safety Redlines (SKILL.md)",
        "description": "Core engineering safety redlines and AI Agent workflow instructions for JLC SMT Cost Saver.",
        "mimeType": "text/markdown",
    },
]


def _load_rules(rules_path: Optional[str]) -> SmtRuleConfig:
    return SmtRuleConfig.from_json_file(rules_path) if rules_path else DEFAULT_RULES


def _require_min_qty(raw: Any, default: int = 5) -> int:
    val = default if raw is None else int(raw)
    if val < 2:
        raise ValueError(f"嘉立创 SMT 最低支持 2 片起贴，qty 不能低于 2（收到 {val}）")
    return val


def _load_components(args: Dict[str, Any]) -> Tuple[List[ComponentRecord], str]:
    project = args.get("project")
    if project:
        proj_path = Path(str(project))
        with tempfile.TemporaryDirectory(prefix="jlc_smt_mcp_extract_") as td:
            boards = extract_project_boards(project_path=proj_path, output_dir=td)
            if not boards:
                raise RuntimeError(f"No PCB boards extracted from {proj_path}")
            idx = int(args.get("board_index") or 0)
            if idx < 0 or idx >= len(boards):
                raise IndexError(f"board_index {idx} out of range (found {len(boards)} board(s))")
            b = boards[idx]
            comps = load_board_components(b.bom_path, b.pnp_path, b.netlist_path)
            return comps, f"{b.project_title} / {b.board_name}"

    bom, pnp, netlist = args.get("bom"), args.get("pnp"), args.get("netlist")
    if not any([bom, pnp, netlist]):
        raise ValueError("Provide 'project' (.eprj3/.eprj2) or at least one of 'bom', 'pnp', 'netlist'")
    comps = load_board_components(bom_path=bom, pnp_path=pnp, netlist_path=netlist)
    label = Path(str(bom or netlist or pnp)).parent.name
    return comps, label


def dispatch_mcp_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Execute one MCP tool deterministically and return structured dict output."""
    args = args or {}

    if name == "jlc_smt_doctor":
        rules = _load_rules(args.get("rules"))
        return {
            "doctor": LcedaCliDeviceProbe.check_doctor(),
            "rules": rules.to_dict(),
        }

    if name == "jlc_smt_lookup_basic_parts":
        catalog = PartCatalog.load_default(args.get("snapshot"))
        cat = str(args.get("category") or "").strip().upper()
        pkg_raw = str(args.get("package") or "").strip()
        val_raw = str(args.get("value") or "").strip()
        kw = str(args.get("keyword") or "").strip().upper()
        pkg_norm = normalize_package(pkg_raw, category=cat) if pkg_raw else ""
        val_si = parse_passive_si(cat or "R", val_raw) if val_raw else None
        matches: List[Dict[str, Any]] = []
        for e in catalog.entries.values():
            if e.part_class not in ("basic", "preferred"):
                continue
            if e.stock_count is not None and e.stock_count <= 0:
                continue
            if cat and e.category.upper() != cat:
                continue
            if pkg_norm and e.package_norm and e.package_norm.upper() != pkg_norm.upper():
                continue
            if val_si is not None:
                if e.value_si is None or abs(e.value_si - val_si) > max(1e-15, abs(val_si) * 1e-3):
                    continue
            if kw:
                blob = f"{e.lcsc_id} {e.mpn} {e.description} {e.raw_footprint}".upper()
                if kw not in blob:
                    continue
            matches.append(
                {
                    "lcsc_id": e.lcsc_id,
                    "part_class": e.part_class,
                    "category": e.category,
                    "package": e.package_norm,
                    "mpn": e.mpn,
                    "value_si": e.value_si,
                    "voltage_rating_v": e.voltage_rating_v,
                    "tolerance_pct": e.tolerance_pct,
                    "dielectric": e.dielectric,
                    "pin_names": e.pin_names,
                    "stock_count": e.stock_count,
                    "unit_price_cny": e.unit_price_cny,
                    "description": e.description,
                }
            )
            if len(matches) >= 20:
                break
        return {"total_matches": len(matches), "matches": matches}

    if name == "jlc_smt_analyze_board":
        qty = _require_min_qty(args.get("qty"), 5)
        comps, label = _load_components(args)
        rules = _load_rules(args.get("rules"))
        catalog = PartCatalog.load_default(args.get("snapshot"))
        live_client = JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json")) if args.get("online") else None
        catalog.enrich_components(comps, live_client=live_client)
        sens = analyze_circuit_context(comps)
        scenarios = build_what_if_scenarios(
            comps,
            qty=qty,
            rules=rules,
            board_area_cm2=args.get("board_area_cm2"),
            is_jlceda_design=not bool(args.get("non_jlceda", False)),
        )
        protected = [asdict(s) for s in sens.values() if s.is_protected]
        return {
            "board": label,
            "rule_version": rules.rule_version,
            "qty": qty,
            "component_count": len(comps),
            "unique_bom_types": len({c.bom_key for c in comps}),
            "protected_component_count": len(protected),
            "scenarios": [asdict(sc) for sc in scenarios],
            "protected_components": protected,
        }

    if name == "jlc_smt_optimize_bom":
        qty = _require_min_qty(args.get("qty"), 5)
        comps, label = _load_components(args)
        rules = _load_rules(args.get("rules"))
        catalog = PartCatalog.load_default(args.get("snapshot"))
        live_client = JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json")) if args.get("online") else None
        plan = build_optimization_plan(
            comps,
            qty=qty,
            rules=rules,
            catalog=catalog,
            live_client=live_client,
            allow_plugin_dnp=bool(args.get("allow_plugin_dnp", True)),
            board_area_cm2=args.get("board_area_cm2"),
            is_jlceda_design=not bool(args.get("non_jlceda", False)),
        )
        payload = asdict(plan)
        payload["board"] = label
        payload["protected_items"] = [
            {
                "designators": a.designators,
                "lcsc_id": a.original_lcsc or "NO_LCSC",
                "mpn": a.original_mpn,
                "tier": a.tier,
                "protection_tags": a.protection_tags,
                "reasons": a.reasons,
            }
            for a in plan.protected_actions()
        ]
        payload["quote_semantics_note"] = (
            "报价口径说明（严禁重复扣减）：side_comparisons 中 "
            "before_total = 仅切换贴片面、原样保留全部直插插件与器件的总价；"
            "after_safe_total = 已应用绿灯+蓝灯（直插插件改手焊 DNP 的省钱已计入此价，切勿再重复扣减插件费）；"
            "after_full_total = 已应用绿灯+黄灯+蓝灯的总价。"
            "单面与双面的工程费/钢网费请以对应行的 before_setup_fee / before_stencil_fee 为准。"
        )
        topo_targets: List[str] = []
        for a in plan.actions_by_tier("red"):
            joined_reasons = " ".join(a.reasons)
            if (
                "参数冲突" in joined_reasons
                or "缺失" in joined_reasons
                or not a.original_lcsc
            ):
                for d in a.designators:
                    if d not in topo_targets:
                        topo_targets.append(d)
        is_double_sided = (
            plan.baseline_standard.smd_top_count > 0
            and plan.baseline_standard.smd_bottom_count > 0
        )
        if topo_targets or is_double_sided:
            steps: List[str] = []
            if topo_targets:
                steps.append(
                    f"请主动调用 jlc_smt_inspect_topology(designators={topo_targets}) 追踪 2-hop 网表拓扑，给出有电路依据的选型/手焊结论，不要直接把参数冲突或模组缺编甩回给用户"
                )
            if is_double_sided:
                steps.append(
                    "检测到双面贴片，请主动调用 jlc_smt_check_flip_space 评估背面器件正面空位，并结合整板用途判断背面件该翻面还是保留原布局走只贴顶层+手焊"
                )
            payload["pending_ai_investigations"] = {
                "topology_designators": topo_targets,
                "needs_flip_check": is_double_sided,
                "guidance": "；".join(steps) + "。",
            }
        return payload

    if name == "jlc_smt_inspect_topology":
        des_list = [str(d) for d in (args.get("designators") or [])]
        if not des_list:
            raise ValueError("'designators' must be a non-empty list of component designators")
        comps, label = _load_components(args)
        topo = extract_local_topology(comps, des_list)
        topo["board"] = label
        return topo

    if name == "jlc_smt_check_flip_space":
        comps: List[ComponentRecord] = []
        label = ""
        if any(args.get(k) for k in ("project", "bom", "pnp", "netlist")):
            comps, label = _load_components(args)
        epcb2 = args.get("epcb2")
        if not comps and not epcb2:
            raise ValueError("Provide 'epcb2' or one of 'project'/'bom'/'pnp'/'netlist'")
        report = analyze_flip_feasibility(
            components=comps or None,
            epcb2_path=epcb2,
            clearance_mm=float(args.get("clearance_mm") or 0.6),
        )
        payload = asdict(report)
        payload["board"] = label or (Path(str(epcb2)).stem if epcb2 else "PCB")
        return payload

    if name == "jlc_smt_simulate_quantities":
        raw_qtys = args.get("qtys") or [2, 5, 20, 50, 100]
        qtys = [_require_min_qty(q) for q in raw_qtys]
        comps, label = _load_components(args)
        rules = _load_rules(args.get("rules"))
        catalog = PartCatalog.load_default(args.get("snapshot"))
        live_client = JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json")) if args.get("online") else None
        catalog.enrich_components(comps, live_client=live_client)
        excl = bool(args.get("exclude_plugins", True))
        rows = simulate_quantities(
            comps,
            qtys=qtys,
            rules=rules,
            exclude_plugins=excl,
            board_area_cm2=args.get("board_area_cm2"),
            is_jlceda_design=not bool(args.get("non_jlceda", False)),
        )
        for row in rows:
            q = int(row["qty"])
            q_plan = build_optimization_plan(
                comps,
                qty=q,
                rules=rules,
                catalog=catalog,
                live_client=live_client,
                allow_plugin_dnp=excl,
                board_area_cm2=args.get("board_area_cm2"),
                is_jlceda_design=not bool(args.get("non_jlceda", False)),
            )
            uneconomical = [
                {
                    "designators": a.designators,
                    "original_lcsc": a.original_lcsc,
                    "reason": a.reasons[0] if a.reasons else "",
                }
                for a in q_plan.actions_by_tier("keep")
                if any("不划算" in v for rej in a.rejected_candidates for v in rej.violations)
            ]
            if q_plan.recommendation:
                row["optimized_assembly_side"] = q_plan.recommendation.assembly_side
                row["optimized_mode"] = q_plan.recommendation.mode
                row["optimized_full_total_cny"] = q_plan.recommendation.after_full_total_cny
            row["uneconomical_replacements_at_qty"] = uneconomical
        return {"board": label, "rule_version": rules.rule_version, "simulations": rows}

    if name == "jlc_smt_apply_writeback":
        project = args.get("project")
        if not project:
            raise ValueError("'project' (.eprj3 path) is required")
        qty = _require_min_qty(args.get("qty"), 5)
        tiers_raw = args.get("tiers") or ["green", "yellow", "blue"]
        tiers = {str(t).strip().lower() for t in tiers_raw if str(t).strip()}
        comps, _label = _load_components(args)
        rules = _load_rules(args.get("rules"))
        catalog = PartCatalog.load_default(args.get("snapshot"))
        live_client = JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json")) if args.get("online") else None
        plan = build_optimization_plan(
            comps,
            qty=qty,
            rules=rules,
            catalog=catalog,
            live_client=live_client,
            allow_plugin_dnp="blue" in tiers,
        )
        res = apply_plan_to_eprj3(
            source_project_path=str(project),
            plan=plan,
            tiers=tiers,
            output_project_dir=args.get("out_project"),
            artifacts_dir=args.get("artifacts_dir"),
            manual_bindings=args.get("manual_bindings"),
            manual_dnp_designators=args.get("manual_dnp_designators"),
            components=comps,
            catalog=catalog,
            allow_in_place=False,
        )
        return asdict(res)

    raise KeyError(f"Unknown MCP tool: {name}")


def _read_resource(uri: str) -> Dict[str, Any]:
    if uri == "jlc-smt://rules/cn-calibrated":
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(DEFAULT_RULES.to_dict(), ensure_ascii=False, indent=2),
                }
            ]
        }
    if uri == "jlc-smt://guide/redlines":
        skill_path = Path(__file__).resolve().parents[2] / "SKILL.md"
        text = skill_path.read_text(encoding="utf-8") if skill_path.exists() else "SKILL.md not found"
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "text/markdown",
                    "text": text,
                }
            ]
        }
    raise KeyError(f"Unknown resource URI: {uri}")


def handle_jsonrpc_message(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Process one JSON-RPC 2.0 request/notification; return response dict or None for notifications."""
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    # Notifications have no 'id' and must not receive a JSON-RPC response
    if msg_id is None:
        return None

    if method == "initialize":
        req_ver = str(params.get("protocolVersion") or SUPPORTED_PROTOCOLS[0])
        negotiated = req_ver if req_ver in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[-1]
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"listChanged": False},
                },
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                },
                "instructions": (
                    "Use jlc_smt_optimize_bom and jlc_smt_inspect_topology to optimize JLC SMT costs "
                    "while strictly obeying the 7 electrical safety redlines. Never fabricate LCSC C-codes."
                ),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_args, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Tool 'arguments' must be a JSON object"},
            }
        try:
            data = dispatch_mcp_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
                    "structuredContent": data,
                    "isError": False,
                },
            }
        except KeyError as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": str(exc)},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": MCP_RESOURCES}}

    if method == "resources/read":
        uri = str(params.get("uri") or "")
        try:
            res = _read_resource(uri)
            return {"jsonrpc": "2.0", "id": msg_id, "result": res}
        except KeyError as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": str(exc)},
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _read_message(stream: TextIO) -> Tuple[Optional[Dict[str, Any]], str]:
    """Read either newline-delimited JSON-RPC (standard MCP stdio) or Content-Length framed JSON-RPC."""
    while True:
        line = stream.readline()
        if not line:
            return None, "jsonl"
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith("content-length:"):
            length = int(stripped.split(":", 1)[1].strip())
            # Consume remaining headers until blank line
            while True:
                hdr = stream.readline()
                if not hdr or hdr.strip() == "":
                    break
            body = stream.read(length)
            return json.loads(body), "lsp"
        return json.loads(stripped), "jsonl"


def _write_message(stream: TextIO, payload: Dict[str, Any], framing: str = "jsonl") -> None:
    encoded = json.dumps(payload, ensure_ascii=False)
    if framing == "lsp":
        raw_bytes = encoded.encode("utf-8")
        stream.write(f"Content-Length: {len(raw_bytes)}\r\n\r\n{encoded}")
    else:
        stream.write(encoded + "\n")
    stream.flush()


def serve_stdio(stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
    """Run the MCP JSON-RPC 2.0 server loop over stdio until EOF."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    while True:
        try:
            msg, framing = _read_message(in_stream)
        except json.JSONDecodeError as exc:
            _write_message(
                out_stream,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                },
                "jsonl",
            )
            continue
        if msg is None:
            return 0
        if not isinstance(msg, dict):
            continue
        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            _write_message(out_stream, resp, framing)


def build_host_mcp_config(repo_root: Optional[Path] = None) -> Dict[str, Any]:
    """Generate ready-to-paste `mcpServers` config for WorkBuddy / Claude Code / Codex / Trae / Antigravity / JLC Agent."""
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    uv_bin = shutil.which("uv") or "uv"
    return {
        "mcpServers": {
            SERVER_NAME: {
                "command": uv_bin,
                "args": ["--directory", str(root), "run", "jlc-smt-saver", "mcp"],
            }
        }
    }
