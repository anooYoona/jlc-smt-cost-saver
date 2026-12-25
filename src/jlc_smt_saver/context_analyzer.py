"""Deterministic circuit-context sensitivity extractor and safety redline validator."""

from __future__ import annotations

import re
from typing import Dict, List, Optional

from .models import ComponentRecord, NetSensitivity, ReplacementCandidate, SafetyCheckResult

_DIELECTRIC_RANK = {
    "C0G/NP0": 4,
    "X7R": 3,
    "X7S": 3,
    "X6S": 2,
    "X5R": 2,
    "Y5V": 1,
    "Z5U": 1,
}

_FEEDBACK_NET_RE = re.compile(
    r"(?:^|_)(?:FB|VFB|FEEDBACK|COMP|ADJ|VREF)(?:$|_)", re.IGNORECASE
)
_PROTOCOL_SET_NET_RE = re.compile(
    r"(?:^|_)(?:VSET|ISET|PROG|TP_PROG|ILIM|RSET)(?:$|_)", re.IGNORECASE
)
_CURRENT_SENSE_NET_RE = re.compile(
    r"(?:^|_)(?:ISENSE|CS|SHUNT|SENSE_P|SENSE_N|IN\+|IN-|INA_IN|VSENSE)(?:$|_)",
    re.IGNORECASE,
)
_XTAL_TIMING_NET_RE = re.compile(
    r"(?:^|_)(?:XTAL|OSC|OSC_CAP|HSE|LSE|CLK_IN|XI|XO)(?:$|_)", re.IGNORECASE
)
_ESD_DATA_NET_RE = re.compile(
    r"(?:^|_)(?:USB_DP|USB_DN|USB_D|D\+|D-|CC1|CC2|CANH|CANL|ETH|HDMI)(?:$|_)",
    re.IGNORECASE,
)


def _infer_net_voltage_v(net_name: str, board_has_pd: bool = False) -> Optional[float]:
    n = (net_name or "").upper()
    if not n or n in ("GND", "AGND", "PGND", "DGND"):
        return 0.0

    # Explicit numeric rail patterns like 24V, 20V, 12V, 12V_RAW, 5V_SYS, 3V3, 1V8
    m_v_frac = re.search(r"(?:^|[^A-Z0-9])(\d+)V(\d+)(?:[^0-9]|$)", n)
    if m_v_frac:
        return float(f"{m_v_frac.group(1)}.{m_v_frac.group(2)}")

    m_v_int = re.search(r"(?:^|[^A-Z0-9])(\d+(?:\.\d+)?)V(?:[^A-Z0-9]|_|$)", n)
    if m_v_int:
        return float(m_v_int.group(1))

    if "VBUS" in n or "PD_IN" in n:
        return 20.0 if board_has_pd else 5.0
    if "VBAT" in n or "BATT" in n or "LIPO" in n:
        return 4.2
    if "VIN" in n or "DC_IN" in n:
        return 12.0
    return None


def _designator_prefix(des: str) -> str:
    return "".join(ch for ch in des if ch.isalpha()).upper()


def _is_milliohm_value(val: str) -> bool:
    return bool(re.search(r"\d+(?:\.\d+)?\s*m(?:Ω|ohm|R)\b", val or "", re.IGNORECASE))


def analyze_circuit_context(components: List[ComponentRecord]) -> Dict[str, NetSensitivity]:
    """Extract deterministic electrical sensitivity & redline locks from component nets."""
    all_nets = {net for c in components for net in c.nets}
    all_text = " ".join(f"{c.mpn} {c.comment} {c.description}" for c in components).upper()
    board_has_pd = any("HUSB" in all_text or "PD" in n.upper() for n in all_nets) or (
        "CC1" in all_nets and "CC2" in all_nets and ("VBUS_RAW" in all_nets or "HUSB_VSET" in all_nets)
    )

    sensitivities: Dict[str, NetSensitivity] = {}
    for comp in components:
        prefix = _designator_prefix(comp.designator)
        tags: List[str] = []
        reasons: List[str] = []
        max_rail_v: Optional[float] = None
        min_req_v: Optional[float] = None
        lock_tol = False
        lock_diel = False
        lock_pinout = prefix in {"Q", "U", "D", "LED", "VR", "IC"}

        for net in comp.nets:
            v = _infer_net_voltage_v(net, board_has_pd=board_has_pd)
            if v is not None and (max_rail_v is None or v > max_rail_v):
                max_rail_v = v

            if _FEEDBACK_NET_RE.search(net):
                if "FEEDBACK_DIVIDER" not in tags:
                    tags.append("FEEDBACK_DIVIDER")
                lock_tol = True
                reasons.append(f"Connected to feedback/reference net '{net}' (precision locked)")

            if _PROTOCOL_SET_NET_RE.search(net):
                if "PD_OR_PROTOCOL_SET" not in tags:
                    tags.append("PD_OR_PROTOCOL_SET")
                lock_tol = True
                reasons.append(f"Connected to protocol/current-set net '{net}' (precision locked)")

            if _CURRENT_SENSE_NET_RE.search(net):
                if "CURRENT_SENSE" not in tags:
                    tags.append("CURRENT_SENSE")
                lock_tol = True
                reasons.append(f"Connected to current-sense net '{net}' (precision & power locked)")

            if _XTAL_TIMING_NET_RE.search(net):
                if "TIMING_OR_XTAL" not in tags:
                    tags.append("TIMING_OR_XTAL")
                if prefix == "C":
                    lock_diel = True
                    reasons.append(f"Timing/crystal capacitor on '{net}' (C0G/NP0 dielectric locked)")
                elif prefix == "R":
                    lock_tol = True
                    reasons.append(f"Timing resistor on '{net}' (tolerance locked)")

            if _ESD_DATA_NET_RE.search(net):
                if "ESD_OR_USB_DATA" not in tags:
                    tags.append("ESD_OR_USB_DATA")
                reasons.append(f"Connected to USB/differential/CC net '{net}'")

        if prefix == "R" and _is_milliohm_value(f"{comp.value} {comp.comment} {comp.mpn}"):
            if "CURRENT_SENSE" not in tags:
                tags.append("CURRENT_SENSE")
            lock_tol = True
            reasons.append("Milliohm shunt resistor detected (precision & power rating locked)")

        if max_rail_v is not None and max_rail_v >= 9.0:
            tags.append("HIGH_VOLTAGE_RAIL")
            # Enforce >= 1.5x derating floor AND never below original part rating
            derated_floor = round(max_rail_v * 1.5, 2)
            if comp.voltage_rating_v is not None:
                min_req_v = max(derated_floor, comp.voltage_rating_v)
            else:
                min_req_v = derated_floor
            reasons.append(
                f"High-voltage rail (~{max_rail_v:g}V) requires voltage rating >= {min_req_v:g}V"
            )
        elif comp.voltage_rating_v is not None and prefix == "C":
            min_req_v = comp.voltage_rating_v

        if not comp.lcsc_id:
            tags.append("MISSING_LCSC")
            reasons.append("Missing LCSC part number (manual verification required)")

        if comp.part_class == "unknown":
            tags.append("MISSING_PART_CLASS")
            reasons.append("JLCPCB/JLC Part Class unavailable in local metadata")

        sensitivities[comp.designator] = NetSensitivity(
            designator=comp.designator,
            risk_tags=tags,
            inferred_rail_voltage_v=max_rail_v,
            min_required_voltage_v=min_req_v,
            lock_tolerance=lock_tol,
            lock_dielectric=lock_diel,
            lock_pinout=lock_pinout,
            reasons=reasons,
        )

    return sensitivities


def _canonical_pin_role(pin_name: str) -> str:
    n = (pin_name or "").strip().upper()
    aliases = {
        "GATE": "G",
        "DRAIN": "D",
        "SOURCE": "S",
        "ANODE": "A",
        "CATHODE": "K",
        "CATH": "K",
        "VIN": "IN",
        "VOUT": "OUT",
        "VSS": "GND",
        "BASE": "B",
        "COLLECTOR": "C",
        "EMITTER": "E",
    }
    return aliases.get(n, n)


def validate_replacement_candidate(
    comp: ComponentRecord,
    sensitivity: NetSensitivity,
    candidate: ReplacementCandidate,
) -> SafetyCheckResult:
    """Hard deterministic redline guard validating a proposed replacement part."""
    violations: List[str] = []
    notes: List[str] = []

    # 1. Stock redline
    if candidate.stock_count is not None and candidate.stock_count <= 0:
        violations.append(f"Candidate {candidate.lcsc_id} has zero SMT stock ({candidate.stock_count})")

    # 2. Footprint mismatch check for auto-green replacement
    same_footprint = (
        bool(comp.footprint)
        and bool(candidate.footprint)
        and comp.footprint.strip().upper() == candidate.footprint.strip().upper()
    )
    if not same_footprint and comp.is_passive_smd:
        violations.append(
            f"Footprint mismatch: original '{comp.footprint}' vs candidate '{candidate.footprint}'"
        )

    # 3. Voltage rating redline (never downgrade below original or derated rail floor)
    required_v = sensitivity.min_required_voltage_v
    if required_v is not None:
        if candidate.voltage_rating_v is None:
            violations.append(
                f"Candidate {candidate.lcsc_id} missing voltage rating (required >= {required_v:g}V)"
            )
        elif candidate.voltage_rating_v < required_v:
            violations.append(
                f"Voltage derating violation: candidate {candidate.voltage_rating_v:g}V < required {required_v:g}V"
            )

    # 4. Tolerance redline (never downgrade precision)
    orig_tol = comp.tolerance_pct
    if orig_tol is not None and candidate.tolerance_pct is not None:
        if candidate.tolerance_pct > orig_tol:
            violations.append(
                f"Tolerance downgrade blocked: candidate {candidate.tolerance_pct:g}% worse than original {orig_tol:g}%"
            )
    elif sensitivity.lock_tolerance:
        if candidate.tolerance_pct is None or candidate.tolerance_pct > 1.0:
            violations.append(
                f"Precision-locked net requires <= 1% tolerance (candidate: {candidate.tolerance_pct})"
            )

    # 5. Dielectric stability redline (C0G/NP0 cannot downgrade to X7R/Y5V, etc.)
    orig_diel = comp.dielectric
    cand_diel = candidate.dielectric
    if orig_diel and cand_diel:
        if _DIELECTRIC_RANK.get(cand_diel, 0) < _DIELECTRIC_RANK.get(orig_diel, 0):
            violations.append(
                f"Dielectric downgrade blocked: {orig_diel} -> {cand_diel}"
            )
    elif sensitivity.lock_dielectric and cand_diel != "C0G/NP0":
        violations.append(
            f"Timing/crystal dielectric lock requires C0G/NP0 (candidate: '{cand_diel or 'unknown'}')"
        )

    # 6. Pinout mapping redline for active/polarized components
    if sensitivity.lock_pinout:
        if not comp.pin_names or not candidate.pin_names:
            violations.append(
                "Active/polarized component requires explicit pin-to-function verification before replacement"
            )
        else:
            mismatches = []
            for p_num, orig_name in comp.pin_names.items():
                cand_name = candidate.pin_names.get(p_num)
                if cand_name is None:
                    mismatches.append(f"pin {p_num} missing in candidate")
                elif _canonical_pin_role(orig_name) != _canonical_pin_role(cand_name):
                    mismatches.append(
                        f"pin {p_num}: {orig_name} != {cand_name}"
                    )
            if mismatches:
                violations.append("Pinout mismatch blocked: " + "; ".join(mismatches))
            else:
                notes.append("Pinout mapping 100% verified")

    if violations:
        return SafetyCheckResult(allowed=False, tier="red", violations=violations, notes=notes)

    # Green for verified same-footprint passive Basic Parts; Yellow for active/protected parts
    if comp.is_passive_smd and same_footprint and not sensitivity.lock_pinout and candidate.part_class in ("basic", "preferred"):
        notes.append("Safe same-footprint passive basic-library replacement")
        return SafetyCheckResult(allowed=True, tier="green", violations=[], notes=notes)

    notes.append("Context-verified candidate (requires user confirmation before writeback)")
    return SafetyCheckResult(allowed=True, tier="yellow", violations=[], notes=notes)
