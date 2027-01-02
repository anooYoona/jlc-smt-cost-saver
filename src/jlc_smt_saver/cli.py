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
    if plan.recommendation:
        print(f"【最终推荐方案】{plan.recommendation.summary}")
    is_single_sided = plan.baseline_economic.smd_top_count == 0 or plan.baseline_economic.smd_bottom_count == 0
    if is_single_sided:
        print("[单面板 · 嘉立创贴片报价]")
    else:
        print("[不改原作者 PCB 布局 · 嘉立创三贴片层并列报价（只贴顶层 / 只贴底层 / 顶层,底层全贴）]")
    rec_side = plan.recommendation.assembly_side if plan.recommendation else ""
    for sc in plan.side_comparisons:
        if sc.assembly_side != "both" and sc.assembled_smd_count == 0:
            continue
        if is_single_sided and sc.assembly_side == "both":
            continue
        star = "★ " if sc.assembly_side == rec_side else "  "
        if not sc.practical:
            manual_note = f" | ⚠ 不推荐：{sc.impractical_reason}"
        elif sc.other_side_manual_count > 0:
            manual_note = f" | 另一面自焊 {sc.other_side_manual_count} 颗"
        else:
            manual_note = " | 贴片全自动"
        print(
            f"{star}- {sc.label:8s} | 优化前 ¥{sc.before_total:7.2f} ({sc.before_mode:8s}, 加工¥{sc.before_processing_fee:6.2f}) "
            f"-> 绿+蓝 ¥{sc.after_safe_total:7.2f} (省¥{sc.after_safe_saving:6.2f}) "
            f"-> 绿+黄+蓝 ¥{sc.after_full_total:7.2f} (省¥{sc.after_full_saving:6.2f}){manual_note}"
        )
    print("")
    missing_lcsc_cnt = sum(
        len(a.designators)
        for a in plan.actions
        if not a.original_lcsc and a.action_type != "hand_solder_dnp"
    )
    missing_note = (
        f"  [⚠ 含 {missing_lcsc_cnt} 颗缺 C 编器件，原样无法直接贴片下单]"
        if missing_lcsc_cnt > 0
        else ""
    )
    detail_title = "原样下单明细" if is_single_sided else "双面全贴明细"
    print(f"{detail_title} ({plan.baseline_best_mode:8s}) : {_fmt_cost_split(b_cb)}{missing_note}")
    print(
        f"绿+蓝        ({plan.conservative_best_mode:8s}) : {_fmt_cost_split(c_cb)} "
        f"| 省加工费 ¥{b_cb.processing_fee - c_cb.processing_fee:.2f} / 总省 ¥{plan.conservative_savings:.2f}"
    )
    print(
        f"绿+黄+蓝     ({plan.full_best_mode:8s}) : {_fmt_cost_split(f_cb)} "
        f"| 省加工费 ¥{b_cb.processing_fee - f_cb.processing_fee:.2f} / 总省 ¥{plan.full_savings:.2f}"
    )

    def _fmt_stock(val: Optional[int]) -> str:
        return "未收录（可加 --online 查实时）" if val is None else str(val)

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
                    f"  - {des:18s} | {tag_txt}{a.original_lcsc or 'NO_LCSC'} ({a.original_mpn}) -> {a.target_lcsc} ({a.target_mpn}, 库存={_fmt_stock(a.target_stock)}) "
                    f"| 预计净省 ¥{a.estimated_net_saving_cny:.2f}"
                )
            elif a.action_type == "hand_solder_dnp":
                print(
                    f"  - {des:18s} | {a.original_lcsc or 'NO_LCSC'} ({a.original_footprint}) -> 改手焊 DNP "
                    f"| 预计净省 ¥{a.estimated_net_saving_cny:.2f}"
                )
            else:
                print(
                    f"  - {des:18s} | {a.original_lcsc or 'NO_LCSC'} ({a.original_mpn}, 库存={_fmt_stock(a.original_stock)})"
                )
            for r in a.reasons:
                print(f"      说明: {r}")
            for rej in a.rejected_candidates[:3]:
                print(f"      已拦截候选 {rej.lcsc_id} ({rej.mpn}): {'; '.join(rej.violations)}")

    protected_keeps = [a for a in plan.protected_actions() if a.tier == "keep"]
    if protected_keeps:
        print(f"\n[🛡 已自动保护 · 敏感/专用器件保持原样] ({len(protected_keeps)})")
        for a in protected_keeps:
            des = ",".join(a.designators)
            tags = ",".join(a.protection_tags) if a.protection_tags else "PROTECTED"
            print(f"  - {des:18s} | {a.original_lcsc or 'NO_LCSC'} ({a.original_mpn}) [{tags}]")
            for r in a.reasons:
                print(f"      保护依据: {r}")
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
    allow_dnp = not getattr(args, "no_plugin_dnp", False)
    rows = simulate_quantities(
        comps,
        qtys=qtys,
        rules=rules,
        exclude_plugins=allow_dnp,
        board_area_cm2=args.board_area_cm2,
        is_jlceda_design=not args.non_jlceda,
    )
    for r in rows:
        q = int(r["qty"])
        q_plan = build_optimization_plan(
            comps,
            qty=q,
            rules=rules,
            catalog=catalog,
            live_client=live_client,
            allow_plugin_dnp=allow_dnp,
            board_area_cm2=args.board_area_cm2,
            is_jlceda_design=not args.non_jlceda,
        )
        uneconomical = [
            ",".join(a.designators)
            for a in q_plan.actions_by_tier("keep")
            if any("不划算" in v for rej in a.rejected_candidates for v in rej.violations)
        ]
        if q_plan.recommendation:
            r["recommended_assembly_side"] = q_plan.recommendation.assembly_side
            r["recommended_mode"] = q_plan.recommendation.mode
            r["optimized_assembly_side"] = q_plan.recommendation.assembly_side
            r["optimized_mode"] = q_plan.recommendation.mode
            r["as_is_total_cny"] = q_plan.baseline_best_total
            r["same_side_before_total_cny"] = q_plan.recommendation.before_total_cny
            r["optimized_safe_total_cny"] = q_plan.recommendation.after_safe_total_cny
            r["optimized_full_total_cny"] = q_plan.recommendation.after_full_total_cny
        r["uneconomical_replacements_at_qty"] = uneconomical

    if args.json:
        print(json.dumps({"board": label, "rule_version": rules.rule_version, "allow_plugin_dnp": allow_dnp, "simulations": rows}, ensure_ascii=False, indent=2))
        return 0
    side_cn = {"top_only": "只贴顶层", "bottom_only": "只贴底层", "both": "双面全贴"}
    mode_cn = {"economic": "经济型", "standard": "标准型"}
    print(f"=== 打样片数动态最优求解 · {label} ({rules.rule_version}, allow_plugin_dnp={allow_dnp}) ===")
    for r in rows:
        disc = " [EDA>1㎡焊点0.005]" if r.get("large_area_joint_discount") else ""
        opt_side = side_cn.get(str(r.get("optimized_assembly_side") or r["recommended_assembly_side"]), str(r["recommended_assembly_side"]))
        opt_mode = mode_cn.get(str(r.get("optimized_mode") or r["recommended_mode"]), str(r["recommended_mode"]))
        same_before = float(r.get("same_side_before_total_cny", r["recommended_total_cny"]))
        opt_total = float(r.get("optimized_full_total_cny", r["recommended_total_cny"]))
        as_is = float(r.get("as_is_total_cny", r["both_sides_recommended_total_cny"]))
        unecon = r.get("uneconomical_replacements_at_qty") or []
        unecon_txt = f" | 大批量保持扩展料: {','.join(unecon)}" if unecon else ""
        print(
            f"Qty={r['qty']:4d} | 推荐: {opt_side}+{opt_mode} | "
            f"原样下单 ¥{as_is:7.2f} -> 同面未替料 ¥{same_before:7.2f} -> 替料优化后 ¥{opt_total:7.2f}"
            f"{unecon_txt}{disc}"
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


def _cmd_doctor(args: argparse.Namespace) -> int:
    res = LcedaCliDeviceProbe.check_doctor()
    catalog = PartCatalog.load_default()
    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    print("=== JLC SMT Cost Saver · 本机环境体检 ===")
    cli_path = res.get("executable") or res.get("cli")
    if cli_path:
        print(f"  ✅ 嘉立创 EDA 专业版 CLI : 已找到 ({cli_path})")
    else:
        print("  ❌ 嘉立创 EDA 专业版 CLI : 未检测到 LCEDA-Pro 可执行文件")
        print("     修复建议：安装嘉立创 EDA 专业版（v4.1+），或通过环境变量 LCEDA_PRO_CLI 指定路径。")
        print("     提示：即使未安装 CLI，仍可直接使用 --bom/--pnp/--netlist 模式与 .eext 面板。")

    if res.get("ok"):
        print("  ✅ 无头 Bridge 与会话校验 : 正常（支持 .eprj3 直接提取、回写与 ERC/DRC 闭环复验）")
    else:
        err_msg = str(res.get("error") or res.get("stderr") or res.get("stdout") or "未知错误").strip()
        short_err = err_msg.splitlines()[0][:180] if err_msg else "未知错误"
        print(f"  ❌ 无头 Bridge 与会话校验 : 失败 ({short_err})")
        if "EPERM" in err_msg or "Operation not permitted" in err_msg:
            print("     修复建议：当前终端处于受限沙箱环境，无法访问本机 LCEDA-Pro 进程；请在普通本机终端中运行。")
        else:
            print("     修复建议：请先手动启动一次嘉立创 EDA 专业版并确认版本 >= 4.1，再重新执行 jlc-smt-saver doctor。")

    print(
        f"  ✅ 离线计价规则与基础库   : {DEFAULT_RULES.rule_version} "
        f"| 已载入 {len(catalog.entries)} 颗常用基础库/高库存料号快照"
    )
    print("  提示：如需查看原始诊断 JSON，请执行 `jlc-smt-saver doctor --json`。")
    return 0 if res.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jlc-smt-saver",
        description="嘉立创 EDA 专业版 SMT 选料省钱与工艺闭环 AI 助手（确定性精算 + 7 条电气红线 + MCP / Agent / .eext）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub_helps = {
        "analyze": "体检工程 SMT 工艺阻断项、电路语境红线与阶梯省钱估算",
        "optimize": "运行四级省钱优化（绿/黄/蓝/红）与嘉立创三贴片层并列报价",
        "export-order": "导出优化前后对比 BOM/PnP 及官网下单页实测对账包",
        "simulate": "模拟不同打样片数（>=2 片）下最优贴片层、工艺档位与替料拐点",
    }
    for name in ("analyze", "optimize", "export-order", "simulate"):
        p = sub.add_parser(name, help=sub_helps[name])
        p.add_argument("--project", help="嘉立创 EDA 专业版工程路径（.eprj2 或 .eprj3）")
        p.add_argument("--board-index", type=int, default=0, help="多 PCB 工程的板卡索引（默认 0）")
        p.add_argument("--bom", help="嘉立创 EDA 专业版导出的 BOM CSV/TSV 路径")
        p.add_argument("--pnp", help="嘉立创 EDA 专业版导出的坐标文件 PnP CSV/TSV 路径")
        p.add_argument("--netlist", help="嘉立创 EDA 专业版导出的网表 netlist.json 路径")
        p.add_argument("--rules", help="可选自定义费率规则校准 JSON 文件")
        p.add_argument("--snapshot", help="可选自定义基础库快照 JSON 文件")
        p.add_argument("--board-area-cm2", type=float, default=None, help="单片 PCB 面积 (cm²)，用于计算 EDA 设计超 1㎡ 焊点半价（¥0.005/焊盘）")
        p.add_argument("--non-jlceda", action="store_true", help="非嘉立创 EDA 设计（关闭超 1㎡ 焊点半价规则）")
        p.add_argument("--online", action="store_true", help="联网查询嘉立创 SMT 公开接口刷新实时库存与单价（断网自动回退离线快照）")
        p.add_argument("--json", action="store_true", help="输出结构化 JSON")
        if name == "analyze":
            p.add_argument("--qty", type=_min_qty_type, default=5, help="贴片片数（>= 2，默认 5）")
            p.set_defaults(func=_cmd_analyze)
        elif name == "optimize":
            p.add_argument("--qty", type=_min_qty_type, default=5, help="贴片片数（>= 2，默认 5）")
            p.add_argument("--no-plugin-dnp", action="store_true", help="保留直插/插件件在 SMT BOM 中，不转为手焊")
            p.add_argument("--export-plan", help="导出结构化优化方案 JSON（用于审阅或写回）")
            p.set_defaults(func=_cmd_optimize)
        elif name == "export-order":
            p.add_argument("--qty", type=_min_qty_type, default=5, help="贴片片数（>= 2，默认 5）")
            p.add_argument("--tiers", default="green,yellow,blue", help="要应用的分级，逗号分隔（默认 green,yellow,blue）")
            p.add_argument("--gerber", help="可选 Gerber 压缩包路径，同步复制到 before/ 与 after/")
            p.add_argument("--out", required=True, help="对账包输出目录")
            p.set_defaults(func=_cmd_export_order)
        else:
            p.add_argument("--qtys", default="2,5,20,50,100", help="逗号分隔的打样片数列表（每项 >= 2）")
            p.add_argument("--no-plugin-dnp", action="store_true", help="保留直插/插件件在 SMT BOM 中（默认与 optimize 一致按手焊 DNP 计算）")
            p.add_argument("--exclude-plugins", action="store_true", help="兼容参数：按手焊 DNP 计算（现已默认开启）")
            p.set_defaults(func=_cmd_simulate)

    p_flip = sub.add_parser("flip-check", help="基于 .epcb2 Courtyard 或坐标文件评估背面贴片翻回正面的空间与语境风险")
    p_flip.add_argument("--epcb2", help=".epcb2 PCB 文件路径（启用精确 Courtyard 空间搜索）")
    p_flip.add_argument("--project", help="嘉立创 EDA 专业版工程路径（.eprj2 或 .eprj3）")
    p_flip.add_argument("--board-index", type=int, default=0)
    p_flip.add_argument("--bom", help="可选 BOM CSV/TSV")
    p_flip.add_argument("--pnp", help="可选 PnP CSV/TSV")
    p_flip.add_argument("--netlist", help="可选 netlist.json")
    p_flip.add_argument("--clearance", type=float, default=0.6, help="正面最小安全间距 (mm)，默认 0.6")
    p_flip.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p_flip.set_defaults(func=_cmd_flip_check)

    p_apply = sub.add_parser("apply", help="将确认后的优化方案安全写回 .eprj3 原理图与 PCB，并自动跑网表等价与 ERC/DRC 门禁")
    p_apply.add_argument("--project", required=True, help=".eprj3 工程目录或文件路径")
    p_apply.add_argument("--board-index", type=int, default=0)
    p_apply.add_argument("--bom", help="可选 BOM 覆盖路径")
    p_apply.add_argument("--pnp", help="可选 PnP 覆盖路径")
    p_apply.add_argument("--netlist", help="可选网表覆盖路径")
    p_apply.add_argument("--rules", help="可选自定义费率规则 JSON 文件")
    p_apply.add_argument("--snapshot", help="可选自定义基础库快照 JSON 文件")
    p_apply.add_argument("--online", action="store_true", help="联网刷新实时库存与单价")
    p_apply.add_argument("--qty", type=_min_qty_type, default=5, help="贴片片数（>= 2，默认 5）")
    p_apply.add_argument("--tiers", default="green,yellow,blue", help="写回分级（默认 green,yellow,blue）")
    p_apply.add_argument("--out-project", help="先克隆 .eprj3 到该目录再写回（保护原工程不被修改）")
    p_apply.add_argument("--artifacts-dir", help="ECO 变更报告及优化后 BOM/PnP 输出目录")
    p_apply.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p_apply.set_defaults(func=_cmd_apply)

    p_agent = sub.add_parser("agent", help="启动多厂商 Tool-Calling AI 工程师（内置 11 家全球模型预设 + 防幻觉审计）")
    p_agent.add_argument("--provider", required=True, help=f"模型厂商 ID（{', '.join(PROVIDER_PRESETS.keys())} 或 custom）")
    p_agent.add_argument("--model", help="覆盖该厂商默认模型名")
    p_agent.add_argument("--api-key", help="显式传入 API Key（默认读取对应环境变量）")
    p_agent.add_argument("--base-url", help="自定义 API 地址（支持 OpenRouter / 硅基流动 / 本地 Ollama）")
    p_agent.add_argument("--protocol", choices=["openai", "anthropic", "gemini"], help="覆盖协议类型")
    p_agent.add_argument("--prompt", default="请全面体检本工程的 SMT 成本与安全红线，按最省钱且绝对不烧板的原则给出可执行建议，并研判所有冲突项与背面贴片方案。", help="自然语言工程要求")
    p_agent.add_argument("--project", help="嘉立创 EDA 专业版工程路径（.eprj2 或 .eprj3）")
    p_agent.add_argument("--board-index", type=int, default=0)
    p_agent.add_argument("--bom", help="BOM CSV/TSV 路径")
    p_agent.add_argument("--pnp", help="PnP CSV/TSV 路径")
    p_agent.add_argument("--netlist", help="netlist.json 路径")
    p_agent.add_argument("--epcb2", help="可选 .epcb2 路径（启用精确 Courtyard 翻面搜索）")
    p_agent.add_argument("--rules", help="可选自定义费率规则 JSON 文件")
    p_agent.add_argument("--snapshot", help="可选自定义基础库快照 JSON 文件")
    p_agent.add_argument("--board-area-cm2", type=float, default=None)
    p_agent.add_argument("--non-jlceda", action="store_true")
    p_agent.add_argument("--online", action="store_true")
    p_agent.add_argument("--qty", type=_min_qty_type, default=5, help="贴片片数（>= 2，默认 5）")
    p_agent.add_argument("--max-turns", type=int, default=8)
    p_agent.add_argument("--timeout", type=float, default=90.0)
    p_agent.add_argument("--save-trace", help="保存可复现的完整工具调用轨迹 JSON 文件")
    p_agent.add_argument("--json", action="store_true")
    p_agent.set_defaults(func=_cmd_agent)

    p_prov = sub.add_parser("providers", help="查看内置 11 家全球大模型厂商预设与本机 API Key 就绪状态")
    p_prov.add_argument("--json", action="store_true", help="输出结构化 JSON")
    p_prov.set_defaults(func=_cmd_providers)

    p_mcp = sub.add_parser("mcp", help="启动零依赖 stdio MCP Server（兼容 WorkBuddy / Antigravity / Claude Code / Codex / Trae）")
    p_mcp.add_argument("--print-config", action="store_true", help="打印带绝对路径的 mcpServers JSON 配置并退出")
    p_mcp.set_defaults(func=_cmd_mcp)

    p_rules = sub.add_parser("rules-info", help="查看当前生效的国内嘉立创 SMT 费率规则详情（JSON）")
    p_rules.add_argument("--rules", help="可选自定义费率规则 JSON 文件")
    p_rules.set_defaults(func=_cmd_rules_info)

    p_doc = sub.add_parser("doctor", help="检查本机嘉立创 EDA 专业版 CLI、Bridge 连接与离线规则库状态")
    p_doc.add_argument("--json", action="store_true", help="输出原始 JSON 诊断详情")
    p_doc.set_defaults(func=_cmd_doctor)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
