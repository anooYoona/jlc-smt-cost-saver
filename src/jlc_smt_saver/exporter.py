"""Export JLC SMT checkout-ready Before/After BOM + PnP verification packs."""

from __future__ import annotations

import csv
import shutil
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from .catalog import PartCatalog
from .models import ComponentRecord, CostBreakdown
from .optimizer import OptimizationPlan, _apply_actions_to_components


def _write_jlc_bom_csv(
    path: Path, components: List[ComponentRecord], dnp_designators: Set[str]
) -> int:
    """Write JLC SMT checkout-compatible UTF-8-SIG BOM CSV grouped by part."""
    groups: "OrderedDict[Tuple[str, str, str], List[ComponentRecord]]" = OrderedDict()
    for c in components:
        if not c.add_into_bom or c.designator in dnp_designators:
            continue
        comment = c.value or c.comment or c.mpn or c.designator
        key = (c.lcsc_id.upper(), c.footprint, comment)
        groups.setdefault(key, []).append(c)

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for (lcsc, fp, comment), grp in groups.items():
            designators = ",".join(x.designator for x in grp)
            writer.writerow([comment, designators, fp, lcsc])
    return len(groups)


def _write_jlc_pnp_csv(
    path: Path, components: List[ComponentRecord], dnp_designators: Set[str]
) -> int:
    """Write JLC SMT checkout-compatible UTF-8-SIG Pick-and-Place CSV."""
    rows = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for c in components:
            if not c.add_into_bom or not c.convert_to_pcb or c.designator in dnp_designators:
                continue
            if c.mid_x_mm is None or c.mid_y_mm is None:
                continue
            layer = "Bottom" if c.side == "bottom" else "Top"
            rot = int(c.rotation_deg) if float(c.rotation_deg).is_integer() else round(c.rotation_deg, 2)
            writer.writerow(
                [
                    c.designator,
                    f"{c.mid_x_mm:.3f}mm",
                    f"{c.mid_y_mm:.3f}mm",
                    layer,
                    str(rot),
                ]
            )
            rows += 1
    return rows


def _fmt_breakdown_row(label: str, cb: CostBreakdown) -> str:
    ext_total = cb.extended_types + cb.unknown_types
    pack_note = f" + 包¥{cb.packaging_fee:.2f}" if cb.packaging_fee > 0 else ""
    return (
        f"| {label} | `{cb.mode}` ({'可用' if cb.eligible else '不可用'}) | "
        f"{cb.basic_types + ext_total} ({cb.basic_types} / {ext_total} / {cb.plugin_types}) | "
        f"¥{cb.setup_fee:.2f} | ¥{cb.stencil_fee:.2f} | "
        f"¥{cb.basic_feeder_fee + cb.extended_feeder_fee:.2f} | "
        f"¥{cb.joint_cost + cb.plugin_cost:.2f}{pack_note} | "
        f"**¥{cb.processing_fee:.2f}** | ¥{cb.component_cost:.2f} | **¥{cb.total_cost:.2f}** |"
    )


def export_checkout_verification_pack(
    components: List[ComponentRecord],
    plan: OptimizationPlan,
    catalog: PartCatalog,
    output_dir: str | Path,
    tiers: Set[str],
    gerber_path: Optional[str | Path] = None,
    board_label: str = "Board",
) -> Dict[str, object]:
    """Export before/ and after/ JLC SMT checkout-ready files plus CHECKOUT_VERIFY.md."""
    out_root = Path(output_dir)
    before_dir = out_root / "before"
    after_dir = out_root / "after"
    before_dir.mkdir(parents=True, exist_ok=True)
    after_dir.mkdir(parents=True, exist_ok=True)

    # Enrich copies so before/ and after/ have consistent metadata
    working = [ComponentRecord(**c.__dict__) for c in components]
    catalog.enrich_components(working)

    after_comps, after_dnp = _apply_actions_to_components(working, plan.actions, tiers, catalog)

    before_bom_rows = _write_jlc_bom_csv(before_dir / "BOM.csv", working, set())
    before_pnp_rows = _write_jlc_pnp_csv(before_dir / "PnP.csv", working, set())
    after_bom_rows = _write_jlc_bom_csv(after_dir / "BOM_optimized.csv", after_comps, after_dnp)
    after_pnp_rows = _write_jlc_pnp_csv(after_dir / "PnP_optimized.csv", after_comps, after_dnp)

    gerber_copied = False
    if gerber_path and Path(gerber_path).exists():
        gsrc = Path(gerber_path)
        shutil.copy2(gsrc, before_dir / gsrc.name)
        shutil.copy2(gsrc, after_dir / gsrc.name)
        gerber_copied = True

    use_full = "yellow" in tiers
    before_cb = (
        plan.baseline_economic if plan.baseline_best_mode == "economic" else plan.baseline_standard
    )
    after_cb = (
        (plan.full_economic if plan.full_best_mode == "economic" else plan.full_standard)
        if use_full
        else (
            plan.conservative_economic
            if plan.conservative_best_mode == "economic"
            else plan.conservative_standard
        )
    )

    applied_actions = [a for a in plan.actions if a.tier in tiers]
    red_alerts = plan.actions_by_tier("red")

    lines = [
        f"# 嘉立创 SMT 官网实测对账单 · {board_label}",
        "",
        f"- **打样片数**：`{plan.qty}` 片",
        f"- **应用优化级别**：`{' + '.join(sorted(tiers))}`",
        f"- **估算规则版本**：`{plan.rule_version}`（快照：`{plan.catalog_updated_at}`）",
        f"- **可直接上传文件**：",
        f"  - 优化前：`before/BOM.csv`（{before_bom_rows} 料种）+ `before/PnP.csv`（{before_pnp_rows} 器件）"
        + (" + Gerber" if gerber_copied else ""),
        f"  - 优化后：`after/BOM_optimized.csv`（{after_bom_rows} 料种）+ `after/PnP_optimized.csv`（{after_pnp_rows} 器件）"
        + (" + Gerber" if gerber_copied else ""),
        "",
        "## 一、引擎预估费用明细（已按官网同款拆分为「SMT 加工费」与「元器件费」）",
        "",
        "| 阶段 | 推荐工艺 | 总料种 (基础/扩展/插件) | 工程费 | 钢网费 | 换料费 | 焊点/插件费 | **SMT 加工费小计** | 元器件预估费 | **预估总计** |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        _fmt_breakdown_row("优化前（Before）", before_cb),
        _fmt_breakdown_row("优化后（After）", after_cb),
        "",
        f"- **预计节省 SMT 加工费**：`¥{before_cb.processing_fee - after_cb.processing_fee:.2f}`",
        f"- **预计节省总金额（含料费）**：`¥{before_cb.total_cost - after_cb.total_cost:.2f}`",
        "",
        "## 一（续）、不改设计 · 嘉立创三贴片层并列报价（对应官网单选：只贴顶层 / 只贴底层 / 顶层,底层全贴）",
        "",
        "| 嘉立创贴片层选项 | 优化前（工艺 / 加工费 / 总计） | 优化后绿+蓝（省） | 优化后绿+黄+蓝（省） | 另一面手焊说明 |",
        "| :--- | :---: | :---: | :---: | :--- |",
    ]
    for sc in plan.side_comparisons:
        manual_txt = (
            f"手焊 {sc.other_side_manual_count} 颗（{', '.join(sc.other_side_manual_designators[:6])}{'…' if sc.other_side_manual_count > 6 else ''}）"
            if sc.other_side_manual_count > 0
            else "无需手焊另一面贴片"
        )
        lines.append(
            f"| **{sc.label}** | `{sc.before_mode}` · 加工 ¥{sc.before_processing_fee:.2f} / 总 ¥{sc.before_total:.2f} | "
            f"¥{sc.after_safe_total:.2f} (**省 ¥{sc.after_safe_saving:.2f}**) | "
            f"¥{sc.after_full_total:.2f} (**省 ¥{sc.after_full_saving:.2f}**) | {manual_txt} |"
        )
    lines.extend([
        "",
        "## 二、嘉立创官网实际计价回填表（请上传 before / after 后填入校准）",
        "",
        "| 核对项 | 官网优化前实测 | 官网优化后实测 | 官网实际省钱 | 备注/差异 |",
        "| :--- | :---: | :---: | :---: | :--- |",
        "| 工艺类型（经济型 / 标准型） | | | | |",
        "| 工程费 | | | | |",
        "| 钢网费 | | | | |",
        "| 扩展库换料费（及扩展库种数） | | | | |",
        "| 贴片焊点费 + 插件费 | | | | |",
        "| **SMT 加工费小计** | | | | |",
        "| 元器件总价 | | | | |",
        "| **订单总价** | | | | |",
        "",
        f"## 三、本次已写入 `after/` 的优化清单（{len(applied_actions)} 项）",
        "",
    ])
    for a in applied_actions:
        des = ",".join(a.designators)
        if a.action_type in ("replace_basic", "bind_basic"):
            verb = "自动选型补绑" if a.action_type == "bind_basic" else "基础库替换"
            lines.append(
                f"- **[{a.tier.upper()}·{verb}]** `{des}`：`{a.original_lcsc or '缺失C编'}` ({a.original_mpn}) → **`{a.target_lcsc}`** ({a.target_mpn}，库存 {a.target_stock}) — 预计净省 ¥{a.estimated_net_saving_cny:.2f}"
            )
        elif a.action_type == "hand_solder_dnp":
            lines.append(
                f"- **[{a.tier.upper()}]** `{des}`：`{a.original_lcsc or 'NO_LCSC'}` ({a.original_footprint}) → **移出 SMT 改手焊 (DNP)** — 预计净省 ¥{a.estimated_net_saving_cny:.2f}"
            )

    if red_alerts:
        lines.extend(["", f"## 四、未自动改动的红灯告警 / 0 库存排雷项（{len(red_alerts)} 项，上传官网时请注意）", ""])
        for a in red_alerts:
            des = ",".join(a.designators)
            lines.append(
                f"- **[RED]** `{des}`：`{a.original_lcsc or 'NO_LCSC'}` ({a.original_mpn}，库存={a.original_stock}) — {'; '.join(a.reasons)}"
            )

    verify_md = out_root / "CHECKOUT_VERIFY.md"
    verify_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "output_dir": str(out_root),
        "before_bom": str(before_dir / "BOM.csv"),
        "before_pnp": str(before_dir / "PnP.csv"),
        "after_bom": str(after_dir / "BOM_optimized.csv"),
        "after_pnp": str(after_dir / "PnP_optimized.csv"),
        "verify_md": str(verify_md),
        "before_bom_rows": before_bom_rows,
        "after_bom_rows": after_bom_rows,
        "before_pnp_rows": before_pnp_rows,
        "after_pnp_rows": after_pnp_rows,
        "gerber_copied": gerber_copied,
        "processing_fee_saving_cny": round(before_cb.processing_fee - after_cb.processing_fee, 2),
        "total_saving_cny": round(before_cb.total_cost - after_cb.total_cost, 2),
    }
