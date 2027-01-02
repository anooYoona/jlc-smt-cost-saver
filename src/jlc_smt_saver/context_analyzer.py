"""Deterministic circuit-context sensitivity extractor and safety redline validator."""

from __future__ import annotations

import re
from typing import Dict, List, Optional

from .models import ComponentRecord, NetSensitivity, ReplacementCandidate, SafetyCheckResult
from .specs import parse_capacitance_farads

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
_THERMISTOR_NET_RE = re.compile(r"(?:^|_)(?:NTC\d*|PTC\d*|THERM\d*)(?:$|_)", re.IGNORECASE)
_UNKNOWN_POWER_NET_RE = re.compile(r"(?:^|_)(?:VIN\d*|DC_IN\d*|PVIN\d*|HV_?IN|AC_?[LN])(?:$|_)", re.IGNORECASE)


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
    # Never guess numeric voltage for generic VIN / DC_IN nets (could be 12V, 24V, 28V, or 48V!)
    if _UNKNOWN_POWER_NET_RE.search(n):
        return None
    if n in ("VOUT", "VOUT_RAW") and board_has_pd:
        return 20.0
    if any(k in n for k in ("ESP_", "MCU_", "ADC", "I2C", "SDA", "SCL", "TXD", "RXD", "PWM", "SW_")):
        return 3.3
    return None


def _designator_prefix(des: str) -> str:
    return "".join(ch for ch in des if ch.isalpha()).upper()


def _is_milliohm_value(val: str) -> bool:
    return bool(re.search(r"\d+(?:\.\d+)?\s*m(?:Ω|ohm|R)\b", val or "", re.IGNORECASE))


def analyze_circuit_context(components: List[ComponentRecord]) -> Dict[str, NetSensitivity]:
    """Extract deterministic electrical sensitivity & redline locks from component nets."""
    all_nets = {net for c in components for net in c.nets}
    all_text = " ".join(f"{c.mpn} {c.comment} {c.description}" for c in components).upper()
    board_has_pd = (
        any(tok in all_text for tok in ("HUSB", "SW3538", "SW3526", "SW3518", "IP6538", "IP2721", "CH224"))
        or any("PD" in n.upper() for n in all_nets)
        or (
            any(n.upper().startswith("CC1") for n in all_nets)
            and any(n.upper().startswith("CC2") for n in all_nets)
            and any("VBUS" in n.upper() or "VSET" in n.upper() for n in all_nets)
        )
    )

    # Estimate the board's highest power rail so unnamed switching/bootstrap nets can
    # still evaluate whether a 50V/100V basic capacitor maintains >= 2x board-max margin.
    # If the board contains unknown high-power rails (VIN / AC_IN / 220V), do NOT invent a low bound.
    board_rail_voltages = [
        v for n in all_nets if (v := _infer_net_voltage_v(n, board_has_pd=board_has_pd)) is not None
    ]
    board_max_rail_v = max(board_rail_voltages) if board_rail_voltages else None
    board_has_unknown_hv = any(
        _UNKNOWN_POWER_NET_RE.search(n)
        or re.search(r"(?:^|_)(?:HV|HIGH_V|BOOST_OUT|FLYBACK|AC_IN|220V)(?:$|_)", n, re.IGNORECASE)
        for n in all_nets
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

        has_unknown_non_gnd = False
        for net in comp.nets:
            if net.upper() in ("GND", "AGND", "PGND", "DGND"):
                continue
            v = _infer_net_voltage_v(net, board_has_pd=board_has_pd)
            if v is None:
                has_unknown_non_gnd = True
            elif max_rail_v is None or v > max_rail_v:
                max_rail_v = v

            if _FEEDBACK_NET_RE.search(net):
                if "FEEDBACK_DIVIDER" not in tags:
                    tags.append("FEEDBACK_DIVIDER")
                if prefix == "R":
                    lock_tol = True
                    reasons.append(f"连接反馈/基准网络 '{net}'（锁定 ±1% 精度）")
                else:
                    reasons.append(f"连接反馈/控制网络 '{net}'（电源控制/参考回路）")

            if _PROTOCOL_SET_NET_RE.search(net):
                if "PD_OR_PROTOCOL_SET" not in tags:
                    tags.append("PD_OR_PROTOCOL_SET")
                if prefix == "R":
                    lock_tol = True
                    reasons.append(f"连接协议/电流设定网络 '{net}'（锁定精密阻值）")
                else:
                    reasons.append(f"连接协议/设定网络 '{net}'")

            if _CURRENT_SENSE_NET_RE.search(net):
                if "CURRENT_SENSE" not in tags:
                    tags.append("CURRENT_SENSE")
                if prefix == "R":
                    lock_tol = True
                    reasons.append(f"连接电流采样网络 '{net}'（锁定精度与功率）")
                else:
                    reasons.append(f"连接电流采样网络 '{net}'")

            if _XTAL_TIMING_NET_RE.search(net):
                if "TIMING_OR_XTAL" not in tags:
                    tags.append("TIMING_OR_XTAL")
                if prefix == "C":
                    cap_f = parse_capacitance_farads(f"{comp.value} {comp.comment} {comp.description}")
                    # C0G/NP0 lock applies to small crystal/HF caps (<= 100nF) or caps already using C0G/NP0;
                    # bulk RC timing caps (e.g. 22uF on a 555 timer) are physically X5R/X7R.
                    if comp.dielectric == "C0G/NP0" or cap_f is None or cap_f <= 100e-9:
                        lock_diel = True
                        reasons.append(f"晶振/定时电容连接 '{net}'（锁定 C0G/NP0 介质）")
                    else:
                        reasons.append(f"大容量 RC 定时电容连接 '{net}'（请核对直流偏压与耐压）")
                elif prefix == "R":
                    lock_tol = True
                    reasons.append(f"定时电阻连接 '{net}'（锁定阻值精度）")

            if _ESD_DATA_NET_RE.search(net):
                if "ESD_OR_USB_DATA" not in tags:
                    tags.append("ESD_OR_USB_DATA")
                reasons.append(f"连接 USB/差分/CC 协议网络 '{net}'")

            if _THERMISTOR_NET_RE.search(net):
                if "THERMISTOR_SENSOR" not in tags:
                    tags.append("THERMISTOR_SENSOR")
                reasons.append(f"连接测温网络 '{net}'（热敏电阻严禁替换为普通固定电阻）")

        # If a component touches an unknown power rail (e.g. VIN / VIN2), NEVER invent a low voltage bound!
        # Only fall back to board_max_rail_v for CAPACITORS on unnamed switching/power nets (never resistors/ICs or low-voltage FB/XTAL/NTC/USB nets!)
        touches_unknown_power = any(_UNKNOWN_POWER_NET_RE.search(n) for n in comp.nets)
        is_low_voltage_signal_role = any(
            t in tags
            for t in (
                "FEEDBACK_DIVIDER",
                "TIMING_OR_XTAL",
                "THERMISTOR_SENSOR",
                "ESD_OR_USB_DATA",
                "PD_OR_PROTOCOL_SET",
                "CURRENT_SENSE",
            )
        )
        if touches_unknown_power:
            max_rail_v = None
        elif (
            prefix == "C"
            and not is_low_voltage_signal_role
            and (max_rail_v is None or max_rail_v == 0.0)
            and has_unknown_non_gnd
            and comp.nets
            and board_max_rail_v
            and not board_has_unknown_hv
        ):
            max_rail_v = board_max_rail_v

        if prefix == "R" and _is_milliohm_value(f"{comp.value} {comp.comment} {comp.mpn}"):
            if "CURRENT_SENSE" not in tags:
                tags.append("CURRENT_SENSE")
            lock_tol = True
            reasons.append("检测到毫欧级电流采样电阻（锁定精度与功率）")

        if max_rail_v is not None and max_rail_v >= 9.0:
            tags.append("HIGH_VOLTAGE_RAIL")
            if prefix == "C":
                # Enforce >= 1.5x derating floor AND never below original part rating for capacitors
                derated_floor = round(max_rail_v * 1.5, 2)
                if comp.voltage_rating_v is not None and comp.voltage_rating_v > derated_floor:
                    min_req_v = comp.voltage_rating_v
                    reasons.append(
                        f"高压电源轨（~{max_rail_v:g}V）电容安全底线 >= {derated_floor:g}V（1.5×轨压），且默认不低于原件 {comp.voltage_rating_v:g}V"
                    )
                else:
                    min_req_v = derated_floor
                    reasons.append(
                        f"高压电源轨（~{max_rail_v:g}V）电容安全底线 >= {min_req_v:g}V（1.5×轨压）"
                    )
            else:
                reasons.append(
                    f"连接高压电源轨（~{max_rail_v:g}V），涉及耐压与功率路径，禁止未经核验替换"
                )
        elif comp.voltage_rating_v is not None and prefix == "C":
            min_req_v = comp.voltage_rating_v

        if not comp.lcsc_id:
            tags.append("MISSING_LCSC")
            reasons.append("缺失立创 C 编号（需人工确认或网表核验绑定）")

        if comp.part_class == "unknown":
            tags.append("MISSING_PART_CLASS")
            reasons.append("本地元数据缺失基础库/扩展库分类信息")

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


def _canonical_pin_role(pin_name: str, is_diode_or_led: bool = False) -> str:
    n = (pin_name or "").strip().upper()
    if is_diode_or_led:
        diode_aliases = {
            "ANODE": "A",
            "A": "A",
            "+": "A",
            "CATHODE": "K",
            "CATH": "K",
            "K": "K",
            "C": "K",
            "-": "K",
        }
        return diode_aliases.get(n, n)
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

    # 0. Thermal sensor / special component redline
    if "THERMISTOR_SENSOR" in sensitivity.risk_tags:
        violations.append(
            "热敏电阻保护拦截：感温器件严禁替换为普通固定阻值电阻"
        )

    # 1. Stock redline
    if candidate.stock_count is not None and candidate.stock_count <= 0:
        violations.append(f"候选料 {candidate.lcsc_id} SMT 库存为 0（{candidate.stock_count}）")

    # 2. Footprint mismatch check for auto-green replacement
    same_footprint = (
        bool(comp.footprint)
        and bool(candidate.footprint)
        and comp.footprint.strip().upper() == candidate.footprint.strip().upper()
    )
    if not same_footprint and comp.is_passive_smd:
        violations.append(
            f"封装不一致拦截：原封装 '{comp.footprint}' 与候选 '{candidate.footprint}' 不匹配"
        )

    # 3. Voltage rating redline (skip LEDs whose catalog voltage_rating_v is forward voltage Vf, not breakdown rating):
    #    - Hard floor (RED): candidate < max(rail * 1.5, 6.3V) on known rail
    #    - Zero-downgrade (GREEN): candidate >= original rating AND >= rail * 1.5
    #    - Context-verified safe derating (YELLOW): original was over-spec'd (e.g. 100V on 20V/3.3V rail),
    #      candidate < original BUT candidate >= max(rail * 2.0, 25V) (e.g. 50V cap on 20V or 3.3V rail)
    safe_derated_voltage = False
    is_led = _designator_prefix(comp.designator) == "LED"
    rail_v = sensitivity.inferred_rail_voltage_v
    hard_floor_v = round(rail_v * 1.5, 2) if (rail_v is not None and rail_v > 0) else None
    orig_v = comp.voltage_rating_v
    required_v = sensitivity.min_required_voltage_v

    if not is_led and (required_v is not None or hard_floor_v is not None):
        if candidate.voltage_rating_v is None:
            floor_show = required_v or hard_floor_v
            violations.append(
                f"候选料 {candidate.lcsc_id} 缺少耐压参数（要求 >= {floor_show:g}V）"
            )
        else:
            cand_v = candidate.voltage_rating_v
            if hard_floor_v is not None and cand_v < hard_floor_v:
                orig_tail = f"；原件 {orig_v:g}V" if orig_v is not None else ""
                violations.append(
                    f"耐压降额红线拦截：候选 {cand_v:g}V 低于安全底线 {hard_floor_v:g}V（1.5×~{rail_v:g}V 轨压{orig_tail}）"
                )
            elif orig_v is not None and cand_v < orig_v:
                # Allow context-verified safe derating ONLY when rail voltage is known
                # AND candidate maintains >= 2.0x rail voltage (and >= 25V)
                safe_yellow_floor = max((rail_v or 0.0) * 2.0, 25.0) if rail_v is not None else None
                if (
                    comp.is_passive_smd
                    and safe_yellow_floor is not None
                    and cand_v >= safe_yellow_floor
                ):
                    safe_derated_voltage = True
                    notes.append(
                        f"语境安全降额：{orig_v:g}V -> {cand_v:g}V（所在 ~{rail_v:g}V 轨保持 >= 2.0 倍余量）"
                    )
                else:
                    violations.append(
                        f"耐压降级拦截：候选 {cand_v:g}V 低于原规格 {orig_v:g}V（未知高压轨禁止猜测降额）"
                    )

    # 4. Tolerance redline (never downgrade precision)
    orig_tol = comp.tolerance_pct
    if orig_tol is not None and candidate.tolerance_pct is not None:
        if candidate.tolerance_pct > orig_tol:
            violations.append(
                f"精度降级拦截：候选 ±{candidate.tolerance_pct:g}% 劣于原规格 ±{orig_tol:g}%"
            )
    elif sensitivity.lock_tolerance:
        if candidate.tolerance_pct is None or candidate.tolerance_pct > 1.0:
            violations.append(
                f"精密网络精度锁拦截：要求 <= ±1%（候选：{candidate.tolerance_pct}）"
            )

    # 5. Dielectric stability redline (C0G/NP0 cannot downgrade to X7R/Y5V, etc.)
    orig_diel = comp.dielectric
    cand_diel = candidate.dielectric
    if orig_diel and cand_diel:
        if _DIELECTRIC_RANK.get(cand_diel, 0) < _DIELECTRIC_RANK.get(orig_diel, 0):
            violations.append(
                f"介质降级拦截：{orig_diel} -> {cand_diel}"
            )
    elif sensitivity.lock_dielectric and cand_diel != "C0G/NP0":
        violations.append(
            f"晶振/定时介质锁拦截：要求 C0G/NP0（候选：'{cand_diel or '未知'}'）"
        )

    # 6. Pinout mapping redline for active/polarized components
    if sensitivity.lock_pinout:
        prefix = _designator_prefix(comp.designator)
        is_diode_or_led = prefix in ("D", "LED", "TVS", "ZD")
        if not comp.pin_names or not candidate.pin_names:
            violations.append(
                "半导体/极性器件缺少完整引脚定义，禁止未核验替换"
            )
        else:
            mismatches = []
            for p_num, orig_name in comp.pin_names.items():
                cand_name = candidate.pin_names.get(p_num)
                if cand_name is None:
                    mismatches.append(f"Pin {p_num} 在候选料中缺失")
                elif _canonical_pin_role(orig_name, is_diode_or_led) != _canonical_pin_role(
                    cand_name, is_diode_or_led
                ):
                    mismatches.append(
                        f"Pin {p_num}: 原 {orig_name} != 候选 {cand_name}"
                    )
            if mismatches:
                violations.append("引脚/极性冲突拦截：" + "；".join(mismatches))
            else:
                notes.append("引脚与极性定义 100% 一致")

    if violations:
        return SafetyCheckResult(allowed=False, tier="red", violations=violations, notes=notes)

    # Green for verified same-footprint zero-downgrade passive Basic Parts;
    # Yellow for context-verified safe derating or active/polarized parts.
    if (
        comp.is_passive_smd
        and same_footprint
        and not sensitivity.lock_pinout
        and not safe_derated_voltage
        and candidate.part_class in ("basic", "preferred")
    ):
        if sensitivity.lock_tolerance and candidate.tolerance_pct is not None:
            notes.append(f"同封装基础库零降级替换（已通过 ±{candidate.tolerance_pct:g}% 精密网络校验）")
        else:
            notes.append("同封装无源基础库零降级替换")
        return SafetyCheckResult(allowed=True, tier="green", violations=[], notes=notes)

    notes.append("已通过电路语境与引脚校验（写回前建议人工确认）")
    return SafetyCheckResult(allowed=True, tier="yellow", violations=[], notes=notes)
