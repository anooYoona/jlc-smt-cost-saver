"""Deterministic electrical value and package normalizers for passive/active matching."""

from __future__ import annotations

import math
import re
from typing import Optional, Tuple

_IMPERIAL_PKG_RE = re.compile(
    r"(?:^|[^0-9])(01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)(?:[^0-9]|$)"
)

_NAMED_PKG_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:^|[^A-Z0-9])(?:T?SOT-?23-6)(?:$|[^A-Z0-9])", re.IGNORECASE), "SOT-23-6"),
    (re.compile(r"(?:^|[^A-Z0-9])(?:SOT-?23-5|SOT-?25-5)(?:$|[^A-Z0-9])", re.IGNORECASE), "SOT-23-5"),
    (re.compile(r"(?:^|[^A-Z0-9])(?:SOT-?23-3|SOT-?23)(?:$|[^A-Z0-9])", re.IGNORECASE), "SOT-23-3"),
    (re.compile(r"(?:^|[^A-Z0-9])SOT-?223(?:$|[^A-Z0-9])", re.IGNORECASE), "SOT-223"),
    (re.compile(r"(?:^|[^A-Z0-9])SOT-?89(?:$|[^A-Z0-9])", re.IGNORECASE), "SOT-89"),
    (re.compile(r"(?:^|[^A-Z0-9])SOD-?123(?:$|[^A-Z0-9])", re.IGNORECASE), "SOD-123"),
    (re.compile(r"(?:^|[^A-Z0-9])SOD-?323(?:$|[^A-Z0-9])", re.IGNORECASE), "SOD-323"),
    (re.compile(r"(?:^|[^A-Z0-9])SOD-?523(?:$|[^A-Z0-9])", re.IGNORECASE), "SOD-523"),
    (re.compile(r"(?:^|[^A-Z0-9])(?:SMA|DO-214AC)(?:$|[^A-Z0-9])", re.IGNORECASE), "SMA"),
    (re.compile(r"(?:^|[^A-Z0-9])(?:SMB|DO-214AA)(?:$|[^A-Z0-9])", re.IGNORECASE), "SMB"),
    (re.compile(r"(?:^|[^A-Z0-9])(?:SMC|DO-214AB)(?:$|[^A-Z0-9])", re.IGNORECASE), "SMC"),
    (re.compile(r"(?:^|[^A-Z0-9])ESOP-?8(?:$|[^A-Z0-9])", re.IGNORECASE), "ESOP-8"),
    (re.compile(r"(?:^|[^A-Z0-9])(?:SOIC-?8|SOP-?8|SO-?8)(?:$|[^A-Z0-9])", re.IGNORECASE), "SOIC-8"),
    (re.compile(r"(?:^|[^A-Z0-9])(?:SOIC-?16|SOP-?16)(?:$|[^A-Z0-9])", re.IGNORECASE), "SOIC-16"),
)


def infer_category(designator: str, description: str = "", footprint: str = "", mpn: str = "") -> str:
    """Infer component category: R, C, L, D, LED, Q, U, F, J, SW, THERMISTOR, VARISTOR, OTHER."""
    blob = f"{mpn} {description} {footprint}".upper()
    # Special resistive/protective devices that often carry 'R*' designators must NEVER
    # be misclassified as generic fixed resistors!
    if any(k in blob for k in ("NTC", "PTC", "THERMISTOR", "热敏", "SDNT", "MF52", "NCP18", "NCP15")):
        return "THERMISTOR"
    if any(k in blob for k in ("VARISTOR", "压敏", "MOV")):
        return "VARISTOR"

    prefix = "".join(ch for ch in (designator or "") if ch.isalpha()).upper()
    if prefix in ("LED",):
        return "LED"
    if prefix in ("RT", "NTC", "PTC", "TH"):
        return "THERMISTOR"
    if prefix in ("RV", "MOV"):
        return "VARISTOR"
    if prefix in ("R", "RN"):
        return "R"
    if prefix in ("C",):
        return "C"
    if prefix in ("L", "FB"):
        return "L"
    if prefix in ("D", "TVS", "ZD"):
        return "D"
    if prefix in ("Q",):
        return "Q"
    if prefix in ("U", "IC", "VR"):
        return "U"
    if prefix in ("F",):
        return "F"
    if prefix in ("J", "P", "CON", "USB", "CN"):
        return "J"
    if prefix in ("SW", "KEY", "EC", "K"):
        return "SW"

    if "LED" in blob:
        return "LED"
    if "电阻" in blob or "RES" in blob:
        return "R"
    if "电容" in blob or "CAP" in blob:
        return "C"
    if "电感" in blob or "IND" in blob:
        return "L"
    if "二极管" in blob or "DIODE" in blob or "TVS" in blob:
        return "D"
    if "MOS" in blob or "晶体管" in blob or "三极管" in blob:
        return "Q"
    return "OTHER"


def normalize_package(footprint: str, category: str = "") -> str:
    """Normalize EasyEDA/JLCPCB footprint strings to canonical package tokens."""
    fp = (footprint or "").strip()
    if not fp:
        return ""
    up = fp.upper()

    # LED metric dimensions commonly used by EasyEDA Pro: L1.6-W0.8 == 0603, L2.0-W1.25 == 0805
    if category == "LED" or "LED" in up:
        if "L1.6-W0.8" in up or "0603" in up:
            return "LED-0603"
        if "L2.0-W1.25" in up or "0805" in up:
            return "LED-0805"
        if "L1.0-W0.5" in up or "0402" in up:
            return "LED-0402"

    for pat, canonical in _NAMED_PKG_PATTERNS:
        if pat.search(fp):
            return canonical

    m_imp = _IMPERIAL_PKG_RE.search(up)
    if m_imp:
        size = m_imp.group(1)
        if category in ("R", "C", "L", "F"):
            return f"{category}{size}"
        return size

    return up


def parse_resistance_ohms(text: str) -> Optional[float]:
    """Parse resistance strings like '10kΩ', '4k7', '20mΩ', '0R', '100Ω', '1MΩ'."""
    if not text:
        return None
    s = text.strip()

    # 1. Milliohm (case-sensitive 'm' before Ω/ohm/R)
    m_mohm = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*m(?:Ω|ohm|R)\b", s)
    if m_mohm:
        return float(m_mohm.group(1)) * 1e-3

    # 2. Explicit Megaohm (uppercase M with optional Ω/ohm, not followed by digits/%)
    m_meg = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*M(?:Ω|ohm)(?![A-Za-z0-9%])", s)
    if m_meg:
        return float(m_meg.group(1)) * 1e6

    # 3. Explicit Kiloohm with Ω/ohm (e.g. '5.1kΩ', '10kΩ')
    m_k_ohm = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*[kK](?:Ω|ohm)(?![A-Za-z0-9%])", s)
    if m_k_ohm:
        return float(m_k_ohm.group(1)) * 1e3

    # 4. Explicit plain ohm with Ω/ohm (e.g. '100Ω', '0Ω')
    m_ohm_sym = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(?:Ω|ohm)(?![A-Za-z0-9%])", s, re.IGNORECASE)
    if m_ohm_sym:
        return float(m_ohm_sym.group(1))

    # 5. Shorthand notation like '4k7', '2R2', '1M5' (never match '5.1K1%' inside MPN!)
    m_short = re.search(r"(?<![A-Za-z0-9.])(\d+)([rRkKM])(\d+)(?![A-Za-z0-9%])", s)
    if m_short:
        whole, unit, frac = m_short.group(1), m_short.group(2), m_short.group(3)
        val = float(f"{whole}.{frac}")
        mult = {"r": 1.0, "R": 1.0, "k": 1e3, "K": 1e3, "M": 1e6}[unit]
        return val * mult

    # 6. Plain k / M / R suffix without Ω symbol (e.g. '10k', '0R', '1M')
    m_meg_bare = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*M(?![A-Za-z0-9%])", s)
    if m_meg_bare:
        return float(m_meg_bare.group(1)) * 1e6

    m_k_bare = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*[kK](?![A-Za-z0-9%])", s)
    if m_k_bare:
        return float(m_k_bare.group(1)) * 1e3

    m_r_bare = re.search(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*R(?![A-Za-z0-9%])", s, re.IGNORECASE)
    if m_r_bare:
        return float(m_r_bare.group(1))

    return None


def parse_capacitance_farads(text: str) -> Optional[float]:
    """Parse capacitance strings like '100nF', '0.1uF', '10uF', '22pF', '1nF'."""
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(p|n|u|µ|μ|m)F?\b", text, re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "p":
        return val * 1e-12
    if unit == "n":
        return val * 1e-9
    if unit in ("u", "µ", "μ"):
        return val * 1e-6
    if unit == "m":
        return val * 1e-3
    return None


def parse_inductance_henrys(text: str) -> Optional[float]:
    """Parse inductance strings like '4.7uH', '10uH', '100nH', '1mH'."""
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(n|u|µ|μ|m)H\b", text, re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "n":
        return val * 1e-9
    if unit in ("u", "µ", "μ"):
        return val * 1e-6
    if unit == "m":
        return val * 1e-3
    return None


def parse_resistor_mpn_ohms(mpn: str) -> Optional[float]:
    """Extract resistance in ohms from common thick-film resistor MPNs (e.g. 0603WAF470JT5E -> 47Ω, 0603WAF1002T5E -> 10kΩ)."""
    if not mpn:
        return None
    s = mpn.strip().upper()
    # UNI-ROYAL / Yageo / FH 3-digit + multiplier or 4-digit EIA codes:
    # e.g. 0603WAF1002T5E -> 100 * 10^2 = 10k; 0603WAF470JT5E -> 47 * 10^0 = 47Ω; 0603WAF4701T5E -> 4.7k
    m4 = re.search(r"(?:0201|0402|0603|0805|1206|2512)[A-Z]{1,4}(\d{3})([0-6])(?:T|F|J|K|$)", s)
    if m4:
        digits, mult = int(m4.group(1)), int(m4.group(2))
        return float(digits * (10 ** mult))
    m3 = re.search(r"(?:0201|0402|0603|0805|1206|2512)[A-Z]{1,4}(\d{2})([0-6])(?:J|K|T|$)", s)
    if m3:
        digits, mult = int(m3.group(1)), int(m3.group(2))
        return float(digits * (10 ** mult))
    return parse_resistance_ohms(s)


def parse_passive_si(category: str, text: str) -> Optional[float]:
    if category == "R":
        return parse_resistance_ohms(text)
    if category == "C":
        return parse_capacitance_farads(text)
    if category == "L":
        return parse_inductance_henrys(text)
    return None


def values_match(a: Optional[float], b: Optional[float], rel_tol: float = 1e-3) -> bool:
    if a is None or b is None:
        return False
    if a == 0.0 and b == 0.0:
        return True
    return math.isclose(a, b, rel_tol=rel_tol, abs_tol=1e-15)
