"""4-Tier SMT replacement & hand-solder optimization engine (Green / Yellow / Blue / Red)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .catalog import CatalogEntry, JlcpcbSmtClient, PartCatalog
from .context_analyzer import analyze_circuit_context, validate_replacement_candidate
from .cost_engine import (
    choose_optimal_mode,
    evaluate_assembly_side_matrix,
    evaluate_process_and_cost,
)
from .models import ComponentRecord, CostBreakdown, NetSensitivity
from .rules import DEFAULT_RULES, SmtRuleConfig
from .specs import infer_category, normalize_package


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

    def actions_by_tier(self, tier: str) -> List[OptimizationAction]:
        return [a for a in self.actions if a.tier == tier]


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
        elif act.action_type == "replace_basic" and act.target_lcsc:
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
) -> OptimizationPlan:
    """Run enrichment, circuit redline extraction, 4-tier BOM-group matching, and cost closure."""
    cat_db = catalog or PartCatalog.load_default()
    # Work on clean copies so caller objects are never mutated unexpectedly
    working = [ComponentRecord(**c.__dict__) for c in components]
    enrichment_notes = cat_db.enrich_components(working, live_client=live_client)

    sensitivities: Dict[str, NetSensitivity] = analyze_circuit_context(working)

    # Baseline cost
    base_e = evaluate_process_and_cost(working, qty=qty, mode="economic", rules=rules)
    base_s = evaluate_process_and_cost(working, qty=qty, mode="standard", rules=rules)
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
                    "Through-hole/plugin component suitable for manual soldering (DNP from SMT BOM)",
                ]
                if is_zero_stock:
                    reasons.append("Also resolves 0 SMT stock blocker without changing PCB")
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
                        reasons=["Plugin DNP disabled by user constraint"],
                    )
                )
            continue

        # Case B: Missing or community pseudo-LCSC ID (C99...) -> Red alert (never silently ignore)
        if not rep.lcsc_id or _is_pseudo_lcsc_id(rep.lcsc_id):
            reason = (
                f"Community pseudo-LCSC ID '{rep.lcsc_id}' is not in JLC SMT catalog; replace with verified LCSC part or hand-solder"
                if rep.lcsc_id
                else "Missing LCSC part number; bind verified part or mark DNP"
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
                    reasons=[reason],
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
                    reasons=["Already in-stock Basic/Preferred library part (¥0 feeder fee in Economic SMT)"],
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
                            f"Not cost-effective at qty={qty}: price delta +¥{price_delta:.2f} exceeds feeder saving ¥{feeder_save:.2f}"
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
                reasons.insert(0, f"Resolves 0 SMT stock on {rep.lcsc_id} with in-stock Basic Part ({entry.stock_count})")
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
            # No safe & economical replacement found
            safety_rejections = [
                r
                for r in rejected
                if any("Not cost-effective" not in v for v in r.violations)
            ]
            if is_zero_stock or safety_rejections:
                reasons = []
                if is_zero_stock:
                    reasons.append(f"SMT stock is 0 for {rep.lcsc_id}; manual alternate selection required")
                if safety_rejections:
                    reasons.append(
                        f"Blocked {len(safety_rejections)} unsafe Basic candidate(s) by electrical/pinout redlines"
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
                    )
                )
            else:
                keep_reasons = (
                    [
                        f"Kept Extended at qty={qty}: Basic candidate price premium exceeds feeder fee saving (consider Private Library ¥5/type)"
                    ]
                    if rejected
                    else [
                        "Specialized extended component with no drop-in Basic equivalent (consider Private Library ¥5/type for repeat builds)"
                    ]
                )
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
                    )
                )

    # Recompute exact cost breakdowns for Conservative (Green+Blue) and Full (Green+Yellow+Blue)
    cons_comps, cons_dnp = _apply_actions_to_components(working, actions, {"green", "blue"}, cat_db)
    cons_e = evaluate_process_and_cost(cons_comps, qty=qty, mode="economic", rules=rules, dnp_designators=cons_dnp)
    cons_s = evaluate_process_and_cost(cons_comps, qty=qty, mode="standard", rules=rules, dnp_designators=cons_dnp)
    cons_mode, cons_total = choose_optimal_mode(cons_e, cons_s)

    full_comps, full_dnp = _apply_actions_to_components(working, actions, {"green", "yellow", "blue"}, cat_db)
    full_e = evaluate_process_and_cost(full_comps, qty=qty, mode="economic", rules=rules, dnp_designators=full_dnp)
    full_s = evaluate_process_and_cost(full_comps, qty=qty, mode="standard", rules=rules, dnp_designators=full_dnp)
    full_mode, full_total = choose_optimal_mode(full_e, full_s)

    # Evaluate all 3 native JLC assembly-side options (只贴顶层 / 只贴底层 / 顶层+底层全贴) without altering PCB layout
    base_side_m = evaluate_assembly_side_matrix(working, qty=qty, rules=rules)
    cons_side_m = evaluate_assembly_side_matrix(cons_comps, qty=qty, rules=rules, dnp_designators=cons_dnp)
    full_side_m = evaluate_assembly_side_matrix(full_comps, qty=qty, rules=rules, dnp_designators=full_dnp)
    side_labels = {
        "top_only": "只贴顶层",
        "bottom_only": "只贴底层",
        "both": "顶层,底层全贴",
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
            )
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
    )
