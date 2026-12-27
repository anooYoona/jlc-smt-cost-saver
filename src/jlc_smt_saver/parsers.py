"""EasyEDA Pro / JLCEDA Pro BOM, PnP, and netlist.json parsers."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import ComponentRecord

_TH_FOOTPRINT_HINTS = (
    "-TH_",
    "HDR-TH",
    "CONN-TH",
    "DC-IN-TH",
    "SW-TH",
    "DIP-",
    "DIP_",
    "THT",
    "PLUGIN",
    "AXIAL",
    "RADIAL",
    "TO-220",
    "TO-92",
    "KF301",
    "KF2510",
    "XH2.54",
    "PH2.0",
)

_SMD_FOOTPRINT_RE = re.compile(
    r"^(?:R|C|L|F|D|LED)?(?:01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)\b"
    r"|(?:-SMD_|_SMD|SOT-|SOP-|SOIC|SO-|QFN|QFP|LQFP|TSSOP|MSOP|DFN|SOD-|SMA_|SMB_|SMC_|BGA|WLCSP|LGA)",
    re.IGNORECASE,
)


def _read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def _detect_delimiter(first_line: str) -> str:
    if first_line.count("\t") >= first_line.count(","):
        return "\t"
    return ","


def _parse_mm(val: str) -> Optional[float]:
    if not val:
        return None
    m = re.search(r"(-?\d+(?:\.\d+)?)", val)
    return float(m.group(1)) if m else None


def _parse_voltage_v(text: str) -> Optional[float]:
    if not text:
        return None
    # Strip test-condition voltages like "@10V", "@4.5V" (common in MOSFET RDS(on) descriptions)
    cleaned = re.sub(r"@\s*\d+(?:\.\d+)?\s*(?:mV|kV|V)\b", " ", text, flags=re.IGNORECASE)
    # Also strip millivolts like 900mV / 550mV
    cleaned = re.sub(r"\d+(?:\.\d+)?\s*mV\b", " ", cleaned, flags=re.IGNORECASE)
    m_kv = re.search(r"(\d+(?:\.\d+)?)\s*kV\b", cleaned, re.IGNORECASE)
    if m_kv:
        return float(m_kv.group(1)) * 1000.0
    # Prefer the highest explicit rated voltage token (e.g. Vdss=30V over Vgs=12V)
    vals = [float(m) for m in re.findall(r"(?:^|[^A-Za-z0-9.])(\d+(?:\.\d+)?)\s*V\b", cleaned, re.IGNORECASE)]
    return max(vals) if vals else None


def _parse_tolerance_pct(text: str) -> Optional[float]:
    if not text:
        return None
    m = re.search(r"±?\s*(\d+(?:\.\d+)?)\s*%", text)
    return float(m.group(1)) if m else None


def _parse_dielectric(text: str) -> str:
    if not text:
        return ""
    for code in ("C0G", "NP0", "X7R", "X7S", "X5R", "X6S", "Y5V", "Z5U"):
        if re.search(rf"\b{code}\b", text, re.IGNORECASE):
            return "C0G/NP0" if code in ("C0G", "NP0") else code.upper()
    return ""


def _normalize_part_class(raw: str) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return "unknown"
    if "basic" in s or "基础" in s:
        return "basic"
    if "prefer" in s or "优选" in s:
        return "preferred"
    if "extend" in s or "扩展" in s:
        return "extended"
    return "unknown"


def _infer_mount_type(
    footprint: str = "",
    supplier_footprint: str = "",
    pnp_smd: str = "",
    description: str = "",
) -> str:
    fp_up = (footprint or "").upper()
    # Explicit SMD / hybrid SMD connectors (e.g., USB-C_SMD-TYPE-C-31-M-12_1)
    # must NEVER be misclassified as hand-solderable through-hole plugins.
    if any(k in fp_up for k in ("_SMD-", "-SMD_", "USB-C_SMD", "TYPE-C-SMD")):
        return "smd"

    if any(h in fp_up for h in _TH_FOOTPRINT_HINTS):
        return "plugin"

    smd_flag = (pnp_smd or "").strip().lower()
    if smd_flag in ("yes", "true", "smd", "1"):
        return "smd"
    if smd_flag in ("no", "false", "th", "tht", "plugin", "0"):
        return "plugin"

    sf = (supplier_footprint or "").upper()
    if any(k in sf for k in ("PLUGIN", "DIP", "THT", "直插", "插件")):
        return "plugin"
    if "SMD" in sf or "贴片" in sf:
        return "smd"

    if _SMD_FOOTPRINT_RE.search(footprint or ""):
        return "smd"

    desc = (description or "")
    if any(k in desc for k in ("插件", "直插", "弯插")):
        return "plugin"
    if any(k in desc for k in ("贴片", "卧贴", "立贴")):
        return "smd"
    return "unknown"


def _normalize_side(layer: str) -> str:
    s = (layer or "").strip().lower()
    if s in ("t", "top", "top layer", "顶层"):
        return "top"
    if s in ("b", "bot", "bottom", "bottom layer", "底层"):
        return "bottom"
    return "unknown"


def _clean_prop(val: Any) -> str:
    """Strip whitespace and discard unresolved EasyEDA template tokens like '={Value}'."""
    s = str(val or "").strip()
    if re.match(r"^=\{[^}]+\}$", s):
        return ""
    return s


def _normalize_lcsc(val: str) -> str:
    s = (val or "").strip().upper()
    m = re.match(r"^(C\d{4,})$", s)
    return m.group(1) if m else s


def parse_bom_csv(path: str | Path) -> List[Dict[str, str]]:
    """Parse EasyEDA Pro BOM CSV/TSV (UTF-16 LE or UTF-8) into expanded per-designator rows."""
    text = _read_text_auto(Path(path))
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    delim = _detect_delimiter(lines[0])
    reader = csv.DictReader(lines, delimiter=delim)
    expanded: List[Dict[str, str]] = []
    for row in reader:
        norm = {
            (k or "").strip().lower(): (v or "").strip()
            for k, v in row.items()
            if k is not None
        }
        des_str = norm.get("designator") or norm.get("位号") or ""
        designators = [d.strip() for d in re.split(r"[,;\s]+", des_str) if d.strip()]
        if not designators:
            continue
        for d in designators:
            item = dict(norm)
            item["designator"] = d
            expanded.append(item)
    return expanded


def parse_pnp_csv(path: str | Path) -> Dict[str, Dict[str, str]]:
    """Parse EasyEDA Pro Pick-and-Place CSV/TSV keyed by Designator."""
    text = _read_text_auto(Path(path))
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return {}
    delim = _detect_delimiter(lines[0])
    reader = csv.DictReader(lines, delimiter=delim)
    result: Dict[str, Dict[str, str]] = {}
    for row in reader:
        norm = {
            (k or "").strip().lower(): (v or "").strip()
            for k, v in row.items()
            if k is not None
        }
        des = norm.get("designator") or norm.get("位号") or ""
        if des:
            result[des] = norm
    return result


def parse_netlist_json(path: str | Path) -> Dict[str, Dict[str, Any]]:
    """Parse EasyEDA Pro netlist.json keyed by Designator."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_comps = data.get("components", {})
    by_designator: Dict[str, Dict[str, Any]] = {}
    for _comp_id, comp in raw_comps.items():
        props = comp.get("props", {}) or {}
        des = (props.get("Designator") or "").strip()
        if not des:
            continue
        pin_info = comp.get("pinInfoMap", {}) or {}
        pin_nets: Dict[str, str] = {}
        pin_names: Dict[str, str] = {}
        for p_key, p_val in pin_info.items():
            p_num = str(p_val.get("number") or p_key).strip()
            p_net = str(p_val.get("net") or "").strip()
            p_name = str(p_val.get("name") or "").strip()
            if p_net:
                pin_nets[p_num] = p_net
            if p_name:
                pin_names[p_num] = p_name
        by_designator[des] = {
            "props": props,
            "pin_nets": pin_nets,
            "pin_names": pin_names,
            "pin_count": len(pin_info) if pin_info else 2,
        }
    return by_designator


def load_board_components(
    bom_path: Optional[str | Path] = None,
    pnp_path: Optional[str | Path] = None,
    netlist_path: Optional[str | Path] = None,
) -> List[ComponentRecord]:
    """Merge BOM, PnP, and netlist.json into a unified list of ComponentRecord objects."""
    bom_by_des: Dict[str, Dict[str, str]] = {}
    if bom_path:
        for row in parse_bom_csv(bom_path):
            bom_by_des[row["designator"]] = row

    pnp_by_des: Dict[str, Dict[str, str]] = parse_pnp_csv(pnp_path) if pnp_path else {}
    net_by_des: Dict[str, Dict[str, Any]] = (
        parse_netlist_json(netlist_path) if netlist_path else {}
    )

    all_designators = sorted(
        set(bom_by_des) | set(pnp_by_des) | set(net_by_des),
        key=_natural_designator_key,
    )

    records: List[ComponentRecord] = []
    for des in all_designators:
        bom = bom_by_des.get(des, {})
        pnp = pnp_by_des.get(des, {})
        net = net_by_des.get(des, {})
        props = net.get("props", {})

        add_into_bom = str(props.get("Add into BOM", "yes")).strip().lower() != "no"
        convert_to_pcb = str(props.get("Convert to PCB", "yes")).strip().lower() != "no"
        if not add_into_bom and des not in bom_by_des:
            continue

        lcsc_id = _normalize_lcsc(
            _clean_prop(bom.get("supplier part"))
            or _clean_prop(bom.get("lcsc part"))
            or _clean_prop(bom.get("lcsc"))
            or _clean_prop(props.get("Supplier Part"))
        )
        mpn = (
            _clean_prop(bom.get("manufacturer part"))
            or _clean_prop(props.get("Manufacturer Part"))
            or _clean_prop(props.get("Name"))
        )
        comment = (
            _clean_prop(bom.get("comment"))
            or _clean_prop(pnp.get("comment"))
            or _clean_prop(props.get("Name"))
        )
        value = (
            _clean_prop(bom.get("value"))
            or _clean_prop(pnp.get("value"))
            or _clean_prop(props.get("Value"))
        )
        footprint = (
            _clean_prop(pnp.get("footprint"))
            or _clean_prop(bom.get("footprint"))
            or _clean_prop(props.get("Footprint"))
        )
        description = _clean_prop(props.get("Description"))
        supplier_fp = _clean_prop(props.get("Supplier Footprint"))

        # Never inherit copy-pasted 'Basic Part' class when no LCSC ID is bound
        part_class = (
            _normalize_part_class(
                str(props.get("JLCPCB Part Class") or bom.get("part class") or "")
            )
            if lcsc_id
            else "unknown"
        )
        mount_type = _infer_mount_type(
            footprint=footprint,
            supplier_footprint=supplier_fp,
            pnp_smd=pnp.get("smd", ""),
            description=description,
        )
        side = _normalize_side(pnp.get("layer", "")) if pnp else "top"
        if side == "unknown":
            side = "top"

        pins_raw = pnp.get("pins") or ""
        if pins_raw.isdigit():
            pin_count = int(pins_raw)
        elif net.get("pin_count"):
            pin_count = int(net["pin_count"])
        else:
            pin_count = 2

        spec_blob = " ".join(
            [
                str(props.get("Voltage Rating") or ""),
                str(props.get("Tolerance") or ""),
                str(props.get("Temperature Coefficient") or ""),
                description,
                comment,
                mpn,
                value,
            ]
        )

        rot_val = _parse_mm(pnp.get("rotation", "")) if pnp else None
        rec = ComponentRecord(
            designator=des,
            lcsc_id=lcsc_id,
            mpn=mpn,
            comment=comment,
            value=value,
            footprint=footprint,
            mount_type=mount_type,
            part_class=part_class,
            side=side,
            pin_count=max(1, pin_count),
            mid_x_mm=_parse_mm(pnp.get("mid x", "")),
            mid_y_mm=_parse_mm(pnp.get("mid y", "")),
            rotation_deg=rot_val if rot_val is not None else 0.0,
            add_into_bom=add_into_bom,
            convert_to_pcb=convert_to_pcb,
            description=description,
            voltage_rating_v=_parse_voltage_v(spec_blob),
            tolerance_pct=_parse_tolerance_pct(spec_blob),
            dielectric=_parse_dielectric(spec_blob),
            pin_nets=dict(net.get("pin_nets", {})),
            pin_names=dict(net.get("pin_names", {})),
            raw_props=dict(props),
        )
        records.append(rec)

    return records


def _natural_designator_key(des: str) -> Tuple[str, int, str]:
    m = re.match(r"^([A-Za-z_]+)(\d+)(.*)$", des)
    if m:
        return (m.group(1).upper(), int(m.group(2)), m.group(3))
    return (des.upper(), 0, "")
