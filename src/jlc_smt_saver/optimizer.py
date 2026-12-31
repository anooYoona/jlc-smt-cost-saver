"""4-Tier SMT replacement & hand-solder optimization engine (Green / Yellow / Blue / Red)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .catalog import CatalogEntry, JlcpcbSmtClient, PartCatalog
from .context_analyzer import analyze_circuit_context, validate_replacement_candidate
from .cost_engine import (
    choose_best_practical_side,
    choose_optimal_mode,
    evaluate_assembly_side_matrix,
    evaluate_process_and_cost,
)
from .models import ComponentRecord, CostBreakdown, NetSensitivity
from .rules import DEFAULT_RULES, SmtRuleConfig
from .specs import (
    infer_category,
    normalize_package,
    parse_passive_si,
    parse_resistor_mpn_ohms,
    values_match,
)


@dataclass
class RejectedCandidate:
    """Explicit audit record of an unsafe candidate blocked by deterministic redlines."""

    lcsc_id: str
    mpn: str
    violations: List[str]


@dataclass
class OptimizationAction:
    """Concrete BOM-group action produced by the 4-tier optimizer."""

    tier: str  # "green" | "yellow" | "blue" | "red" | "keep"
    action_type: str  # "replace_basic" | "hand_solder_dnp" | "blocked_alert" | "keep_basic" | "keep_extended"
    bom_key: str
    designators: List[str]
    original_lcsc: str
    original_mpn: str
    original_footprint: str
    original_class: str
    original_stock: Optional[int]
    target_lcsc: str = ""
    target_mpn: str = ""
    target_class: str = ""
    target_stock: Optional[int] = None
    estimated_feeder_saving_cny: float = 0.0
    estimated_price_delta_cny: float = 0.0
    estimated_net_saving_cny: float = 0.0
    reasons: List[str] = field(default_factory=list)
    rejected_candidates: List[RejectedCandidate] = field(default_factory=list)
    is_protected: bool = False
    protection_tags: List[str] = field(default_factory=list)


@dataclass
class SideComparisonRow:
    """Before vs After cost summary for one JLC native assembly-side choice (no PCB layout edit)."""

    assembly_side: str  # "top_only" | "bottom_only" | "both"
    label: str
    before_mode: str
    before_processing_fee: float
    before_component_cost: float
    before_total: float
    after_safe_mode: str
    after_safe_processing_fee: float
    after_safe_total: float
    after_safe_saving: float
    after_full_mode: str
    after_full_processing_fee: float
    after_full_total: float
    after_full_saving: float
    other_side_manual_count: int
    other_side_manual_designators: List[str] = field(default_factory=list)
    assembled_smd_count: int = 0
    other_side_unhand_solderable: List[str] = field(default_factory=list)
    practical: bool = True
    impractical_reason: str = ""


@dataclass
class RecommendationSummary:
    """Clear single top-level recommendation chosen from practically buildable assembly sides."""

    assembly_side: str  # "top_only" | "bottom_only" | "both"
    assembly_side_label: str
    mode: str  # "economic" | "standard"
    mode_label: str
    before_total_cny: float
    after_safe_total_cny: float
    after_full_total_cny: float
    saving_vs_as_is_cny: float
    saving_vs_same_side_cny: float
    other_side_manual_count: int
    other_side_manual_designators: List[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class OptimizationPlan:
    """Complete Before/After optimization plan ready for AI explanation & M2 .eprj3 writeback."""

    qty: int
    rule_version: str
    catalog_updated_at: str
    baseline_economic: CostBreakdown
    baseline_standard: CostBreakdown
    baseline_best_mode: str
    baseline_best_total: float
    conservative_economic: CostBreakdown  # Green + Blue applied
    conservative_standard: CostBreakdown
    conservative_best_mode: str
    conservative_best_total: float
    conservative_savings: float
    full_economic: CostBreakdown  # Green + Yellow + Blue applied
    full_standard: CostBreakdown
    full_best_mode: str
    full_best_total: float
    full_savings: float
    side_comparisons: List[SideComparisonRow] = field(default_factory=list)
    actions: List[OptimizationAction] = field(default_factory=list)
    enrichment_notes: List[str] = field(default_factory=list)
    recommendation: Optional[RecommendationSummary] = None

    def actions_by_tier(self, tier: str) -> List[OptimizationAction]:
        return [a for a in self.actions if a.tier == tier]

    def protected_actions(self) -> List[OptimizationAction]:
        return [a for a in self.actions if a.is_protected]


def _is_pseudo_lcsc_id(lcsc_id: str) -> bool:
    """Detect EasyEDA community pseudo-IDs (e.g. C9900059493) that cannot be SMT-assembled."""
    s = (lcsc_id or "").strip().upper()
    return s.startswith("C99") and len(s) >= 10 and s[1:].isdigit()


def _normalize_comp_footprint_for_validation(comp: ComponentRecord) -> ComponentRecord:
    """Return a shallow clone with normalized package token for exact passive matching."""
    cat = infer_category(comp.designator, comp.description, comp.footprint, comp.mpn)
    norm_fp = normalize_package(comp.footprint, category=cat)
    return ComponentRecord(**{**comp.__dict__, "footprint": norm_fp or comp.footprint})


def _apply_actions_to_components(
    components: List[ComponentRecord],
    actions: List[OptimizationAction],
    allowed_tiers: Set[str],
    catalog: PartCatalog,
) -> Tuple[List[ComponentRecord], Set[str]]:
    """Simulate applying selected tier actions to produce the post-optimization component list."""
    by_bom_action: Dict[str, OptimizationAction] = {
        a.bom_key: a for a in actions if a.tier in allowed_tiers
    }
    updated: List[ComponentRecord] = []
    dnp_des: Set[str] = set()

    for comp in components:
        act = by_bom_action.get(comp.bom_key)
        if not act:
            updated.append(comp)
            continue
        if act.action_type == "hand_solder_dnp":
            dnp_des.add(comp.designator)
            updated.append(comp)
        elif act.action_type in ("replace_basic", "bind_basic") and act.target_lcsc:
            entry = catalog.get(act.target_lcsc)
            updated.append(
                ComponentRecord(
                    **{
                        **comp.__dict__,
                        "lcsc_id": act.target_lcsc,
                        "mpn": act.target_mpn or comp.mpn,
                        "part_class": act.target_class or "basic",
                        "stock_count": (
                            entry.stock_count
                            if entry and entry.stock_count is not None
                            else act.target_stock
                        ),
                        "unit_price_cny": (
                            entry.unit_price_cny
                            if entry and entry.unit_price_cny is not None
                            else comp.unit_price_cny
                        ),
                    }
                )
            )
        else:
            updated.append(comp)
    return updated, dnp_des


def build_optimization_plan(
    components: List[ComponentRecord],
    qty: int = 5,
    rules: SmtRuleConfig = DEFAULT_RULES,
    catalog: Optional[PartCatalog] = None,
    live_client: Optional[JlcpcbSmtClient] = None,
    allow_plugin_dnp: bool = True,
    board_area_cm2: Optional[float] = None,
    is_jlceda_design: bool = True,
) -> OptimizationPlan:
    """Run enrichment, circuit redline extraction, 4-tier BOM-group matching, and cost closure."""
    cat_db = catalog or PartCatalog.load_default()
    # Work on clean copies so caller objects are never mutated unexpectedly
    working = [ComponentRecord(**c.__dict__) for c in components]
    enrichment_notes = cat_db.enrich_components(working, live_client=live_client)

    sensitivities: Dict[str, NetSensitivity] = analyze_circuit_context(working)

    # Baseline cost
    base_e = evaluate_process_and_cost(
        working,
        qty=qty,
        mode="economic",
        rules=rules,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    base_s = evaluate_process_and_cost(
        working,
        qty=qty,
        mode="standard",
        rules=rules,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    base_mode, base_total = choose_optimal_mode(base_e, base_s)

    # Group BOM components atomically by bom_key (feeder fees are charged per unique BOM type!)
    groups: Dict[str, List[ComponentRecord]] = {}
    for c in working:
        if not c.add_into_bom:
            continue
        groups.setdefault(c.bom_key, []).append(c)

    actions: List[OptimizationAction] = []
    # Nominal feeder fee saving for replacing 1 extended BOM type under economic mode
    econ_ext_fee = rules.economic_extended_feeder_fee

    for bom_key, group in groups.items():
        rep = group[0]
        des_list = [c.designator for c in group]
        is_zero_stock = rep.stock_count is not None and rep.stock_count <= 0

        # Case A: Through-hole / Plugin parts -> Blue-tier hand-solder DNP recommendation
        if rep.mount_type == "plugin":
            if allow_plugin_dnp:
                plugin_joints = sum(c.pin_count for c in group)
                joint_save = round(plugin_joints * qty * rules.economic_plugin_joint_fee, 2)
                feeder_save = (
                    econ_ext_fee if rep.part_class in ("extended", "unknown") else 0.0
                )
                reasons = [
                    "直插/插件器件适合手焊，移出 SMT BOM（DNP）可省换料费与插件焊点费",
                ]
                if is_zero_stock:
                    reasons.append("同时消除 0 库存阻断，无需改动 PCB")
                actions.append(
                    OptimizationAction(
                        tier="blue",
                        action_type="hand_solder_dnp",
                        bom_key=bom_key,
                        designators=des_list,
                        original_lcsc=rep.lcsc_id,
                        original_mpn=rep.mpn,
                        original_footprint=rep.footprint,
                        original_class=rep.part_class,
                        original_stock=rep.stock_count,
                        estimated_feeder_saving_cny=feeder_save,
                        estimated_net_saving_cny=round(feeder_save + joint_save, 2),
                        reasons=reasons,
                    )
                )
            else:
                tier = "red" if is_zero_stock else "keep"
                actions.append(
                    OptimizationAction(
                        tier=tier,
                        action_type="blocked_alert" if is_zero_stock else "keep_extended",
                        bom_key=bom_key,
                        designators=des_list,
                        original_lcsc=rep.lcsc_id,
                        original_mpn=rep.mpn,
                        original_footprint=rep.footprint,
                        original_class=rep.part_class,
                        original_stock=rep.stock_count,
                        reasons=["用户已禁用插件改手焊（--no-plugin-dnp），保持贴装"],
                    )
                )
            continue

        # Case B: Community pseudo-LCSC ID (C99...) -> Red alert (never silently ignore)
        if _is_pseudo_lcsc_id(rep.lcsc_id):
            actions.append(
                OptimizationAction(
                    tier="red",
                    action_type="blocked_alert",
                    bom_key=bom_key,
                    designators=des_list,
                    original_lcsc=rep.lcsc_id,
                    original_mpn=rep.mpn,
                    original_footprint=rep.footprint,
                    original_class=rep.part_class,
                    original_stock=rep.stock_count,
                    reasons=[
                        f"社区伪 C 编号 '{rep.lcsc_id}' 不在嘉立创 SMT 物料目录，请替换为已核验真实 C 编号或改手焊"
                    ],
                )
            )
            continue

        # Case B2: Missing LCSC ID -> Auto-select verified Basic Part if specs are clear & conflict-free!
        if not rep.lcsc_id:
            cat = infer_category(rep.designator, rep.description, rep.footprint, rep.mpn)
            pkg_norm = normalize_package(rep.footprint, category=cat)
            # Check Value vs MPN copy-paste conflict (e.g. Value='10K' with leftover MPN='0603WAF470JT5E' [47Ω])
            conflict_msg: Optional[str] = None
            if cat == "R" and rep.value and rep.mpn:
                val_ohm = parse_passive_si("R", rep.value)
                mpn_ohm = parse_resistor_mpn_ohms(rep.mpn)
                if val_ohm is not None and mpn_ohm is not None and not values_match(val_ohm, mpn_ohm):
                    conflict_msg = (
                        f"参数冲突拦截：Value='{rep.value}' ({val_ohm:g}Ω) 与残留 MPN='{rep.mpn}' ({mpn_ohm:g}Ω) 矛盾！"
                        "请 AI/工程师先结合电路确认真实阻值再自动绑定"
                    )

            raw_bind_cands = cat_db.find_candidates_for_component(rep) if not conflict_msg else []
            chosen_bind: Optional[Tuple[CatalogEntry, List[str]]] = None
            bind_rejected: List[RejectedCandidate] = []

            for entry in raw_bind_cands:
                cand = entry.to_candidate(fallback_footprint=rep.footprint)
                all_ok = True
                notes_acc: List[str] = []
                viols_acc: List[str] = []
                for inst in group:
                    inst_norm = _normalize_comp_footprint_for_validation(inst)
                    sens = sensitivities[inst.designator]
                    res = validate_replacement_candidate(inst_norm, sens, cand)
                    if not res.allowed:
                        all_ok = False
                        for v in res.violations:
                            msg = f"{inst.designator}: {v}"
                            if msg not in viols_acc:
                                viols_acc.append(msg)
                    else:
                        for n in res.notes:
                            if n not in notes_acc:
                                notes_acc.append(n)
                if all_ok:
                    chosen_bind = (entry, notes_acc)
                    break
                bind_rejected.append(
                    RejectedCandidate(lcsc_id=entry.lcsc_id, mpn=entry.mpn, violations=viols_acc)
                )

            if chosen_bind is not None and cat in ("R", "C", "L"):
                entry, _notes = chosen_bind
                est_price = round((entry.unit_price_cny or 0.0) * len(group) * qty, 2)
                actions.append(
                    OptimizationAction(
                        tier="yellow",
                        action_type="bind_basic",
                        bom_key=bom_key,
                        designators=des_list,
                        original_lcsc="",
                        original_mpn=rep.mpn or rep.value or rep.comment,
                        original_footprint=rep.footprint,
                        original_class="unknown",
                        original_stock=None,
                        target_lcsc=entry.lcsc_id,
                        target_mpn=entry.mpn,
                        target_class=entry.part_class,
                        target_stock=entry.stock_count,
                        estimated_feeder_saving_cny=econ_ext_fee,
                        estimated_price_delta_cny=est_price,
                        estimated_net_saving_cny=round(econ_ext_fee - est_price, 2),
                        reasons=[
                            f"缺失 C 编号自动选型：按 {pkg_norm} {rep.value or rep.comment} 匹配高库存基础库 {entry.lcsc_id}（现货 {entry.stock_count}），确认后可免扩展换料费并直接打通 SMT 下单"
                        ],
                        rejected_candidates=bind_rejected,
                    )
                )
            else:
                reasons_missing: List[str] = []
                if conflict_msg:
                    reasons_missing.append(conflict_msg)
                    # Also show suggested Basic Parts for the Value side so user/AI can one-click resolve
                    val_cands = cat_db.find_candidates_for_component(
                        ComponentRecord(**{**rep.__dict__, "mpn": ""})
                    )
                    if val_cands:
                        top_c = val_cands[0]
                        reasons_missing.append(
                            f"若确认按 Value='{rep.value}' 选型，推荐基础库 {top_c.lcsc_id} ({top_c.mpn}，现货 {top_c.stock_count})"
                        )
                elif cat == "LED":
                    led_cands = [
                        e for e in cat_db.entries.values()
                        if e.category == "LED" and e.part_class == "basic" and e.package_norm == pkg_norm
                    ]
                    if led_cands:
                        pin_note = ""
                        if rep.pin_names:
                            orig_p1 = rep.pin_names.get("1", "").upper()
                            orig_p2 = rep.pin_names.get("2", "").upper()
                            pin_note = f"（原封装极性 Pin1={orig_p1 or '?'}, Pin2={orig_p2 or '?'}；选型时须核对极性，避免反焊）"
                        opts_list = []
                        for e in sorted(led_cands, key=lambda x: (-(x.stock_count or 0), x.lcsc_id)):
                            p_tag = ""
                            if rep.pin_names and e.pin_names:
                                orig_c1 = "A" if rep.pin_names.get("1", "").upper() in ("A", "ANODE", "+") else "K"
                                cand_c1 = "A" if e.pin_names.get("1", "").upper() in ("A", "ANODE", "+") else "K"
                                if orig_c1 != cand_c1:
                                    p_tag = "[极性相反!]"
                            opts_list.append(f"{e.lcsc_id}({e.mpn}{p_tag})")
                        opts = ", ".join(opts_list)
                        reasons_missing.append(
                            f"缺失 C 编号且未标明发光颜色；可选 {pkg_norm} 基础库候选：{opts}{pin_note}"
                        )
                    else:
                        reasons_missing.append("缺失立创 C 编号与 LED 发光颜色，请确认后绑定真实料号或改手焊 DNP")
                else:
                    reasons_missing.append(
                        f"缺失立创 C 编号（{pkg_norm} {rep.value or rep.mpn}），请绑定已核验料号或改手焊 DNP"
                    )
                actions.append(
                    OptimizationAction(
                        tier="red",
                        action_type="blocked_alert",
                        bom_key=bom_key,
                        designators=des_list,
                        original_lcsc="",
                        original_mpn=rep.mpn or rep.value or rep.comment,
                        original_footprint=rep.footprint,
                        original_class=rep.part_class,
                        original_stock=None,
                        reasons=reasons_missing,
                        rejected_candidates=bind_rejected,
                    )
                )
            continue

        # Case C: Already Basic/Preferred and in stock -> Keep Basic!
        if rep.part_class in ("basic", "preferred") and not is_zero_stock:
            actions.append(
                OptimizationAction(
                    tier="keep",
                    action_type="keep_basic",
                    bom_key=bom_key,
                    designators=des_list,
                    original_lcsc=rep.lcsc_id,
                    original_mpn=rep.mpn,
                    original_footprint=rep.footprint,
                    original_class=rep.part_class,
                    original_stock=rep.stock_count,
                    reasons=["已是有现货基础库/优选库物料（经济型免换料费）"],
                )
            )
            continue

        # Case D: Extended, Unknown, or Zero-Stock SMD -> evaluate Basic candidates across ALL instances in group!
        raw_candidates: List[CatalogEntry] = cat_db.find_candidates_for_component(rep)
        rejected: List[RejectedCandidate] = []
        best_green: Optional[Tuple[CatalogEntry, List[str], float, float]] = None
        best_yellow: Optional[Tuple[CatalogEntry, List[str], float, float]] = None

        for entry in raw_candidates:
            cand = entry.to_candidate(fallback_footprint=rep.footprint)
            all_ok = True
            group_tier = "green"
            group_notes: List[str] = []
            group_violations: List[str] = []

            for inst in group:
                inst_norm = _normalize_comp_footprint_for_validation(inst)
                sens = sensitivities[inst.designator]
                res = validate_replacement_candidate(inst_norm, sens, cand)
                if not res.allowed:
                    all_ok = False
                    for v in res.violations:
                        msg = f"{inst.designator}: {v}"
                        if msg not in group_violations:
                            group_violations.append(msg)
                else:
                    if res.tier == "yellow":
                        group_tier = "yellow"
                    for n in res.notes:
                        if n not in group_notes:
                            group_notes.append(n)

            if not all_ok:
                rejected.append(
                    RejectedCandidate(
                        lcsc_id=entry.lcsc_id,
                        mpn=entry.mpn,
                        violations=group_violations,
                    )
                )
                continue

            # Economic net-saving calculation at target qty
            feeder_save = econ_ext_fee if rep.part_class in ("extended", "unknown") else 0.0
            price_delta = 0.0
            if rep.unit_price_cny is not None and entry.unit_price_cny is not None:
                price_delta = round((entry.unit_price_cny - rep.unit_price_cny) * len(group) * qty, 2)
            net_saving = round(feeder_save - price_delta, 2)

            # Skip replacement if it loses money at high qty AND original is in stock
            if not is_zero_stock and net_saving <= 0.0:
                rejected.append(
                    RejectedCandidate(
                        lcsc_id=entry.lcsc_id,
                        mpn=entry.mpn,
                        violations=[
                            f"{qty} 片时不划算：元器件价差 +¥{price_delta:.2f} 超过换料费节省 ¥{feeder_save:.2f}"
                        ],
                    )
                )
                continue

            if group_tier == "green" and best_green is None:
                best_green = (entry, group_notes, price_delta, net_saving)
            elif group_tier == "yellow" and best_yellow is None:
                best_yellow = (entry, group_notes, price_delta, net_saving)

        chosen = best_green or best_yellow
        if chosen is not None:
            entry, notes, price_delta, net_saving = chosen
            tier = "green" if best_green is not None else "yellow"
            reasons = list(notes)
            if is_zero_stock:
                reasons.insert(0, f"解决 {rep.lcsc_id} 0 库存问题，切换至高库存基础库（现货 {entry.stock_count}）")
            actions.append(
                OptimizationAction(
                    tier=tier,
                    action_type="replace_basic",
                    bom_key=bom_key,
                    designators=des_list,
                    original_lcsc=rep.lcsc_id,
                    original_mpn=rep.mpn,
                    original_footprint=rep.footprint,
                    original_class=rep.part_class,
                    original_stock=rep.stock_count,
                    target_lcsc=entry.lcsc_id,
                    target_mpn=entry.mpn,
                    target_class=entry.part_class,
                    target_stock=entry.stock_count,
                    estimated_feeder_saving_cny=econ_ext_fee if rep.part_class != "basic" else 0.0,
                    estimated_price_delta_cny=price_delta,
                    estimated_net_saving_cny=net_saving,
                    reasons=reasons,
                    rejected_candidates=rejected,
                )
            )
        else:
            # Collect electrical protection tags across all instances in this BOM group
            group_prot_tags: List[str] = []
            group_prot_reasons: List[str] = []
            for inst in group:
                s = sensitivities[inst.designator]
                for t in s.risk_tags:
                    if t in (
                        "THERMISTOR_SENSOR",
                        "HIGH_VOLTAGE_RAIL",
                        "FEEDBACK_DIVIDER",
                        "CURRENT_SENSE",
                        "TIMING_OR_XTAL",
                        "PD_OR_PROTOCOL_SET",
                        "ESD_OR_USB_DATA",
                    ) and t not in group_prot_tags:
                        group_prot_tags.append(t)
                for r_txt in s.reasons:
                    if r_txt not in group_prot_reasons and "分类信息" not in r_txt:
                        group_prot_reasons.append(r_txt)
            # Also detect NTC/PTC from MPN/description even if net name is generic
            comp_blob = f"{rep.mpn} {rep.comment} {rep.description}".upper()
            if ("NTC" in comp_blob or "THERMISTOR" in comp_blob or "SDNT" in comp_blob) and "THERMISTOR_SENSOR" not in group_prot_tags:
                group_prot_tags.append("THERMISTOR_SENSOR")

            # No safe & economical replacement found
            safety_rejections = [
                r
                for r in rejected
                if any("不划算" not in v for v in r.violations)
            ]
            if is_zero_stock or safety_rejections:
                reasons = []
                if is_zero_stock:
                    reasons.append(f"{rep.lcsc_id} SMT 库存为 0，需人工选型替代或改手焊")
                if safety_rejections:
                    reasons.append(
                        f"已按电气/引脚红线拦截 {len(safety_rejections)} 颗不安全基础库候选"
                    )
                actions.append(
                    OptimizationAction(
                        tier="red",
                        action_type="blocked_alert",
                        bom_key=bom_key,
                        designators=des_list,
                        original_lcsc=rep.lcsc_id,
                        original_mpn=rep.mpn,
                        original_footprint=rep.footprint,
                        original_class=rep.part_class,
                        original_stock=rep.stock_count,
                        reasons=reasons,
                        rejected_candidates=rejected,
                        is_protected=bool(group_prot_tags or safety_rejections),
                        protection_tags=group_prot_tags,
                    )
                )
            else:
                is_prot = bool(group_prot_tags)
                if "THERMISTOR_SENSOR" in group_prot_tags:
                    keep_reasons = [
                        "热敏电阻保护（NTC/PTC 感温器件）：严禁替换为普通固定阻值电阻，已自动保持原料"
                    ]
                elif rejected:
                    keep_reasons = [
                        f"{qty} 片时保持原扩展料更划算：基础库替料价差高于换料费节省（反复打样可考虑整盘私有库 ¥5/种）"
                    ]
                elif group_prot_reasons:
                    keep_reasons = [
                        f"专用/敏感扩展件保护：{'；'.join(group_prot_reasons[:2])}，无等价基础库替代，已自动保持原料"
                    ]
                else:
                    keep_reasons = [
                        "专用扩展库器件无等价基础库替代，保持原料（复购/批量可考虑整盘私有库 ¥5/种）"
                    ]
                actions.append(
                    OptimizationAction(
                        tier="keep",
                        action_type="keep_extended",
                        bom_key=bom_key,
                        designators=des_list,
                        original_lcsc=rep.lcsc_id,
                        original_mpn=rep.mpn,
                        original_footprint=rep.footprint,
                        original_class=rep.part_class,
                        original_stock=rep.stock_count,
                        reasons=keep_reasons,
                        rejected_candidates=rejected,
                        is_protected=is_prot,
                        protection_tags=group_prot_tags,
                    )
                )

    # Recompute exact cost breakdowns for Conservative (Green+Blue) and Full (Green+Yellow+Blue)
    cons_comps, cons_dnp = _apply_actions_to_components(working, actions, {"green", "blue"}, cat_db)
    cons_e = evaluate_process_and_cost(
        cons_comps,
        qty=qty,
        mode="economic",
        rules=rules,
        dnp_designators=cons_dnp,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    cons_s = evaluate_process_and_cost(
        cons_comps,
        qty=qty,
        mode="standard",
        rules=rules,
        dnp_designators=cons_dnp,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    cons_mode, cons_total = choose_optimal_mode(cons_e, cons_s)

    full_comps, full_dnp = _apply_actions_to_components(working, actions, {"green", "yellow", "blue"}, cat_db)
    full_e = evaluate_process_and_cost(
        full_comps,
        qty=qty,
        mode="economic",
        rules=rules,
        dnp_designators=full_dnp,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    full_s = evaluate_process_and_cost(
        full_comps,
        qty=qty,
        mode="standard",
        rules=rules,
        dnp_designators=full_dnp,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    full_mode, full_total = choose_optimal_mode(full_e, full_s)

    # Evaluate all 3 native JLC assembly-side options (只贴顶层 / 只贴底层 / 顶层+底层全贴) without altering PCB layout
    base_side_m = evaluate_assembly_side_matrix(
        working,
        qty=qty,
        rules=rules,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    cons_side_m = evaluate_assembly_side_matrix(
        cons_comps,
        qty=qty,
        rules=rules,
        dnp_designators=cons_dnp,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    full_side_m = evaluate_assembly_side_matrix(
        full_comps,
        qty=qty,
        rules=rules,
        dnp_designators=full_dnp,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    side_labels = {
        "top_only": "只贴顶层",
        "bottom_only": "只贴底层",
        "both": "顶层,底层全贴",
    }
    mode_labels = {
        "economic": "经济型",
        "standard": "标准型",
    }
    side_comparisons: List[SideComparisonRow] = []
    for sk in ("top_only", "bottom_only", "both"):
        b_cb: CostBreakdown = base_side_m[sk]["best_breakdown"]
        c_cb: CostBreakdown = cons_side_m[sk]["best_breakdown"]
        f_cb: CostBreakdown = full_side_m[sk]["best_breakdown"]
        side_comparisons.append(
            SideComparisonRow(
                assembly_side=sk,
                label=side_labels[sk],
                before_mode=base_side_m[sk]["best_mode"],
                before_processing_fee=b_cb.processing_fee,
                before_component_cost=b_cb.component_cost,
                before_total=b_cb.total_cost,
                after_safe_mode=cons_side_m[sk]["best_mode"],
                after_safe_processing_fee=c_cb.processing_fee,
                after_safe_total=c_cb.total_cost,
                after_safe_saving=round(b_cb.total_cost - c_cb.total_cost, 2),
                after_full_mode=full_side_m[sk]["best_mode"],
                after_full_processing_fee=f_cb.processing_fee,
                after_full_total=f_cb.total_cost,
                after_full_saving=round(b_cb.total_cost - f_cb.total_cost, 2),
                other_side_manual_count=f_cb.other_side_manual_count,
                other_side_manual_designators=list(f_cb.other_side_manual_designators),
                assembled_smd_count=int(full_side_m[sk]["assembled_smd_count"]),
                other_side_unhand_solderable=list(full_side_m[sk]["other_side_unhand_solderable"]),
                practical=bool(full_side_m[sk]["practical"]),
                impractical_reason=str(full_side_m[sk]["impractical_reason"]),
            )
        )

    best_side_entry = choose_best_practical_side(full_side_m)
    best_side_key = str(best_side_entry["assembly_side"])
    best_row = next(sc for sc in side_comparisons if sc.assembly_side == best_side_key)
    saving_vs_as_is = round(base_total - best_row.after_full_total, 2)
    manual_tail = (
        f"；另一面 {best_row.other_side_manual_count} 颗（{', '.join(best_row.other_side_manual_designators[:5])}）可手焊或评估翻面"
        if best_row.other_side_manual_count > 0
        else "；贴片全自动无需背面手焊"
    )
    rec_summary_text = (
        f"推荐「{best_row.label} + {mode_labels.get(best_row.after_full_mode, best_row.after_full_mode)}」："
        f"绿+黄+蓝全量优化后预计 ¥{best_row.after_full_total:.2f}"
        f"（较原双面全贴 ¥{base_total:.2f} 省 ¥{saving_vs_as_is:.2f}{manual_tail}）"
    )
    recommendation = RecommendationSummary(
        assembly_side=best_row.assembly_side,
        assembly_side_label=best_row.label,
        mode=best_row.after_full_mode,
        mode_label=mode_labels.get(best_row.after_full_mode, best_row.after_full_mode),
        before_total_cny=best_row.before_total,
        after_safe_total_cny=best_row.after_safe_total,
        after_full_total_cny=best_row.after_full_total,
        saving_vs_as_is_cny=saving_vs_as_is,
        saving_vs_same_side_cny=best_row.after_full_saving,
        other_side_manual_count=best_row.other_side_manual_count,
        other_side_manual_designators=list(best_row.other_side_manual_designators),
        summary=rec_summary_text,
    )

    return OptimizationPlan(
        qty=qty,
        rule_version=rules.rule_version,
        catalog_updated_at=str(cat_db.metadata.get("updated_at", "unknown")),
        baseline_economic=base_e,
        baseline_standard=base_s,
        baseline_best_mode=base_mode,
        baseline_best_total=base_total,
        conservative_economic=cons_e,
        conservative_standard=cons_s,
        conservative_best_mode=cons_mode,
        conservative_best_total=cons_total,
        conservative_savings=round(base_total - cons_total, 2),
        full_economic=full_e,
        full_standard=full_s,
        full_best_mode=full_mode,
        full_best_total=full_total,
        full_savings=round(base_total - full_total, 2),
        side_comparisons=side_comparisons,
        actions=actions,
        enrichment_notes=enrichment_notes,
        recommendation=recommendation,
    )
