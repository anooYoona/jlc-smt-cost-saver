"""Domestic JLC SMT pricing and process eligibility rules (configurable & calibratable)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict


@dataclass(frozen=True)
class SmtRuleConfig:
    """Configurable domestic JLC SMT (CNY) pricing & process rules.

    Calibrated on 2026-12-26 against official domestic JLC SMT (`jlc-smt.com`)
    checkout PDF quotes across Economic Single-Side, Standard Single-Side, and
    Standard Double-Side (¥0.00 processing-fee error across all 3 modes).
    """

    rule_version: str = "jlc-cn-calibrated-202612"
    calibrated: bool = True
    currency: str = "CNY"

    # Economic SMT (经济型)
    economic_setup_fee: float = 50.0
    economic_stencil_fee: float = 0.0
    economic_basic_feeder_fee: float = 0.0
    economic_preferred_feeder_fee: float = 0.0
    economic_extended_feeder_fee: float = 20.0
    economic_smd_joint_fee: float = 0.01
    economic_plugin_joint_fee: float = 0.10
    economic_packaging_fee: float = 0.0
    economic_allow_double_side: bool = False
    economic_min_pitch_mm: float = 0.40
    economic_leadless_block_pitch_mm: float = 0.40

    # Standard SMT (标准型)
    standard_setup_fee_single: float = 150.0
    standard_setup_fee_double: float = 300.0
    standard_stencil_fee_per_side: float = 50.0
    standard_basic_feeder_fee: float = 8.0
    standard_preferred_feeder_fee: float = 8.0
    standard_extended_feeder_fee: float = 8.0
    standard_smd_joint_fee: float = 0.01
    standard_plugin_joint_fee: float = 0.10
    standard_packaging_fee: float = 3.23
    standard_allow_double_side: bool = True
    standard_min_pitch_mm: float = 0.35

    # Official JLCEDA design + >1 m^2 total PCB area SMD joint discount (0.005 CNY/pad)
    jlceda_large_area_threshold_m2: float = 1.0
    jlceda_large_area_smd_joint_fee: float = 0.005

    # Private library loose-stock feeder fee in Economic mode (verified ¥20/type on Y1 demo PDF;
    # Standard mode caps feeder fee at ¥8/type)
    private_lib_feeder_fee: float = 20.0

    # Heuristic threshold for suggesting flipping bottom SMD to top
    max_flippable_bottom_parts: int = 5

    # Single-source practicality & UX thresholds (synced directly to .eext rules_data.js)
    max_practical_manual_smd: int = 10
    unhand_solderable_max_pitch_mm: float = 0.50
    unhand_solderable_coarse_pitch_mm: float = 0.80
    unhand_solderable_min_pins: int = 28
    unhand_solderable_pkg_regex: str = (
        r"(?:^|[^A-Z0-9])(?:QFN|DFN|BGA|WLCSP|LGA|CSP|WSON|USON|VQFN|UQFN|LQFN|MLP|MLF|ESOP|HSOP|HTSSOP)(?:[^A-Z0-9]|$)"
    )
    unhand_solderable_mod_regex: str = (
        r"(?:WIFIM|ESP32|ESP-?12|ESP-?01|MODULE|MINI-1|WROOM|WROVER)"
    )
    min_action_saving_cny: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json_file(cls, path: str | Path) -> "SmtRuleConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        valid_fields = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        return cls(**valid_fields)


_DEFAULT_RULES_PATH = Path(__file__).resolve().parent / "data" / "rules_cn_calibrated.json"
DEFAULT_RULES = (
    SmtRuleConfig.from_json_file(_DEFAULT_RULES_PATH)
    if _DEFAULT_RULES_PATH.exists()
    else SmtRuleConfig()
)
