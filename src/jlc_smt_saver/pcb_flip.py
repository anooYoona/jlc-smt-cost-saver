"""M2a: Bottom-to-Top PCB Flip Space Advisor (Courtyard & PnP 2D collision solver).

Detects minority bottom-side SMD components that disqualify Economic SMT
(forcing expensive double-sided Standard SMT), parses `.epcb2` Courtyard/Pad
envelopes (or falls back to PnP coordinates + package size table), and searches
for collision-free top-side landing coordinates near each bottom part.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .context_analyzer import analyze_circuit_context
from .models import ComponentRecord
from .specs import infer_category, normalize_package

_MIL_TO_MM = 0.0254

# Conservative fallback body+courtyard envelopes (width_mm, height_mm) when only PnP is provided
_FALLBACK_PACKAGE_SIZE_MM: Dict[str, Tuple[float, float]] = {
    "0402": (1.6, 1.0),
    "R0402": (1.6, 1.0),
    "C0402": (1.6, 1.0),
    "0603": (2.4, 1.4),
    "R0603": (2.4, 1.4),
    "C0603": (2.4, 1.4),
    "LED-0603": (2.4, 1.4),
    "0805": (3.0, 2.0),
    "R0805": (3.0, 2.0),
    "C0805": (3.0, 2.0),
    "LED-0805": (3.0, 2.0),
    "1206": (4.2, 2.4),
    "R1206": (4.2, 2.4),
    "C1206": (4.2, 2.4),
    "2512": (7.4, 4.0),
    "R2512": (7.4, 4.0),
    "SOT-23-3": (3.6, 3.2),
    "SOT-23-5": (3.6, 3.4),
    "SOT-23-6": (3.6, 3.4),
    "SOT-89": (5.2, 4.8),
    "SOT-223": (7.2, 7.6),
    "SOD-123": (4.2, 2.2),
    "SOD-323": (3.0, 1.8),
    "SMA": (5.8, 3.2),
    "SMB": (6.0, 4.2),
    "SOIC-8": (6.6, 5.6),
    "ESOP-8": (6.6, 5.6),
}


@dataclass
class Rect2D:
    """Axis-aligned 2D rectangle in mm."""

    x_min: float
    y_min: float
    x_max: float
    y_max: float

    @property
    def width(self) -> float:
        return max(0.0, self.x_max - self.x_min)

    @property
    def height(self) -> float:
        return max(0.0, self.y_max - self.y_min)

    @property
    def cx(self) -> float:
        return (self.x_min + self.x_max) / 2.0

    @property
    def cy(self) -> float:
        return (self.y_min + self.y_max) / 2.0

    def expanded(self, margin: float) -> "Rect2D":
        return Rect2D(
            self.x_min - margin,
            self.y_min - margin,
            self.x_max + margin,
            self.y_max + margin,
        )

    def intersects(self, other: "Rect2D") -> bool:
        return not (
            self.x_max <= other.x_min
            or other.x_max <= self.x_min
            or self.y_max <= other.y_min
            or other.y_max <= self.y_min
        )

    def inside(self, container: "Rect2D") -> bool:
        return (
            self.x_min >= container.x_min
            and self.x_max <= container.x_max
            and self.y_min >= container.y_min
            and self.y_max <= container.y_max
        )


@dataclass
class FlipCandidateProposal:
    """Geometric space feasibility + semantic context clues for AI-assisted flip review."""

    designator: str
    footprint: str
    current_x_mm: float
    current_y_mm: float
    width_mm: float
    height_mm: float
    space_available: bool
    review_status: str = "needs_ai_context_review"  # "auto_clear" | "needs_ai_context_review" | "space_blocked"
    suggested_top_x_mm: Optional[float] = None
    suggested_top_y_mm: Optional[float] = None
    shift_distance_mm: Optional[float] = None
    context_clues: List[str] = field(default_factory=list)
    note: str = ""

    @property
    def flippable(self) -> bool:
        """True whenever a collision-free Top-side landing spot exists."""
        return self.space_available


@dataclass
class FlipFeasibilityReport:
    """Board-level geometric space & AI-review report for minority bottom-side SMD parts."""

    source: str  # "epcb2" | "pnp"
    board_bounds_mm: Optional[Rect2D]
    top_smd_count: int
    bottom_smd_count: int
    needs_flip: bool
    all_space_available: bool
    ai_review_required_count: int
    estimated_economic_unlock_cny: float
    proposals: List[FlipCandidateProposal] = field(default_factory=list)
    summary: str = ""


def _rotate_pt(x: float, y: float, angle_deg: float) -> Tuple[float, float]:
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    return x * ca - y * sa, x * sa + y * ca


def _extract_path_points(path: Any) -> List[Tuple[float, float]]:
    pts: List[Tuple[float, float]] = []
    if not isinstance(path, list):
        return pts
    if len(path) == 1 and isinstance(path[0], list) and len(path[0]) >= 4 and path[0][0] == "CIRCLE":
        _, cx, cy, r = path[0][:4]
        return [(float(cx) - float(r), float(cy) - float(r)), (float(cx) + float(r), float(cy) + float(r))]
    if len(path) >= 4 and path[0] == "CIRCLE":
        _, cx, cy, r = path[:4]
        return [(float(cx) - float(r), float(cy) - float(r)), (float(cx) + float(r), float(cy) + float(r))]
    i = 0
    while i < len(path):
        item = path[i]
        if isinstance(item, (int, float)) and i + 1 < len(path) and isinstance(path[i + 1], (int, float)):
            pts.append((float(item), float(path[i + 1])))
            i += 2
        elif item == "ARC" and i + 3 < len(path):
            if isinstance(path[i + 2], (int, float)) and isinstance(path[i + 3], (int, float)):
                pts.append((float(path[i + 2]), float(path[i + 3])))
            i += 4
        else:
            i += 1
    return pts


def _estimate_size_from_footprint(footprint: str) -> Tuple[float, float]:
    norm = normalize_package(footprint)
    if norm in _FALLBACK_PACKAGE_SIZE_MM:
        return _FALLBACK_PACKAGE_SIZE_MM[norm]
    m_lw = re.search(r"L(\d+(?:\.\d+)?)-W(\d+(?:\.\d+)?)", footprint or "", re.IGNORECASE)
    if m_lw:
        return (float(m_lw.group(1)) + 1.0, float(m_lw.group(2)) + 1.0)
    return (3.6, 2.6)


def parse_epcb2_courtyards(
    epcb2_path: str | Path,
) -> Tuple[Optional[Rect2D], List[Tuple[str, str, str, Rect2D]]]:
    """Parse `.epcb2` directly to extract board outline and per-component 2D Courtyard rects (mm).

    Returns `(board_bounds_mm, [(designator, footprint_name, side, rect_mm), ...])`.
    """
    lines = Path(epcb2_path).read_text(encoding="utf-8", errors="replace").splitlines()
    cur_doc: Optional[Dict[str, Any]] = None
    footprints: Dict[str, Dict[str, Any]] = {}
    components: Dict[str, Dict[str, Any]] = {}
    comp_attrs: Dict[str, Dict[str, str]] = {}
    outline_pts_mil: List[Tuple[float, float]] = []

    for ln in lines:
        if "||" not in ln:
            continue
        head_s, body_s = ln.split("||", 1)
        body_s = body_s.rstrip("|")
        try:
            head = json.loads(head_s)
            body = json.loads(body_s)
        except json.JSONDecodeError:
            continue
        rtype = head.get("type")

        if rtype == "DOCHEAD":
            dtype = body.get("docType")
            uuid = body.get("uuid")
            cur_doc = {"docType": dtype, "uuid": uuid}
            if dtype == "FOOTPRINT" and uuid:
                footprints[uuid] = {
                    "title": body.get("title", ""),
                    "shape_pts": [],
                    "silk_pts": [],
                    "pad_pts": [],
                }
        elif cur_doc and cur_doc.get("docType") == "FOOTPRINT":
            fp = footprints[cur_doc["uuid"]]
            if rtype in ("POLY", "FILL"):
                lid = body.get("layerId")
                pts = _extract_path_points(body.get("path"))
                if lid == 48:
                    fp["shape_pts"].extend(pts)
                elif lid in (3, 4):
                    fp["silk_pts"].extend(pts)
            elif rtype == "PAD":
                cx = float(body.get("centerX", 0))
                cy = float(body.get("centerY", 0))
                dpad = body.get("defaultPad") or {}
                w = float(dpad.get("width", 20))
                h = float(dpad.get("height", 20))
                fp["pad_pts"].extend([(cx - w / 2, cy - h / 2), (cx + w / 2, cy + h / 2)])
        elif cur_doc and cur_doc.get("docType") == "PCB":
            if rtype == "COMPONENT":
                cid = head.get("id")
                if cid:
                    components[cid] = {
                        "id": cid,
                        "x": float(body.get("x", 0)),
                        "y": float(body.get("y", 0)),
                        "angle": float(body.get("angle", 0)),
                        "layerId": int(body.get("layerId", 1)),
                        "footprintUuid": body.get("footprintUuid", ""),
                    }
            elif rtype == "ATTR":
                pid = body.get("parentId")
                k = body.get("key")
                v = body.get("value")
                if pid and k:
                    comp_attrs.setdefault(pid, {})[str(k)] = str(v or "")
            elif rtype in ("POLY", "LINE", "ARC") and int(body.get("layerId", 0)) == 11:
                outline_pts_mil.extend(_extract_path_points(body.get("path")))
                if "startX" in body and "endX" in body:
                    outline_pts_mil.append((float(body["startX"]), float(body["startY"])))
                    outline_pts_mil.append((float(body["endX"]), float(body["endY"])))

    placements: List[Tuple[str, str, str, Rect2D]] = []
    all_x_mm: List[float] = []
    all_y_mm: List[float] = []

    for cid, comp in components.items():
        attrs = comp_attrs.get(cid, {})
        des = attrs.get("Designator") or cid
        fp_uuid = comp.get("footprintUuid") or attrs.get("Footprint", "")
        fp_data = footprints.get(fp_uuid, {})
        fp_title = str(fp_data.get("title") or attrs.get("Footprint") or "")
        side = "bottom" if comp["layerId"] == 2 else "top"

        local_pts = fp_data.get("shape_pts") or fp_data.get("pad_pts") or fp_data.get("silk_pts") or []
        cx_mil, cy_mil, ang = comp["x"], comp["y"], comp["angle"]
        if local_pts:
            world_mm = []
            for lx, ly in local_pts:
                rx, ry = _rotate_pt(lx, ly, ang)
                world_mm.append(((cx_mil + rx) * _MIL_TO_MM, (cy_mil + ry) * _MIL_TO_MM))
            xs = [p[0] for p in world_mm]
            ys = [p[1] for p in world_mm]
            rect = Rect2D(min(xs), min(ys), max(xs), max(ys))
        else:
            w_mm, h_mm = _estimate_size_from_footprint(fp_title)
            cx_mm, cy_mm = cx_mil * _MIL_TO_MM, cy_mil * _MIL_TO_MM
            rect = Rect2D(cx_mm - w_mm / 2, cy_mm - h_mm / 2, cx_mm + w_mm / 2, cy_mm + h_mm / 2)

        placements.append((des, fp_title, side, rect))
        all_x_mm.extend([rect.x_min, rect.x_max])
        all_y_mm.extend([rect.y_min, rect.y_max])

    board_bounds: Optional[Rect2D] = None
    if outline_pts_mil:
        ox = [p[0] * _MIL_TO_MM for p in outline_pts_mil]
        oy = [p[1] * _MIL_TO_MM for p in outline_pts_mil]
        board_bounds = Rect2D(min(ox), min(oy), max(ox), max(oy))
    elif all_x_mm and all_y_mm:
        board_bounds = Rect2D(min(all_x_mm) - 2.0, min(all_y_mm) - 2.0, max(all_x_mm) + 2.0, max(all_y_mm) + 2.0)

    return board_bounds, placements


def _find_nearest_free_top_spot(
    target_cx: float,
    target_cy: float,
    w_mm: float,
    h_mm: float,
    board_bounds: Rect2D,
    occupied: List[Rect2D],
    clearance_mm: float = 0.6,
    edge_margin_mm: float = 1.5,
    step_mm: float = 1.0,
) -> Optional[Tuple[float, float, float]]:
    """Spiral grid search around (target_cx, target_cy) for a collision-free top-side spot."""
    safe_board = Rect2D(
        board_bounds.x_min + edge_margin_mm,
        board_bounds.y_min + edge_margin_mm,
        board_bounds.x_max - edge_margin_mm,
        board_bounds.y_max - edge_margin_mm,
    )
    if safe_board.width < w_mm or safe_board.height < h_mm:
        safe_board = board_bounds

    # Try exact same X,Y first, then expanding concentric rings up to full board span
    max_r = int(math.ceil(max(board_bounds.width, board_bounds.height) / step_mm)) + 1

    def _is_valid(cx: float, cy: float) -> bool:
        cand = Rect2D(cx - w_mm / 2, cy - h_mm / 2, cx + w_mm / 2, cy + h_mm / 2)
        if not cand.inside(safe_board):
            return False
        padded = cand.expanded(clearance_mm)
        return not any(padded.intersects(occ) for occ in occupied)

    if _is_valid(target_cx, target_cy):
        return (round(target_cx, 2), round(target_cy, 2), 0.0)

    best: Optional[Tuple[float, float, float]] = None
    for ring in range(1, min(max_r, 40)):
        ring_hits: List[Tuple[float, float, float]] = []
        for dx_i in range(-ring, ring + 1):
            for dy_i in range(-ring, ring + 1):
                if abs(dx_i) != ring and abs(dy_i) != ring:
                    continue
                cx = target_cx + dx_i * step_mm
                cy = target_cy + dy_i * step_mm
                if _is_valid(cx, cy):
                    dist = math.hypot(cx - target_cx, cy - target_cy)
                    ring_hits.append((dist, cx, cy))
        if ring_hits:
            ring_hits.sort(key=lambda t: t[0])
            d, bx, by = ring_hits[0]
            best = (round(bx, 2), round(by, 2), round(d, 2))
            break
    return best


def analyze_flip_feasibility(
    components: Optional[List[ComponentRecord]] = None,
    epcb2_path: Optional[str | Path] = None,
    clearance_mm: float = 0.6,
    economic_unlock_estimate_cny: float = 370.0,
) -> FlipFeasibilityReport:
    """Evaluate whether bottom-side SMD parts can move to empty top-side courtyard regions."""
    top_obstacles: List[Rect2D] = []
    bottom_targets: List[Tuple[str, str, Rect2D]] = []
    source = "pnp"
    board_bounds: Optional[Rect2D] = None

    if epcb2_path and Path(epcb2_path).exists():
        source = "epcb2"
        board_bounds, placements = parse_epcb2_courtyards(epcb2_path)
        comp_by_des = {c.designator: c for c in (components or [])}
        for des, fp, side, rect in placements:
            c = comp_by_des.get(des)
            if c and c.mount_type == "plugin":
                # Through-hole parts occupy both sides as obstacles on top
                top_obstacles.append(rect)
                continue
            if side == "bottom":
                bottom_targets.append((des, fp, rect))
            else:
                top_obstacles.append(rect)
    else:
        xs: List[float] = []
        ys: List[float] = []
        for c in components or []:
            if c.mid_x_mm is None or c.mid_y_mm is None or not c.convert_to_pcb:
                continue
            w_mm, h_mm = _estimate_size_from_footprint(c.footprint)
            rect = Rect2D(
                c.mid_x_mm - w_mm / 2,
                c.mid_y_mm - h_mm / 2,
                c.mid_x_mm + w_mm / 2,
                c.mid_y_mm + h_mm / 2,
            )
            xs.extend([rect.x_min, rect.x_max])
            ys.extend([rect.y_min, rect.y_max])
            if c.mount_type == "plugin":
                top_obstacles.append(rect)
            elif c.side == "bottom":
                bottom_targets.append((c.designator, c.footprint, rect))
            else:
                top_obstacles.append(rect)
        if xs and ys:
            board_bounds = Rect2D(min(xs) - 2.5, min(ys) - 2.5, max(xs) + 2.5, max(ys) + 2.5)

    top_count = len(top_obstacles)
    bot_count = len(bottom_targets)
    if bot_count == 0 or top_count == 0:
        return FlipFeasibilityReport(
            source=source,
            board_bounds_mm=board_bounds,
            top_smd_count=top_count,
            bottom_smd_count=bot_count,
            needs_flip=False,
            all_space_available=True,
            ai_review_required_count=0,
            estimated_economic_unlock_cny=0.0,
            proposals=[],
            summary="单面贴片布局已满足经济型单面要求，无需评估翻面。",
        )

    assert board_bounds is not None
    comp_by_des = {c.designator: c for c in (components or [])}
    sensitivities = analyze_circuit_context(components or []) if components else {}

    # Semantic context clues handed to the AI Agent so it reasons about board purpose & front/back roles
    # instead of hard-blocking every LED/sensor/active component blindly.
    _CONTEXT_SENSITIVE_CATEGORIES = {"LED", "SW", "J", "U", "Q", "L", "THERMISTOR", "VARISTOR"}
    _CONTEXT_RISK_TAGS = {
        "HIGH_VOLTAGE_RAIL",
        "FEEDBACK_DIVIDER",
        "CURRENT_SENSE",
        "TIMING_OR_XTAL",
        "ESD_OR_USB_DATA",
        "THERMISTOR_SENSOR",
    }

    dynamic_occupied = list(top_obstacles)
    proposals: List[FlipCandidateProposal] = []
    bottom_targets.sort(key=lambda t: -(t[2].width * t[2].height))

    for des, fp, rect in bottom_targets:
        comp_obj = comp_by_des.get(des)
        cat = infer_category(
            des,
            comp_obj.description if comp_obj else "",
            fp,
            comp_obj.mpn if comp_obj else "",
        )
        sens = sensitivities.get(des)
        risk_tags = [t for t in (sens.risk_tags if sens else []) if t in _CONTEXT_RISK_TAGS]

        clues: List[str] = []
        if cat in _CONTEXT_SENSITIVE_CATEGORIES:
            clues.append(f"类别={cat}（需 AI 结合整板用途判断其是否承担底面朝向/结构/指示功能）")
        if risk_tags:
            clues.append(f"敏感网络={','.join(risk_tags)}（需 AI 评估翻面是否影响回路/EMC）")
        if comp_obj and comp_obj.nets:
            clues.append(f"连接网络={','.join(comp_obj.nets[:4])}")

        # Always compute true 2D geometric top-side space feasibility first!
        hit = _find_nearest_free_top_spot(
            target_cx=rect.cx,
            target_cy=rect.cy,
            w_mm=max(rect.width, 1.4),
            h_mm=max(rect.height, 1.0),
            board_bounds=board_bounds,
            occupied=dynamic_occupied,
            clearance_mm=clearance_mm,
        )
        if hit is None:
            proposals.append(
                FlipCandidateProposal(
                    designator=des,
                    footprint=fp,
                    current_x_mm=round(rect.cx, 2),
                    current_y_mm=round(rect.cy, 2),
                    width_mm=round(rect.width, 2),
                    height_mm=round(rect.height, 2),
                    space_available=False,
                    review_status="space_blocked",
                    context_clues=clues,
                    note="正面无空闲无干涉落位，建议保持原布局（选「只贴顶层」手焊或双面贴片）",
                )
            )
            continue

        sx, sy, dist = hit
        w = max(rect.width, 1.4)
        h = max(rect.height, 1.0)
        dynamic_occupied.append(Rect2D(sx - w / 2, sy - h / 2, sx + w / 2, sy + h / 2))

        needs_ai_review = bool(cat in _CONTEXT_SENSITIVE_CATEGORIES or risk_tags or dist > 3.0)
        status = "needs_ai_context_review" if needs_ai_review else "auto_clear"
        if status == "auto_clear":
            note = f"几何与电气均清晰：非敏感普通阻容，正面 ({sx:.1f},{sy:.1f})mm 有空位（平移 {dist:.1f}mm），可作为高置信翻面提议"
        else:
            note = (
                f"正面 ({sx:.1f},{sy:.1f})mm 几何有空位（平移 {dist:.1f}mm），"
                f"需 AI 结合整板功能与正反面分工研判是否适合移至正面"
            )
        proposals.append(
            FlipCandidateProposal(
                designator=des,
                footprint=fp,
                current_x_mm=round(rect.cx, 2),
                current_y_mm=round(rect.cy, 2),
                width_mm=round(w, 2),
                height_mm=round(h, 2),
                space_available=True,
                review_status=status,
                suggested_top_x_mm=sx,
                suggested_top_y_mm=sy,
                shift_distance_mm=dist,
                context_clues=clues,
                note=note,
            )
        )

    all_space_ok = all(p.space_available for p in proposals)
    ai_review_cnt = sum(1 for p in proposals if p.review_status == "needs_ai_context_review")
    ok_cnt = sum(1 for p in proposals if p.space_available)

    if all_space_ok and ai_review_cnt == 0:
        summary = (
            f"几何与上下文均清晰：背面全部 {bot_count}/{bot_count} 颗非敏感阻容在正面近邻均有无干涉空位，"
            f"翻回正面可解锁单面经济型（也可不改布局直接选「只贴顶层」）。"
        )
    elif all_space_ok:
        summary = (
            f"正面几何空间充足（{ok_cnt}/{bot_count} 颗均有落位），但其中 {ai_review_cnt} 颗含功能朝向/敏感线索（needs_ai_context_review）；"
            f"请由 AI 先理解整板用途与正反面角色后再决定是建议翻面，还是保持原布局选「只贴顶层」。"
        )
    else:
        summary = (
            f"正面仅能容纳 {ok_cnt}/{bot_count} 颗背面器件；建议保持原布局并直接对比「只贴顶层 / 只贴底层 / 双面全贴」三档报价。"
        )

    return FlipFeasibilityReport(
        source=source,
        board_bounds_mm=board_bounds,
        top_smd_count=top_count,
        bottom_smd_count=bot_count,
        needs_flip=True,
        all_space_available=all_space_ok,
        ai_review_required_count=ai_review_cnt,
        estimated_economic_unlock_cny=economic_unlock_estimate_cny if all_space_ok else 0.0,
        proposals=proposals,
        summary=summary,
    )
