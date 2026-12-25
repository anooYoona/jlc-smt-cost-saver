"""Domestic JLC SMT pricing and process eligibility rules (configurable & calibratable)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict


@dataclass(frozen=True)
class SmtRuleConfig:
    """Configurable domestic JLC SMT (CNY) rules baseline.

    Note: Baseline values align with public JLC SMT guidelines and are designed
    to be calibrated against live jlc-smt.com checkout quotes in M1.
    """

    rule_version: str = "jlc-cn-baseline-v0.1"
    calibrated: bool = False
    currency: str = "CNY"

    # Economic SMT (经济型)
    economic_setup_fee: float = 50.0
    economic_stencil_fee: float = 0.0
    economic_basic_feeder_fee: float = 0.0
    economic_preferred_feeder_fee: float = 0.0
    economic_extended_feeder_fee: float = 20.0
    economic_smd_joint_fee: float = 0.01
    economic_plugin_joint_fee: float = 0.10
    economic_allow_double_side: bool = False
    economic_min_pitch_mm: float = 0.40

    # Standard SMT (标准型)
    standard_setup_fee_single: float = 150.0
    standard_setup_fee_double: float = 300.0
    standard_stencil_fee_per_side: float = 60.0
    standard_basic_feeder_fee: float = 8.0
    standard_preferred_feeder_fee: float = 8.0
    standard_extended_feeder_fee: float = 8.0
    standard_smd_joint_fee: float = 0.015
    standard_plugin_joint_fee: float = 0.10
    standard_allow_double_side: bool = True
    standard_min_pitch_mm: float = 0.35

    # Private library / full reel option (私有库/整盘)
    private_lib_feeder_fee: float = 5.0

    # Heuristic threshold for suggesting flipping bottom SMD to top
    max_flippable_bottom_parts: int = 5

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json_file(cls, path: str | Path) -> "SmtRuleConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        valid_fields = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        return cls(**valid_fields)


DEFAULT_RULES = SmtRuleConfig()
