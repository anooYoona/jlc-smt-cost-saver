"""Command-line interface for JLC SMT Cost Saver."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .agent import run_smt_agent
from .catalog import JlcpcbSmtClient, LcedaCliDeviceProbe, PartCatalog
from .context_analyzer import analyze_circuit_context
from .cost_engine import build_what_if_scenarios, simulate_quantities
from .eda_extract import extract_project_boards
from .eda_writeback import apply_plan_to_eprj3
from .exporter import export_checkout_verification_pack
from .llm_providers import LLMClient, PROVIDER_PRESETS, list_provider_statuses
from .mcp_server import build_host_mcp_config, serve_stdio
from .models import ComponentRecord, CostBreakdown
from .optimizer import build_optimization_plan
from .parsers import load_board_components
from .pcb_flip import analyze_flip_feasibility
from .rules import DEFAULT_RULES, SmtRuleConfig


def _min_qty_type(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"片数必须为整数，收到: {raw!r}") from exc
    if val < 2:
        raise argparse.ArgumentTypeError("嘉立创 SMT 最低支持 2 片起贴，--qty 不能低于 2")
    return val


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
    pack_str = f"+包¥{cb.packaging_fee:.2f}" if cb.packaging_fee > 0 else ""
    disc_str = " [EDA>1㎡半价焊点0.005]" if cb.large_area_joint_discount_applied else ""
    return (
        f"总计 ¥{cb.total_cost:7.2f} "
        f"[SMT加工费 ¥{cb.processing_fee:6.2f} (工¥{cb.setup_fee:g}+钢¥{cb.stencil_fee:g}"
        f"+换¥{cb.basic_feeder_fee + cb.extended_feeder_fee:g}+焊¥{cb.joint_cost + cb.plugin_cost:.2f}{pack_str}) "
        f"+ 元器件 ¥{cb.component_cost:6.2f}] "
        f"| 料种 {cb.basic_types + ext_all}(基础{cb.basic_types}/扩展{ext_all}/插件{cb.plugin_types}){disc_str}"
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
    scenarios = build_what_if_scenarios(
        comps,
        qty=args.qty,
        rules=rules,
        board_area_cm2=args.board_area_cm2,
        is_jlceda_design=not args.non_jlceda,
    )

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
        board_area_cm2=args.board_area_cm2,
        is_jlceda_design=not args.non_jlceda,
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
        board_area_cm2=args.board_area_cm2,
        is_jlceda_design=not args.non_jlceda,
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
    if not qtys or any(q < 2 for q in qtys):
        print("Error: 嘉立创 SMT 最低支持 2 片起贴，--qtys 中的每一项都必须 >= 2", file=sys.stderr)
        return 2
    rows = simulate_quantities(
        comps,
        qtys=qtys,
        rules=rules,
        exclude_plugins=args.exclude_plugins,
        board_area_cm2=args.board_area_cm2,
        is_jlceda_design=not args.non_jlceda,
    )
    if args.json:
        print(json.dumps({"board": label, "rule_version": rules.rule_version, "simulations": rows}, ensure_ascii=False, indent=2))
        return 0
    print(f"=== 打样片数动态最优求解 · {label} ({rules.rule_version}, exclude_plugins={args.exclude_plugins}) ===")
    for r in rows:
        disc = " [EDA>1㎡焊点0.005]" if r.get("large_area_joint_discount") else ""
        print(
            f"Qty={r['qty']:4d} | 经济型(elig={str(r['economic_eligible']):5s}): ¥{r['economic_total_cny']:8.2f} | "
            f"标准型: ¥{r['standard_total_cny']:8.2f} | 推荐: {r['recommended_mode']:8s} (¥{r['recommended_total_cny']:.2f}){disc}"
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
        board_area_cm2=args.board_area_cm2,
        is_jlceda_design=not args.non_jlceda,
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


def _cmd_providers(args: argparse.Namespace) -> int:
    rows = list_provider_statuses()
    if args.json:
        print(json.dumps({"providers": rows, "count": len(rows)}, ensure_ascii=False, indent=2))
        return 0
    print(f"=== JLC SMT Cost Saver · 支持的全球大模型厂商 ({len(rows)} 家) ===")
    for r in rows:
        print(
            f"  - {r['provider_id']:10s} | {r['vendor_name']:18s} | {r['protocol']:9s} | "
            f"默认模型: {r['default_model']:24s} | {r['status_label']}"
        )
    print("\n提示：也支持通过 --base-url + --api-key + --model 接入 OpenRouter / 硅基流动 / OneAPI / 本机 Ollama。")
    return 0


def _cmd_agent(args: argparse.Namespace) -> int:
    try:
        comps, label = _load_components_from_args(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    try:
        client = LLMClient(
            provider_id=args.provider,
            model=args.model,
            api_key=args.api_key,
            base_url=args.base_url,
            protocol=args.protocol,
            timeout_sec=args.timeout,
        )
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

    try:
        res = run_smt_agent(
            components=comps,
            llm_client=client,
            user_prompt=args.prompt,
            board_label=label,
            qty=args.qty,
            rules=rules,
            catalog=catalog,
            live_client=live_client,
            epcb2_path=args.epcb2,
            board_area_cm2=args.board_area_cm2,
            is_jlceda_design=not args.non_jlceda,
            max_turns=args.max_turns,
        )
    except Exception as exc:
        print(f"Agent execution error: {exc}", file=sys.stderr)
        return 1

    payload = asdict(res)
    if args.save_trace:
        out_p = Path(args.save_trace)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if res.audit.passed else 1

    print(f"=== JLC SMT AI Agent 研判报告 · {res.board_label} ===")
    print(
        f"模型厂商 : {res.vendor_name} ({res.provider_id}) | 模型: {res.model} | "
        f"轮次: {res.turns_used} | 耗时: {res.total_latency_ms}ms | Tokens: {res.total_tokens}"
    )
    print(f"工具调用轨迹 ({len(res.tool_trace)} 次):")
    for t in res.tool_trace:
        print(f"  [Turn {t.turn}] {t.tool_name}({json.dumps(t.arguments, ensure_ascii=False)}) -> {t.result_summary}")
    if res.decision:
        d = res.decision
        print("\n[AI 最终决策]")
        print(
            f"  推荐贴片层 : {d.get('recommended_assembly_side')} | "
            f"推荐档位: {d.get('recommended_mode')} | "
            f"建议应用分级: {d.get('apply_tiers')}"
        )
        if d.get("manual_bindings"):
            print("  AI 网表研判补绑:")
            for mb in d["manual_bindings"]:
                print(f"    - {','.join(mb.get('designators', []))} -> {mb.get('lcsc_id')} ({mb.get('reason')})")
        if d.get("blocked_redline_designators"):
            print(f"  红线拦截保护: {', '.join(d['blocked_redline_designators'])}")
        if d.get("flip_recommendation"):
            print(f"  背面翻面研判: {d['flip_recommendation']}")
        if d.get("engineering_summary"):
            print(f"\n[工程师总结]\n{d['engineering_summary']}")
    print(f"\n[确定性防幻觉与红线审计] passed={res.audit.passed}")
    for iss in res.audit.issues:
        print(f"  - [AUDIT FAIL] {iss}")
    return 0 if res.audit.passed else 1


def _cmd_mcp(args: argparse.Namespace) -> int:
    if args.print_config:
        print(json.dumps(build_host_mcp_config(), ensure_ascii=False, indent=2))
        return 0
    return serve_stdio()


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
        p.add_argument("--board-area-cm2", type=float, default=None, help="Single-board PCB area in cm^2 (enables JLCEDA >1m^2 0.005 CNY/pad discount)")
        p.add_argument("--non-jlceda", action="store_true", help="Disable JLCEDA-design large-area 0.005 CNY/pad discount")
        p.add_argument("--online", action="store_true", help="Refresh stock & prices via live JLCPCB SMT API")
        p.add_argument("--json", action="store_true", help="Output structured JSON")
        if name == "analyze":
            p.add_argument("--qty", type=_min_qty_type, default=5, help="Board assembly quantity (>= 2, default: 5)")
            p.set_defaults(func=_cmd_analyze)
        elif name == "optimize":
            p.add_argument("--qty", type=_min_qty_type, default=5, help="Board assembly quantity (>= 2, default: 5)")
            p.add_argument("--no-plugin-dnp", action="store_true", help="Keep through-hole plugins in SMT BOM")
            p.add_argument("--export-plan", help="Export structured optimization plan JSON for M2 writeback")
            p.set_defaults(func=_cmd_optimize)
        elif name == "export-order":
            p.add_argument("--qty", type=_min_qty_type, default=5, help="Board assembly quantity (>= 2, default: 5)")
            p.add_argument("--tiers", default="green,yellow,blue", help="Comma-separated tiers to apply (default: green,yellow,blue)")
            p.add_argument("--gerber", help="Optional Gerber zip path to copy into before/ and after/")
            p.add_argument("--out", required=True, help="Output directory for before/ and after/ verification packs")
            p.set_defaults(func=_cmd_export_order)
        else:
            p.add_argument("--qtys", default="2,5,20,50,100", help="Comma-separated board quantities (each >= 2)")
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
    p_apply.add_argument("--qty", type=_min_qty_type, default=5, help="Board assembly quantity (>= 2, default: 5)")
    p_apply.add_argument("--tiers", default="green,yellow,blue", help="Tiers to write back (default: green,yellow,blue)")
    p_apply.add_argument("--out-project", help="Clone .eprj3 to this directory before applying (preserves original)")
    p_apply.add_argument("--artifacts-dir", help="Directory for ECO report, BOM_after.csv, and PnP_after.csv")
    p_apply.add_argument("--json", action="store_true")
    p_apply.set_defaults(func=_cmd_apply)

    p_agent = sub.add_parser("agent", help="Run Tool-Calling AI Agent across 11 global LLM providers")
    p_agent.add_argument("--provider", required=True, help=f"LLM provider ID ({', '.join(PROVIDER_PRESETS.keys())}, or custom)")
    p_agent.add_argument("--model", help="Override default model name/version for the chosen provider")
    p_agent.add_argument("--api-key", help="Explicit API key (otherwise read from provider environment variable)")
    p_agent.add_argument("--base-url", help="Override API endpoint URL (e.g. OpenRouter / SiliconFlow / local Ollama)")
    p_agent.add_argument("--protocol", choices=["openai", "anthropic", "gemini"], help="Override wire protocol")
    p_agent.add_argument("--prompt", default="请全面体检本工程的 SMT 成本与安全红线，按最省钱且绝对不烧板的原则给出可执行建议，并研判所有冲突项与背面贴片方案。", help="Natural-language user engineering constraints")
    p_agent.add_argument("--project", help="Path to EasyEDA Pro project (.eprj2 or .eprj3)")
    p_agent.add_argument("--board-index", type=int, default=0)
    p_agent.add_argument("--bom", help="Path to EasyEDA Pro BOM CSV/TSV")
    p_agent.add_argument("--pnp", help="Path to EasyEDA Pro PnP CSV/TSV")
    p_agent.add_argument("--netlist", help="Path to EasyEDA Pro netlist.json")
    p_agent.add_argument("--epcb2", help="Optional .epcb2 path for exact Courtyard flip check")
    p_agent.add_argument("--rules", help="Optional custom JSON rule calibration file")
    p_agent.add_argument("--snapshot", help="Optional custom Basic Parts snapshot JSON file")
    p_agent.add_argument("--board-area-cm2", type=float, default=None)
    p_agent.add_argument("--non-jlceda", action="store_true")
    p_agent.add_argument("--online", action="store_true")
    p_agent.add_argument("--qty", type=_min_qty_type, default=5, help="Board assembly quantity (>= 2, default: 5)")
    p_agent.add_argument("--max-turns", type=int, default=8)
    p_agent.add_argument("--timeout", type=float, default=90.0)
    p_agent.add_argument("--save-trace", help="Save full reproducible Agent trace JSON to file")
    p_agent.add_argument("--json", action="store_true")
    p_agent.set_defaults(func=_cmd_agent)

    p_prov = sub.add_parser("providers", help="List all 11 built-in global LLM providers and API key status")
    p_prov.add_argument("--json", action="store_true")
    p_prov.set_defaults(func=_cmd_providers)

    p_mcp = sub.add_parser("mcp", help="Start zero-dependency stdio MCP server (for Antigravity / Claude Code / Codex / Trae / JLC Agent)")
    p_mcp.add_argument("--print-config", action="store_true", help="Print ready-to-paste mcpServers JSON config and exit")
    p_mcp.set_defaults(func=_cmd_mcp)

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
