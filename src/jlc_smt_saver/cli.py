"""Command-line interface for JLC SMT Cost Saver."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .catalog import JlcpcbSmtClient, LcedaCliDeviceProbe, PartCatalog
from .context_analyzer import analyze_circuit_context
from .cost_engine import build_what_if_scenarios, simulate_quantities
from .eda_extract import extract_project_boards
from .eda_writeback import apply_plan_to_eprj3
from .exporter import export_checkout_verification_pack
from .models import ComponentRecord, CostBreakdown
from .optimizer import build_optimization_plan
from .parsers import load_board_components
from .pcb_flip import analyze_flip_feasibility
from .rules import DEFAULT_RULES, SmtRuleConfig


def _load_rules(rules_path: Optional[str]) -> SmtRuleConfig:
    if rules_path:
        return SmtRuleConfig.from_json_file(rules_path)
    return DEFAULT_RULES


def _load_components_from_args(args: argparse.Namespace) -> Tuple[List[ComponentRecord], str]:
    """Load components either directly from --project (.eprj2/.eprj3) or from BOM/PnP/Netlist."""
    if getattr(args, "project", None):
        proj_path = Path(args.project)
        with tempfile.TemporaryDirectory(prefix="jlc_smt_extract_") as td:
            boards = extract_project_boards(project_path=proj_path, output_dir=td)
            if not boards:
                raise RuntimeError(f"No PCB boards extracted from {proj_path}")
            idx = getattr(args, "board_index", 0)
            if idx < 0 or idx >= len(boards):
                raise IndexError(
                    f"--board-index {idx} out of range (project has {len(boards)} board(s): "
                    + ", ".join(f"{i}:{b.board_name}" for i, b in enumerate(boards))
                    + ")"
                )
            board = boards[idx]
            comps = load_board_components(board.bom_path, board.pnp_path, board.netlist_path)
            return comps, f"{board.project_title} / {board.board_name}"

    if not any([args.bom, args.pnp, args.netlist]):
        raise ValueError("Provide --project <.eprj2/.eprj3> or at least one of --bom, --pnp, --netlist")

    comps = load_board_components(
        bom_path=args.bom, pnp_path=args.pnp, netlist_path=args.netlist
    )
    label = Path(args.bom or args.netlist or args.pnp).parent.name
    return comps, label


def _fmt_cost_split(cb: CostBreakdown) -> str:
    ext_all = cb.extended_types + cb.unknown_types
    return (
        f"总计 ¥{cb.total_cost:7.2f} "
        f"[SMT加工费 ¥{cb.processing_fee:6.2f} (工¥{cb.setup_fee:g}+钢¥{cb.stencil_fee:g}"
        f"+换¥{cb.basic_feeder_fee + cb.extended_feeder_fee:g}+焊¥{cb.joint_cost + cb.plugin_cost:.2f}) "
        f"+ 元器件 ¥{cb.component_cost:6.2f}] "
        f"| 料种 {cb.basic_types + ext_all}(基础{cb.basic_types}/扩展{ext_all}/插件{cb.plugin_types})"
    )


def _cmd_analyze(args: argparse.Namespace) -> int:
    try:
        comps, label = _load_components_from_args(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    rules = _load_rules(args.rules)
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
    payload: Dict[str, Any] = {
        "board": label,
        "rule_version": rules.rule_version,
        "calibrated": rules.calibrated,
        "qty": args.qty,
        "component_count": len(comps),
        "unique_bom_types": len({c.bom_key for c in comps}),
        "protected_component_count": len(protected),
        "scenarios": [asdict(sc) for sc in scenarios],
        "protected_components": [asdict(s) for s in protected],
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"=== JLC SMT Cost Saver · {label} ({rules.rule_version}, Qty={args.qty}) ===")
    for sc in scenarios:
        best_cb = sc.economic if sc.recommended_mode == "economic" else sc.standard
        print(f"- {sc.name:29s} | {sc.recommended_mode:8s} | {_fmt_cost_split(best_cb)} | Save ¥{sc.savings_vs_baseline:6.2f}")
        for blk in sc.economic.blockers:
            print(f"    [经济型阻断] {blk.code}: {blk.message}")

    print(f"\n[电路语境红线 ({len(protected)} 颗敏感/告警器件)]")
    for item in protected[:20]:
        tags = ",".join(item.risk_tags)
        reason = "; ".join(item.reasons[:2]) if item.reasons else ""
        print(f"- {item.designator:6s} [{tags}] {reason}")
    if len(protected) > 20:
        print(f"... 其余 {len(protected) - 20} 颗请使用 --json 查看完整清单")
    return 0


def _cmd_optimize(args: argparse.Namespace) -> int:
    try:
        comps, label = _load_components_from_args(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    rules = _load_rules(args.rules)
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

    b_cb = plan.baseline_economic if plan.baseline_best_mode == "economic" else plan.baseline_standard
    c_cb = plan.conservative_economic if plan.conservative_best_mode == "economic" else plan.conservative_standard
    f_cb = plan.full_economic if plan.full_best_mode == "economic" else plan.full_standard

    print(f"=== JLC SMT 四级优化账单 · {label} (Qty={plan.qty}, Rules={plan.rule_version}) ===")
    print("[不改原作者 PCB 布局 · 嘉立创三贴片层并列报价（只贴顶层 / 只贴底层 / 顶层,底层全贴）]")
    for sc in plan.side_comparisons:
        manual_note = (
            f" | 另一面自焊 {sc.other_side_manual_count} 颗"
            if sc.other_side_manual_count > 0
            else " | 贴片全自动"
        )
        print(
            f"  - {sc.label:8s} | 优化前 ¥{sc.before_total:7.2f} ({sc.before_mode:8s}, 加工¥{sc.before_processing_fee:6.2f}) "
            f"-> 绿+蓝 ¥{sc.after_safe_total:7.2f} (省¥{sc.after_safe_saving:6.2f}) "
            f"-> 绿+黄+蓝 ¥{sc.after_full_total:7.2f} (省¥{sc.after_full_saving:6.2f}){manual_note}"
        )
    print("")
    print(f"双面全贴明细 ({plan.baseline_best_mode:8s}) : {_fmt_cost_split(b_cb)}")
    print(
        f"绿+蓝        ({plan.conservative_best_mode:8s}) : {_fmt_cost_split(c_cb)} "
        f"| 省加工费 ¥{b_cb.processing_fee - c_cb.processing_fee:.2f} / 总省 ¥{plan.conservative_savings:.2f}"
    )
    print(
        f"绿+黄+蓝     ({plan.full_best_mode:8s}) : {_fmt_cost_split(f_cb)} "
        f"| 省加工费 ¥{b_cb.processing_fee - f_cb.processing_fee:.2f} / 总省 ¥{plan.full_savings:.2f}"
    )

    for tier, heading in (
        ("green", "[绿灯 · 零降级安全自动替]"),
        ("yellow", "[黄灯 · 电路语境核验推荐（需确认）]"),
        ("blue", "[蓝灯 · 直插改手焊 DNP]"),
        ("red", "[红灯 · 防烧板拦截与 0 库存/伪编号排雷]"),
    ):
        items = plan.actions_by_tier(tier)
        print(f"\n{heading} ({len(items)})")
        if not items:
            print("  (无)")
            continue
        for a in items:
            des = ",".join(a.designators)
            if a.action_type in ("replace_basic", "bind_basic"):
                tag_txt = "[缺失补绑] " if a.action_type == "bind_basic" else ""
                print(
                    f"  - {des:18s} | {tag_txt}{a.original_lcsc or 'NO_LCSC'} ({a.original_mpn}) -> {a.target_lcsc} ({a.target_mpn}, 库存={a.target_stock}) "
                    f"| 预计净省 ¥{a.estimated_net_saving_cny:.2f}"
                )
            elif a.action_type == "hand_solder_dnp":
                print(
                    f"  - {des:18s} | {a.original_lcsc or 'NO_LCSC'} ({a.original_footprint}) -> 改手焊 DNP "
                    f"| 预计净省 ¥{a.estimated_net_saving_cny:.2f}"
                )
            else:
                print(
                    f"  - {des:18s} | {a.original_lcsc or 'NO_LCSC'} ({a.original_mpn}, 库存={a.original_stock})"
                )
            for r in a.reasons:
                print(f"      说明: {r}")
            for rej in a.rejected_candidates[:3]:
                print(f"      已拦截候选 {rej.lcsc_id} ({rej.mpn}): {'; '.join(rej.violations)}")
    return 0


def _cmd_export_order(args: argparse.Namespace) -> int:
    try:
        comps, label = _load_components_from_args(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    rules = _load_rules(args.rules)
    catalog = PartCatalog.load_default(args.snapshot)
    live_client = (
        JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json"))
        if args.online
        else None
    )
    tiers = {t.strip().lower() for t in args.tiers.split(",") if t.strip()}
    plan = build_optimization_plan(
        comps,
        qty=args.qty,
        rules=rules,
        catalog=catalog,
        live_client=live_client,
        allow_plugin_dnp="blue" in tiers,
    )
    res = export_checkout_verification_pack(
        components=comps,
        plan=plan,
        catalog=catalog,
        output_dir=args.out,
        tiers=tiers,
        gerber_path=args.gerber,
        board_label=label,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"=== 已导出嘉立创 SMT 官网对账下单包 ({label}) ===")
    print(f"输出目录      : {res['output_dir']}")
    print(f"优化前文件    : {res['before_bom']} ({res['before_bom_rows']}料种) | {res['before_pnp']} ({res['before_pnp_rows']}器件)")
    print(f"优化后文件    : {res['after_bom']} ({res['after_bom_rows']}料种) | {res['after_pnp']} ({res['after_pnp_rows']}器件)")
    print(f"官网对账回填单: {res['verify_md']}")
    print(
        f"预估节省      : SMT加工费 ¥{res['processing_fee_saving_cny']:.2f} | 含料总省 ¥{res['total_saving_cny']:.2f}"
    )
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    try:
        comps, label = _load_components_from_args(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    rules = _load_rules(args.rules)
    catalog = PartCatalog.load_default(args.snapshot)
    live_client = (
        JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json"))
        if args.online
        else None
    )
    catalog.enrich_components(comps, live_client=live_client)
    qtys = [int(x.strip()) for x in args.qtys.split(",") if x.strip()]
    rows = simulate_quantities(
        comps, qtys=qtys, rules=rules, exclude_plugins=args.exclude_plugins
    )
    if args.json:
        print(json.dumps({"board": label, "rule_version": rules.rule_version, "simulations": rows}, ensure_ascii=False, indent=2))
        return 0
    print(f"=== 打样片数动态最优求解 · {label} ({rules.rule_version}, exclude_plugins={args.exclude_plugins}) ===")
    for r in rows:
        print(
            f"Qty={r['qty']:4d} | 经济型(elig={str(r['economic_eligible']):5s}): ¥{r['economic_total_cny']:8.2f} | "
            f"标准型: ¥{r['standard_total_cny']:8.2f} | 推荐: {r['recommended_mode']:8s} (¥{r['recommended_total_cny']:.2f})"
        )
    return 0


def _cmd_flip_check(args: argparse.Namespace) -> int:
    comps: List[ComponentRecord] = []
    label = ""
    if args.project or args.bom or args.pnp or args.netlist:
        try:
            comps, label = _load_components_from_args(args)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    if not comps and not args.epcb2:
        print("Error: provide --epcb2 or --project/--pnp", file=sys.stderr)
        return 2

    label = label or (Path(args.epcb2).stem if args.epcb2 else "PCB")
    report = analyze_flip_feasibility(
        components=comps or None,
        epcb2_path=args.epcb2,
        clearance_mm=args.clearance,
    )
    if args.json:
        print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
        return 0
    print(f"=== 背面贴片翻面空间与 AI 研判线索 · {label} (source={report.source}) ===")
    print(
        f"Top 器件: {report.top_smd_count} | Bottom 器件: {report.bottom_smd_count} | "
        f"正面空间均足够: {report.all_space_available} | 需 AI 结合整板用途研判: {report.ai_review_required_count} 颗"
    )
    print(f"结论: {report.summary}")
    for p in report.proposals:
        if p.space_available:
            badge = "高置信可直接提议" if p.review_status == "auto_clear" else "正面有空位·交AI研判"
            print(
                f"  - [{badge}] {p.designator:8s} ({p.footprint[:18]:18s}) "
                f"现({p.current_x_mm:.1f},{p.current_y_mm:.1f})mm -> 正面参考({p.suggested_top_x_mm:.1f},{p.suggested_top_y_mm:.1f})mm "
                f"(平移 {p.shift_distance_mm:.1f}mm)"
            )
            if p.context_clues:
                print(f"      AI 线索: {'；'.join(p.context_clues)}")
        else:
            print(f"  - [正面无空位] {p.designator:8s} ({p.footprint[:18]:18s}) -> {p.note}")
    return 0


def _cmd_apply(args: argparse.Namespace) -> int:
    try:
        comps, label = _load_components_from_args(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if not args.project:
        print("Error: --project <.eprj3> is required for apply writeback", file=sys.stderr)
        return 2

    rules = _load_rules(args.rules)
    catalog = PartCatalog.load_default(args.snapshot)
    live_client = (
        JlcpcbSmtClient(cache_path=Path(".cache/smt_live_cache.json"))
        if args.online
        else None
    )
    tiers = {t.strip().lower() for t in args.tiers.split(",") if t.strip()}
    plan = build_optimization_plan(
        comps,
        qty=args.qty,
        rules=rules,
        catalog=catalog,
        live_client=live_client,
        allow_plugin_dnp="blue" in tiers,
    )
    res = apply_plan_to_eprj3(
        source_project_path=args.project,
        plan=plan,
        tiers=tiers,
        output_project_dir=args.out_project,
        artifacts_dir=args.artifacts_dir,
    )
    if args.json:
        print(json.dumps(asdict(res), ensure_ascii=False, indent=2))
        return 0 if res.passed else 1
    print(f"=== `.eprj3` 三端写回与闭环复验 · {label} ===")
    print(f"验收状态      : {'PASSED ✅' if res.passed else 'FAILED ❌'}")
    print(f"目标工程      : {res.target_project_path}")
    print(f"修改器件数    : 原理图 {res.applied_sch_count} 颗 | PCB 同步 {res.applied_pcb_count} 颗")
    print(
        f"门禁结果      : format_validate={res.format_validate_passed} | "
        f"网表等价={res.reopen_netlist_equivalent} | "
        f"重开 ERC={res.reopen_erc_errors} | "
        f"DRC={res.before_pcb_drc_total_count}->{res.reopen_drc_total_count} (新增回归={res.new_drc_regressions})"
    )
    print(f"ECO 变更报告  : {res.eco_report_path}")
    if res.after_bom_path:
        print(f"新导出 BOM    : {res.after_bom_path}")
    if res.after_pnp_path:
        print(f"新导出 PnP    : {res.after_pnp_path}")
    return 0 if res.passed else 1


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

    for name in ("analyze", "optimize", "export-order", "simulate"):
        p = sub.add_parser(name)
        p.add_argument("--project", help="Path to EasyEDA Pro project (.eprj2 or .eprj3) for direct extraction")
        p.add_argument("--board-index", type=int, default=0, help="Board index for multi-PCB projects (default: 0)")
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
        elif name == "export-order":
            p.add_argument("--qty", type=int, default=5, help="Board assembly quantity (default: 5)")
            p.add_argument("--tiers", default="green,yellow,blue", help="Comma-separated tiers to apply (default: green,yellow,blue)")
            p.add_argument("--gerber", help="Optional Gerber zip path to copy into before/ and after/")
            p.add_argument("--out", required=True, help="Output directory for before/ and after/ verification packs")
            p.set_defaults(func=_cmd_export_order)
        else:
            p.add_argument("--qtys", default="5,20,50,100", help="Comma-separated board quantities")
            p.add_argument("--exclude-plugins", action="store_true", help="Exclude through-hole/plugin parts (hand-solder DNP)")
            p.set_defaults(func=_cmd_simulate)

    p_flip = sub.add_parser("flip-check")
    p_flip.add_argument("--epcb2", help="Direct path to .epcb2 file for exact Courtyard flip search")
    p_flip.add_argument("--project", help="Path to EasyEDA Pro project (.eprj2 or .eprj3)")
    p_flip.add_argument("--board-index", type=int, default=0)
    p_flip.add_argument("--bom", help="Optional BOM CSV/TSV")
    p_flip.add_argument("--pnp", help="Optional PnP CSV/TSV")
    p_flip.add_argument("--netlist", help="Optional netlist.json")
    p_flip.add_argument("--clearance", type=float, default=0.6, help="Min top-side clearance in mm (default: 0.6)")
    p_flip.add_argument("--json", action="store_true")
    p_flip.set_defaults(func=_cmd_flip_check)

    p_apply = sub.add_parser("apply")
    p_apply.add_argument("--project", required=True, help="Path to .eprj3 project folder or file")
    p_apply.add_argument("--board-index", type=int, default=0)
    p_apply.add_argument("--bom", help="Optional BOM override")
    p_apply.add_argument("--pnp", help="Optional PnP override")
    p_apply.add_argument("--netlist", help="Optional netlist override")
    p_apply.add_argument("--rules", help="Optional custom JSON rule calibration file")
    p_apply.add_argument("--snapshot", help="Optional custom Basic Parts snapshot JSON file")
    p_apply.add_argument("--online", action="store_true")
    p_apply.add_argument("--qty", type=int, default=5)
    p_apply.add_argument("--tiers", default="green,yellow,blue", help="Tiers to write back (default: green,yellow,blue)")
    p_apply.add_argument("--out-project", help="Clone .eprj3 to this directory before applying (preserves original)")
    p_apply.add_argument("--artifacts-dir", help="Directory for ECO report, BOM_after.csv, and PnP_after.csv")
    p_apply.add_argument("--json", action="store_true")
    p_apply.set_defaults(func=_cmd_apply)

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
