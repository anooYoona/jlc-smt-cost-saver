"""Core data structures for JLC SMT Cost Saver."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ComponentRecord:
    """Unified component record merged from BOM, PnP, and EasyEDA netlist.json."""

    designator: str
    lcsc_id: str = ""
    mpn: str = ""
    comment: str = ""
    value: str = ""
    footprint: str = ""
    mount_type: str = "unknown"  # "smd" | "plugin" | "unknown"
    part_class: str = "unknown"  # "basic" | "extended" | "preferred" | "unknown"
    side: str = "top"  # "top" | "bottom" | "unknown"
    pin_count: int = 2
    mid_x_mm: Optional[float] = None
    mid_y_mm: Optional[float] = None
    rotation_deg: float = 0.0
    unit_price_cny: Optional[float] = None
    stock_count: Optional[int] = None
    add_into_bom: bool = True
    convert_to_pcb: bool = True
    description: str = ""
    voltage_rating_v: Optional[float] = None
    tolerance_pct: Optional[float] = None
    dielectric: str = ""
    pin_nets: Dict[str, str] = field(default_factory=dict)
    pin_names: Dict[str, str] = field(default_factory=dict)
    raw_props: Dict[str, Any] = field(default_factory=dict)

    @property
    def nets(self) -> List[str]:
        return sorted({n for n in self.pin_nets.values() if n})

    @property
    def bom_key(self) -> str:
        """Stable grouping key for unique feeder slot counting."""
        if self.lcsc_id:
            return self.lcsc_id.upper()
        return f"NO_LCSC::{self.value or self.comment}::{self.mpn}::{self.footprint}"

    @property
    def is_passive_smd(self) -> bool:
        if self.mount_type != "smd":
            return False
        prefix = "".join(ch for ch in self.designator if ch.isalpha()).upper()
        return prefix in {"R", "C", "L", "FB"}


@dataclass
class NetSensitivity:
    """Electrical context & safety lock inferred deterministically from schematic nets."""

    designator: str
    risk_tags: List[str] = field(default_factory=list)
    inferred_rail_voltage_v: Optional[float] = None
    min_required_voltage_v: Optional[float] = None
    lock_tolerance: bool = False
    lock_dielectric: bool = False
    lock_pinout: bool = False
    reasons: List[str] = field(default_factory=list)

    @property
    def is_protected(self) -> bool:
        return bool(
            any(
                tag in self.risk_tags
                for tag in (
                    "HIGH_VOLTAGE_RAIL",
                    "FEEDBACK_DIVIDER",
                    "CURRENT_SENSE",
                    "TIMING_OR_XTAL",
                    "PD_OR_PROTOCOL_SET",
                    "ESD_OR_USB_DATA",
                    "THERMISTOR_SENSOR",
                    "MISSING_LCSC",
                )
            )
        )


@dataclass
class ReplacementCandidate:
    """Candidate part proposed for replacing a component."""

    lcsc_id: str
    mpn: str = ""
    footprint: str = ""
    part_class: str = "basic"
    mount_type: str = "smd"
    voltage_rating_v: Optional[float] = None
    tolerance_pct: Optional[float] = None
    dielectric: str = ""
    unit_price_cny: Optional[float] = None
    stock_count: Optional[int] = None
    pin_names: Dict[str, str] = field(default_factory=dict)


@dataclass
class SafetyCheckResult:
    """Result of validating a replacement candidate against electrical & pinout redlines."""

    allowed: bool
    tier: str  # "green" | "yellow" | "red"
    violations: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


@dataclass
class ProcessIssue:
    """Process eligibility blocker or warning."""

    code: str
    severity: str  # "blocker" | "warning" | "info"
    designators: List[str]
    message: str
    recommendation: str


@dataclass
class CostBreakdown:
    """Detailed JLC SMT cost breakdown for a single process mode and board quantity."""

    mode: str  # "economic" | "standard"
    eligible: bool
    qty: int
    setup_fee: float
    stencil_fee: float
    basic_feeder_fee: float
    extended_feeder_fee: float
    component_cost: float
    joint_cost: float
    plugin_cost: float
    total_cost: float
    basic_types: int
    extended_types: int
    unknown_types: int
    plugin_types: int
    smd_top_count: int
    smd_bottom_count: int
    total_smd_joints: int
    total_plugin_joints: int
    packaging_fee: float = 0.0
    smd_joint_unit_fee: float = 0.01
    large_area_joint_discount_applied: bool = False
    assembly_side: str = "both"  # "top_only" | "bottom_only" | "both"
    other_side_manual_count: int = 0
    other_side_manual_designators: List[str] = field(default_factory=list)
    blockers: List[ProcessIssue] = field(default_factory=list)
    warnings: List[ProcessIssue] = field(default_factory=list)

    @property
    def processing_fee(self) -> float:
        """SMT processing & assembly fee excluding component body cost (matches JLC checkout split)."""
        return round(
            self.setup_fee
            + self.stencil_fee
            + self.basic_feeder_fee
            + self.extended_feeder_fee
            + self.joint_cost
            + self.plugin_cost
            + self.packaging_fee,
            2,
        )


@dataclass
class OptimizationScenario:
    """Cost comparison under a specific assumption (e.g. baseline vs plugin DNP)."""

    name: str
    description: str
    economic: CostBreakdown
    standard: CostBreakdown
    recommended_mode: str
    recommended_total: float
    savings_vs_baseline: float = 0.0
