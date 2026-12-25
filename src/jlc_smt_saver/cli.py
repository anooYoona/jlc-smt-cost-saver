"""Command-line interface for JLC SMT Cost Saver."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from .catalog import JlcpcbSmtClient, LcedaCliDeviceProbe, PartCatalog
from .context_analyzer import analyze_circuit_context
from .cost_engine import build_what_if_scenarios, simulate_quantities
from .optimizer import build_optimization_plan
from .parsers import load_board_components
from .rules import DEFAULT_RULES, SmtRuleConfig


def _load_rules(rules_path: Optional[str]) -> SmtRuleConfig:
    if rules_path:
        return SmtRuleConfig.from_json_file(rules_path)
    return DEFAULT_RULES


def _cmd_analyze(args: argparse.Namespace) -> int:
    if not any([args.bom, args.pnp, args.netlist]):
        print("Error: provide at least one of --bom, --pnp, or --netlist", file=sys.stderr)
        return 2

    rules = _load_rules(args.rules)
    comps = load_board_components(
        bom_path=args.bom, pnp_path=args.pnp, netlist_path=args.netlist
    )
    catalog = PartCatalog.load_default(args.snapshot)
    live_client = (
        JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json"))
        if args.online
        else None
    )
    catalog.enrich_components(comps, live_client=live_client)
    sensitivities = analyze_circuit_context(comps)
    scenarios = build_what_if_scenarios(comps, qty=args.qty, rules=rules)

    protected = [s for s in sensitivities.values() if s.is_protected]
    ext_groups: Dict[str, List[str]] = {}
    plugin_groups: Dict[str, List[str]] = {}
    for c in comps:
        if c.mount_type == "plugin":
            plugin_groups.setdefault(c.bom_key, []).append(c.designator)
        elif c.part_class in ("extended", "unknown"):
            ext_groups.setdefault(c.bom_key, []).append(c.designator)

    payload: Dict[str, Any] = {
        "rule_version": rules.rule_version,
        "calibrated": rules.calibrated,
        "qty": args.qty,
        "component_count": len(comps),
        "unique_bom_types": len({c.bom_key for c in comps}),
        "protected_component_count": len(protected),
        "smd_extended_or_unknown_types": len(ext_groups),
        "plugin_types": len(plugin_groups),
        "scenarios": [asdict(sc) for sc in scenarios],
        "protected_components": [asdict(s) for s in protected],
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"=== JLC SMT Cost Saver v0.1 ({rules.rule_version}) ===")
    print(
        f"Components: {len(comps)} | Unique BOM types: {payload['unique_bom_types']} | "
        f"SMD Extended/Unknown types: {len(ext_groups)} | Plugin types: {len(plugin_groups)} | Qty: {args.qty}"
    )
    print("")
    print("[Cost Scenarios (CNY, baseline rules before M1 checkout calibration)]")
    for sc in scenarios:
        e = sc.economic
        s = sc.standard
        e_flag = "OK" if e.eligible else "BLOCKED"
        print(
            f"- {sc.name:29s} | Econ({e_flag}): ¥{e.total_cost:7.2f} "
            f"(eng ¥{e.setup_fee:g} + ext ¥{e.extended_feeder_fee:g} + jnt ¥{e.joint_cost + e.plugin_cost:.2f}) | "
            f"Std: ¥{s.total_cost:7.2f} | Best: {sc.recommended_mode:8s} ¥{sc.recommended_total:7.2f} "
            f"(Save ¥{sc.savings_vs_baseline:6.2f})"
        )
        for blk in e.blockers:
            print(f"    [ECON BLOCKER] {blk.code}: {blk.message}")

    print("")
    print(f"[Circuit Context Redlines ({len(protected)} sensitive/flagged components)]")
    for item in protected[:20]:
        tags = ",".join(item.risk_tags)
        reason = "; ".join(item.reasons[:2]) if item.reasons else ""
        print(f"- {item.designator:6s} [{tags}] {reason}")
    if len(protected) > 20:
        print(f"... and {len(protected) - 20} more flagged components (use --json for full list)")
    return 0


def _cmd_optimize(args: argparse.Namespace) -> int:
    if not any([args.bom, args.pnp, args.netlist]):
        print("Error: provide at least one of --bom, --pnp, or --netlist", file=sys.stderr)
        return 2

    rules = _load_rules(args.rules)
    comps = load_board_components(
        bom_path=args.bom, pnp_path=args.pnp, netlist_path=args.netlist
    )
    catalog = PartCatalog.load_default(args.snapshot)
    live_client = (
        JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json"))
        if args.online
        else None
    )
    plan = build_optimization_plan(
        comps,
        qty=args.qty,
        rules=rules,
        catalog=catalog,
        live_client=live_client,
        allow_plugin_dnp=not args.no_plugin_dnp,
    )

    payload = asdict(plan)
    if args.export_plan:
        Path(args.export_plan).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(
        f"=== JLC SMT 4-Tier Optimization Plan (Qty={plan.qty}, Rules={plan.rule_version}, Snapshot={plan.catalog_updated_at}) ==="
    )
    print(
        f"Baseline Best      : {plan.baseline_best_mode:8s} ¥{plan.baseline_best_total:7.2f} "
        f"(Econ ¥{plan.baseline_economic.total_cost:.2f} [elig={plan.baseline_economic.eligible}] | Std ¥{plan.baseline_standard.total_cost:.2f})"
    )
    print(
        f"Green + Blue (Safe): {plan.conservative_best_mode:8s} ¥{plan.conservative_best_total:7.2f} "
        f"(Save ¥{plan.conservative_savings:6.2f})"
    )
    print(
        f"Green+Yellow+Blue  : {plan.full_best_mode:8s} ¥{plan.full_best_total:7.2f} "
        f"(Save ¥{plan.full_savings:6.2f})"
    )

    for tier, label in (
        ("green", "[GREEN · Safe Auto-Replace Basic Parts]"),
        ("yellow", "[YELLOW · Context-Verified Recommendations (Confirm Before Writeback)]"),
        ("blue", "[BLUE · Hand-Solder / DNP Trim]"),
        ("red", "[RED · Safety Redline Blocks & Zero-Stock Alerts]"),
    ):
        items = plan.actions_by_tier(tier)
        print(f"\n{label} ({len(items)})")
        if not items:
            print("  (none)")
            continue
        for a in items:
            des = ",".join(a.designators)
            if a.action_type == "replace_basic":
                print(
                    f"  - {des:18s} | {a.original_lcsc} ({a.original_mpn}) -> {a.target_lcsc} ({a.target_mpn}, stock={a.target_stock}) "
                    f"| Net Save ¥{a.estimated_net_saving_cny:.2f}"
                )
            elif a.action_type == "hand_solder_dnp":
                print(
                    f"  - {des:18s} | {a.original_lcsc or 'NO_LCSC'} ({a.original_footprint}) -> DNP Hand-Solder "
                    f"| Net Save ¥{a.estimated_net_saving_cny:.2f}"
                )
            else:
                print(
                    f"  - {des:18s} | {a.original_lcsc or 'NO_LCSC'} ({a.original_mpn}, stock={a.original_stock})"
                )
            for r in a.reasons:
                print(f"      reason: {r}")
            for rej in a.rejected_candidates[:3]:
                print(f"      blocked candidate {rej.lcsc_id} ({rej.mpn}): {'; '.join(rej.violations)}")
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    if not any([args.bom, args.pnp, args.netlist]):
        print("Error: provide at least one of --bom, --pnp, or --netlist", file=sys.stderr)
        return 2
    rules = _load_rules(args.rules)
    comps = load_board_components(
        bom_path=args.bom, pnp_path=args.pnp, netlist_path=args.netlist
    )
    qtys = [int(x.strip()) for x in args.qtys.split(",") if x.strip()]
    rows = simulate_quantities(
        comps, qtys=qtys, rules=rules, exclude_plugins=args.exclude_plugins
    )
    if args.json:
        print(json.dumps({"rule_version": rules.rule_version, "simulations": rows}, ensure_ascii=False, indent=2))
        return 0
    print(f"=== Quantity Sensitivity Simulation ({rules.rule_version}, exclude_plugins={args.exclude_plugins}) ===")
    for r in rows:
        print(
            f"Qty={r['qty']:4d} | Econ(elig={str(r['economic_eligible']):5s}): ¥{r['economic_total_cny']:8.2f} | "
            f"Std: ¥{r['standard_total_cny']:8.2f} | Recommended: {r['recommended_mode']:8s} (¥{r['recommended_total_cny']:.2f})"
        )
    return 0


def _cmd_rules_info(args: argparse.Namespace) -> int:
    rules = _load_rules(args.rules)
    print(json.dumps(rules.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_doctor(_args: argparse.Namespace) -> int:
    res = LcedaCliDeviceProbe.check_doctor()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jlc-smt-saver",
        description="Context-aware JLC SMT cost & process optimizer for EasyEDA Pro / JLCEDA Pro",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("analyze", "optimize", "simulate"):
        p = sub.add_parser(name)
        p.add_argument("--bom", help="Path to EasyEDA Pro BOM CSV/TSV")
        p.add_argument("--pnp", help="Path to EasyEDA Pro PnP CSV/TSV")
        p.add_argument("--netlist", help="Path to EasyEDA Pro netlist.json")
        p.add_argument("--rules", help="Optional custom JSON rule calibration file")
        p.add_argument("--snapshot", help="Optional custom Basic Parts snapshot JSON file")
        p.add_argument("--online", action="store_true", help="Refresh stock & prices via live JLCPCB SMT API")
        p.add_argument("--json", action="store_true", help="Output structured JSON")
        if name == "analyze":
            p.add_argument("--qty", type=int, default=5, help="Board assembly quantity (default: 5)")
            p.set_defaults(func=_cmd_analyze)
        elif name == "optimize":
            p.add_argument("--qty", type=int, default=5, help="Board assembly quantity (default: 5)")
            p.add_argument("--no-plugin-dnp", action="store_true", help="Keep through-hole plugins in SMT BOM")
            p.add_argument("--export-plan", help="Export structured optimization plan JSON for M2 writeback")
            p.set_defaults(func=_cmd_optimize)
        else:
            p.add_argument("--qtys", default="5,20,50,100", help="Comma-separated board quantities")
            p.add_argument("--exclude-plugins", action="store_true", help="Exclude through-hole/plugin parts (hand-solder DNP)")
            p.set_defaults(func=_cmd_simulate)

    p_rules = sub.add_parser("rules-info")
    p_rules.add_argument("--rules", help="Optional custom JSON rule calibration file")
    p_rules.set_defaults(func=_cmd_rules_info)

    p_doc = sub.add_parser("doctor")
    p_doc.set_defaults(func=_cmd_doctor)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
