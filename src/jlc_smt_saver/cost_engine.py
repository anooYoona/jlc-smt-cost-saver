"""Deterministic JLC SMT process eligibility and cost optimization engine."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .models import ComponentRecord, CostBreakdown, OptimizationScenario, ProcessIssue
from .rules import DEFAULT_RULES, SmtRuleConfig

_FINE_PKG_RE = re.compile(r"(?:^|[^0-9])(01005|0201)(?:[^0-9]|$)", re.IGNORECASE)
_PITCH_RE = re.compile(r"(?:^|[-_])P(\d+(?:\.\d+)?)(?:$|[-_])", re.IGNORECASE)
_BGA_RE = re.compile(r"\b(?:BGA|WLCSP|LGA|CSP)\b", re.IGNORECASE)
_THERMAL_TAB_3PIN_RE = re.compile(r"(?:SOT-?89(?:-3)?|SOT-?223|TO-?252|DPAK)", re.IGNORECASE)
_EXPOSED_PAD_IC_RE = re.compile(r"(?:ESOP|HSOP|HTSSOP|QFN|DFN)[-_]?(\d+)(?:$|[^0-9])", re.IGNORECASE)


def _physical_smd_pad_count(comp: ComponentRecord) -> int:
    """Return physical PCB solder pad count for JLC SMT pad-fee billing.

    Schematic netlists count logical electrical pins (e.g., 3 pins for SOT-89-3),
    whereas JLC charges SMT pad fees by physical solder pads (e.g., 3 leads + 1 thermal tab = 4 pads).
    """
    pins = max(1, int(comp.pin_count))
    fp = comp.footprint or ""
    if pins == 3 and _THERMAL_TAB_3PIN_RE.search(fp):
        return 4
    m_ep = _EXPOSED_PAD_IC_RE.search(fp)
    if m_ep and ("EP" in fp.upper() or fp.upper().startswith(("ESOP", "HSOP", "HTSSOP"))):
        perimeter = int(m_ep.group(1))
        if pins == perimeter:
            return perimeter + 1
    return pins


def _extract_pitch_mm(footprint: str) -> Optional[float]:
    m = _PITCH_RE.search(footprint or "")
    if not m:
        return None
    val = float(m.group(1))
    # Guard against non-pitch numbers like P100
    return val if 0.15 <= val <= 10.0 else None


def evaluate_process_and_cost(
    components: List[ComponentRecord],
    qty: int = 5,
    mode: str = "economic",
    rules: SmtRuleConfig = DEFAULT_RULES,
    dnp_designators: Optional[Set[str]] = None,
    exclude_plugins: bool = False,
    private_lib_keys: Optional[Set[str]] = None,
    assembly_side: str = "both",  # "top_only" | "bottom_only" | "both"
    board_area_cm2: Optional[float] = None,
    is_jlceda_design: bool = True,
) -> CostBreakdown:
    """Compute exact process blockers and itemized CNY cost breakdown for one mode and side selection."""
    if assembly_side not in ("top_only", "bottom_only", "both"):
        raise ValueError(f"Unsupported assembly_side: {assembly_side}")

    dnp = set(dnp_designators or set())
    priv = {k.upper() for k in (private_lib_keys or set())}

    active_comps = []
    other_side_manual: List[ComponentRecord] = []
    for c in components:
        if not c.add_into_bom:
            continue
        if c.designator in dnp:
            continue
        if exclude_plugins and c.mount_type == "plugin":
            continue
        if c.mount_type != "plugin":
            if assembly_side == "top_only" and c.side == "bottom":
                other_side_manual.append(c)
                continue
            if assembly_side == "bottom_only" and c.side != "bottom":
                other_side_manual.append(c)
                continue
        active_comps.append(c)

    blockers: List[ProcessIssue] = []
    warnings: List[ProcessIssue] = []

    smd_top = [c for c in active_comps if c.mount_type != "plugin" and c.side == "top"]
    smd_bot = [c for c in active_comps if c.mount_type != "plugin" and c.side == "bottom"]
    plugins = [c for c in active_comps if c.mount_type == "plugin"]

    # 1. Double-sided SMD check
    is_double_sided = bool(smd_top and smd_bot)
    if is_double_sided and mode == "economic" and not rules.economic_allow_double_side:
        minority = smd_bot if len(smd_bot) <= len(smd_top) else smd_top
        rec = (
            f"Only {len(minority)} SMD part(s) on minority side ({', '.join(c.designator for c in minority)}): "
            "check top-side courtyard space to flip them and regain Economic SMT."
            if len(minority) <= rules.max_flippable_bottom_parts
            else "Double-sided SMD requires Standard SMT unless minority side is consolidated."
        )
        blockers.append(
            ProcessIssue(
                code="DOUBLE_SIDE_SMD",
                severity="blocker",
                designators=[c.designator for c in minority],
                message=f"Double-sided SMD detected (Top: {len(smd_top)}, Bottom: {len(smd_bot)}); Economic SMT supports single-side only.",
                recommendation=rec,
            )
        )

    # 2. Fine package (0201/01005), fine pitch, BGA checks
    fine_pkgs = [c.designator for c in active_comps if _FINE_PKG_RE.search(c.footprint)]
    if fine_pkgs and mode == "economic":
        blockers.append(
            ProcessIssue(
                code="FINE_PACKAGE_0201",
                severity="blocker",
                designators=fine_pkgs,
                message="0201/01005 fine passive footprint detected; Economic SMT requires >= 0402.",
                recommendation="Upgrade passive package to 0402/0603 or switch to Standard SMT.",
            )
        )

    min_pitch = rules.economic_min_pitch_mm if mode == "economic" else rules.standard_min_pitch_mm
    fine_pitch_des = []
    for c in active_comps:
        p = _extract_pitch_mm(c.footprint)
        if p is not None and p <= min_pitch:
            fine_pitch_des.append(c.designator)
    if fine_pitch_des:
        sev = "blocker" if mode == "economic" else "warning"
        issue = ProcessIssue(
            code="FINE_PITCH",
            severity=sev,
            designators=fine_pitch_des,
            message=f"Fine-pitch footprint (<= {min_pitch:g}mm) detected on {', '.join(fine_pitch_des)}.",
            recommendation="Verify pitch compatibility with JLC SMT line or switch to Standard SMT.",
        )
        (blockers if sev == "blocker" else warnings).append(issue)

    bga_des = [c.designator for c in active_comps if _BGA_RE.search(c.footprint)]
    if bga_des:
        warnings.append(
            ProcessIssue(
                code="BGA_DETECTED",
                severity="warning",
                designators=bga_des,
                message=f"BGA/WLCSP/LGA package detected ({', '.join(bga_des)}); confirm ball pitch & X-Ray inspection requirement.",
                recommendation="Standard SMT with SPI/AOI/X-Ray is recommended for BGA assembly.",
            )
        )

    # 3. Missing LCSC & zero-stock checks
    missing_lcsc = [c.designator for c in active_comps if not c.lcsc_id]
    if missing_lcsc:
        warnings.append(
            ProcessIssue(
                code="MISSING_LCSC",
                severity="warning",
                designators=missing_lcsc,
                message=f"{len(missing_lcsc)} component(s) lack LCSC ID ({', '.join(missing_lcsc)}).",
                recommendation="Bind verified LCSC IDs or mark as hand-solder DNP.",
            )
        )

    zero_stock = [
        c.designator for c in active_comps if c.stock_count is not None and c.stock_count <= 0
    ]
    if zero_stock:
        # Out-of-stock is a supply/procurement alert across BOTH Economic and Standard lines;
        # it should NOT disqualify Economic process eligibility relative to Standard.
        warnings.append(
            ProcessIssue(
                code="OUT_OF_STOCK",
                severity="warning",
                designators=zero_stock,
                message=f"{len(zero_stock)} component(s) have 0 SMT stock ({', '.join(zero_stock)}).",
                recommendation="Replace with in-stock Basic/Extended alternatives or mark DNP.",
            )
        )

    if plugins:
        warnings.append(
            ProcessIssue(
                code="PLUGIN_PRESENT",
                severity="warning",
                designators=[c.designator for c in plugins],
                message=f"{len(plugins)} through-hole/plugin component(s) included in assembly BOM.",
                recommendation="Mark bulky through-hole connectors/headers as Blue-tier hand-solder (DNP) to cut feeder & manual soldering fees.",
            )
        )

    # 4. Group unique BOM keys for feeder slot fees
    bom_groups: Dict[str, List[ComponentRecord]] = {}
    for c in active_comps:
        bom_groups.setdefault(c.bom_key, []).append(c)

    basic_types = 0
    extended_types = 0
    unknown_types = 0
    plugin_types = 0
    basic_feeder_fee = 0.0
    extended_feeder_fee = 0.0
    component_cost = 0.0

    for key, group in bom_groups.items():
        rep = group[0]
        is_plugin = rep.mount_type == "plugin"
        if is_plugin:
            plugin_types += 1

        if key.upper() in priv:
            extended_types += 1
            extended_feeder_fee += (
                rules.private_lib_feeder_fee
                if mode == "economic"
                else min(rules.private_lib_feeder_fee, rules.standard_extended_feeder_fee)
            )
        elif rep.part_class == "basic":
            basic_types += 1
            basic_feeder_fee += (
                rules.economic_basic_feeder_fee
                if mode == "economic"
                else rules.standard_basic_feeder_fee
            )
        elif rep.part_class == "preferred":
            basic_types += 1
            basic_feeder_fee += (
                rules.economic_preferred_feeder_fee
                if mode == "economic"
                else rules.standard_preferred_feeder_fee
            )
        elif rep.part_class == "extended":
            extended_types += 1
            extended_feeder_fee += (
                rules.economic_extended_feeder_fee
                if mode == "economic"
                else rules.standard_extended_feeder_fee
            )
        else:
            # Conservative estimate: unknown class treated as extended feeder risk
            unknown_types += 1
            extended_feeder_fee += (
                rules.economic_extended_feeder_fee
                if mode == "economic"
                else rules.standard_extended_feeder_fee
            )

        if rep.unit_price_cny is not None:
            component_cost += rep.unit_price_cny * len(group) * qty

    total_smd_joints = sum(
        _physical_smd_pad_count(c) for c in active_comps if c.mount_type != "plugin"
    )
    total_plugin_joints = sum(c.pin_count for c in plugins)

    # Official domestic JLC SMT large-area JLCEDA discount:
    # Requires BOTH JLCEDA design AND total PCB order area > 1.0 m^2 -> 0.005 CNY / SMD pad
    total_area_m2 = ((board_area_cm2 or 0.0) * qty) / 10000.0 if board_area_cm2 else 0.0
    large_area_discount = bool(
        is_jlceda_design and total_area_m2 > rules.jlceda_large_area_threshold_m2
    )

    if mode == "economic":
        setup_fee = rules.economic_setup_fee
        stencil_fee = rules.economic_stencil_fee
        packaging_fee = rules.economic_packaging_fee
        smd_unit_fee = (
            rules.jlceda_large_area_smd_joint_fee
            if large_area_discount
            else rules.economic_smd_joint_fee
        )
        joint_cost = total_smd_joints * qty * smd_unit_fee
        plugin_cost = total_plugin_joints * qty * rules.economic_plugin_joint_fee
    else:
        sides = 2 if is_double_sided else 1
        setup_fee = (
            rules.standard_setup_fee_double if sides == 2 else rules.standard_setup_fee_single
        )
        stencil_fee = rules.standard_stencil_fee_per_side * sides
        packaging_fee = rules.standard_packaging_fee
        smd_unit_fee = (
            rules.jlceda_large_area_smd_joint_fee
            if large_area_discount
            else rules.standard_smd_joint_fee
        )
        joint_cost = total_smd_joints * qty * smd_unit_fee
        plugin_cost = total_plugin_joints * qty * rules.standard_plugin_joint_fee

    total_cost = round(
        setup_fee
        + stencil_fee
        + basic_feeder_fee
        + extended_feeder_fee
        + component_cost
        + joint_cost
        + plugin_cost
        + packaging_fee,
        2,
    )

    return CostBreakdown(
        mode=mode,
        eligible=len(blockers) == 0,
        qty=qty,
        setup_fee=round(setup_fee, 2),
        stencil_fee=round(stencil_fee, 2),
        basic_feeder_fee=round(basic_feeder_fee, 2),
        extended_feeder_fee=round(extended_feeder_fee, 2),
        component_cost=round(component_cost, 2),
        joint_cost=round(joint_cost, 2),
        plugin_cost=round(plugin_cost, 2),
        total_cost=total_cost,
        basic_types=basic_types,
        extended_types=extended_types,
        unknown_types=unknown_types,
        plugin_types=plugin_types,
        smd_top_count=len(smd_top),
        smd_bottom_count=len(smd_bot),
        total_smd_joints=total_smd_joints,
        total_plugin_joints=total_plugin_joints,
        packaging_fee=round(packaging_fee, 2),
        smd_joint_unit_fee=smd_unit_fee,
        large_area_joint_discount_applied=large_area_discount,
        assembly_side=assembly_side,
        other_side_manual_count=len(other_side_manual),
        other_side_manual_designators=[c.designator for c in other_side_manual],
        blockers=blockers,
        warnings=warnings,
    )


def evaluate_assembly_side_matrix(
    components: List[ComponentRecord],
    qty: int = 5,
    rules: SmtRuleConfig = DEFAULT_RULES,
    dnp_designators: Optional[Set[str]] = None,
    exclude_plugins: bool = False,
    board_area_cm2: Optional[float] = None,
    is_jlceda_design: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """Evaluate JLC's 3 native assembly-side choices without altering the author's PCB layout:
    - top_only    (只贴顶层)
    - bottom_only (只贴底层)
    - both        (顶层,底层全贴)
    """
    matrix: Dict[str, Dict[str, Any]] = {}
    for side in ("top_only", "bottom_only", "both"):
        econ = evaluate_process_and_cost(
            components,
            qty=qty,
            mode="economic",
            rules=rules,
            dnp_designators=dnp_designators,
            exclude_plugins=exclude_plugins,
            assembly_side=side,
            board_area_cm2=board_area_cm2,
            is_jlceda_design=is_jlceda_design,
        )
        std = evaluate_process_and_cost(
            components,
            qty=qty,
            mode="standard",
            rules=rules,
            dnp_designators=dnp_designators,
            exclude_plugins=exclude_plugins,
            assembly_side=side,
            board_area_cm2=board_area_cm2,
            is_jlceda_design=is_jlceda_design,
        )
        best_mode, best_total = choose_optimal_mode(econ, std)
        best_cb = econ if best_mode == "economic" else std
        matrix[side] = {
            "assembly_side": side,
            "best_mode": best_mode,
            "best_total": best_total,
            "best_breakdown": best_cb,
            "economic": econ,
            "standard": std,
        }
    return matrix


def choose_optimal_mode(econ: CostBreakdown, std: CostBreakdown) -> Tuple[str, float]:
    """Select cheapest eligible SMT process mode."""
    if econ.eligible and std.eligible:
        return ("economic", econ.total_cost) if econ.total_cost <= std.total_cost else ("standard", std.total_cost)
    if econ.eligible:
        return ("economic", econ.total_cost)
    return ("standard", std.total_cost)


def build_what_if_scenarios(
    components: List[ComponentRecord],
    qty: int = 5,
    rules: SmtRuleConfig = DEFAULT_RULES,
    board_area_cm2: Optional[float] = None,
    is_jlceda_design: bool = True,
) -> List[OptimizationScenario]:
    """Compare baseline, Blue-tier plugin DNP trim, and Green-tier passive basic-lib potential."""
    # Scenario 1: As-is baseline
    base_e = evaluate_process_and_cost(
        components, qty=qty, mode="economic", rules=rules,
        board_area_cm2=board_area_cm2, is_jlceda_design=is_jlceda_design,
    )
    base_s = evaluate_process_and_cost(
        components, qty=qty, mode="standard", rules=rules,
        board_area_cm2=board_area_cm2, is_jlceda_design=is_jlceda_design,
    )
    base_mode, base_total = choose_optimal_mode(base_e, base_s)

    scenarios = [
        OptimizationScenario(
            name="baseline",
            description="As-is BOM (all BOM parts assembled)",
            economic=base_e,
            standard=base_s,
            recommended_mode=base_mode,
            recommended_total=base_total,
            savings_vs_baseline=0.0,
        )
    ]

    # Scenario 2: Blue-tier plugin hand-solder trim (DNP all through-hole parts)
    dnp_e = evaluate_process_and_cost(
        components, qty=qty, mode="economic", rules=rules, exclude_plugins=True,
        board_area_cm2=board_area_cm2, is_jlceda_design=is_jlceda_design,
    )
    dnp_s = evaluate_process_and_cost(
        components, qty=qty, mode="standard", rules=rules, exclude_plugins=True,
        board_area_cm2=board_area_cm2, is_jlceda_design=is_jlceda_design,
    )
    dnp_mode, dnp_total = choose_optimal_mode(dnp_e, dnp_s)
    scenarios.append(
        OptimizationScenario(
            name="plugin_dnp",
            description="Blue-tier trim: move through-hole/plugin parts to hand-solder (DNP)",
            economic=dnp_e,
            standard=dnp_s,
            recommended_mode=dnp_mode,
            recommended_total=dnp_total,
            savings_vs_baseline=round(base_total - dnp_total, 2),
        )
    )

    # Scenario 3: Upper-bound estimate if all non-basic SMD passives convert to Basic + plugins DNP
    simulated_green: List[ComponentRecord] = []
    for c in components:
        if c.is_passive_smd and c.part_class != "basic":
            clone = ComponentRecord(**{**c.__dict__, "part_class": "basic"})
            simulated_green.append(clone)
        else:
            simulated_green.append(c)
    opt_e = evaluate_process_and_cost(
        simulated_green, qty=qty, mode="economic", rules=rules, exclude_plugins=True,
        board_area_cm2=board_area_cm2, is_jlceda_design=is_jlceda_design,
    )
    opt_s = evaluate_process_and_cost(
        simulated_green, qty=qty, mode="standard", rules=rules, exclude_plugins=True,
        board_area_cm2=board_area_cm2, is_jlceda_design=is_jlceda_design,
    )
    opt_mode, opt_total = choose_optimal_mode(opt_e, opt_s)
    scenarios.append(
        OptimizationScenario(
            name="plugin_dnp_plus_passive_basic",
            description="Blue-tier plugin DNP + Green-tier SMD passive conversion to Basic Parts (upper bound before safety lock filtering)",
            economic=opt_e,
            standard=opt_s,
            recommended_mode=opt_mode,
            recommended_total=opt_total,
            savings_vs_baseline=round(base_total - opt_total, 2),
        )
    )

    return scenarios


def simulate_quantities(
    components: List[ComponentRecord],
    qtys: Iterable[int],
    rules: SmtRuleConfig = DEFAULT_RULES,
    exclude_plugins: bool = False,
    board_area_cm2: Optional[float] = None,
    is_jlceda_design: bool = True,
) -> List[Dict[str, object]]:
    """Simulate Economic vs Standard crossover across multiple board quantities."""
    rows: List[Dict[str, object]] = []
    for q in qtys:
        econ = evaluate_process_and_cost(
            components,
            qty=q,
            mode="economic",
            rules=rules,
            exclude_plugins=exclude_plugins,
            board_area_cm2=board_area_cm2,
            is_jlceda_design=is_jlceda_design,
        )
        std = evaluate_process_and_cost(
            components,
            qty=q,
            mode="standard",
            rules=rules,
            exclude_plugins=exclude_plugins,
            board_area_cm2=board_area_cm2,
            is_jlceda_design=is_jlceda_design,
        )
        rec_mode, rec_total = choose_optimal_mode(econ, std)
        rows.append(
            {
                "qty": q,
                "economic_eligible": econ.eligible,
                "economic_total_cny": econ.total_cost,
                "standard_total_cny": std.total_cost,
                "recommended_mode": rec_mode,
                "recommended_total_cny": rec_total,
                "smd_joint_unit_fee_cny": econ.smd_joint_unit_fee,
                "large_area_joint_discount": econ.large_area_joint_discount_applied,
                "extended_types": econ.extended_types + econ.unknown_types,
                "basic_types": econ.basic_types,
            }
        )
    return rows
