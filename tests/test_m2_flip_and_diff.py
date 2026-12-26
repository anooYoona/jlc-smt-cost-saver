"""Tests for M2a bottom-to-top PCB flip advisor and M2b netlist equivalence diff guard."""

from __future__ import annotations

import unittest

from jlc_smt_saver.eda_writeback import diff_netlists
from jlc_smt_saver.models import ComponentRecord
from jlc_smt_saver.optimizer import OptimizationAction
from jlc_smt_saver.pcb_flip import analyze_flip_feasibility


class TestM2FlipAndNetlistGuard(unittest.TestCase):
    def test_flip_finds_free_top_spots_for_minority_bottom_parts(self) -> None:
        comps = [
            ComponentRecord(
                designator="U1",
                footprint="SOIC-8",
                mount_type="smd",
                side="top",
                mid_x_mm=20.0,
                mid_y_mm=20.0,
            ),
            ComponentRecord(
                designator="C1",
                footprint="C0603",
                mount_type="smd",
                side="top",
                mid_x_mm=10.0,
                mid_y_mm=10.0,
            ),
            ComponentRecord(
                designator="R1",
                footprint="R0603",
                mount_type="smd",
                side="top",
                mid_x_mm=30.0,
                mid_y_mm=30.0,
            ),
            # Bottom SMD part directly underneath U1 -> must shift slightly to find free top space!
            ComponentRecord(
                designator="R_BOT1",
                footprint="R0603",
                mount_type="smd",
                side="bottom",
                mid_x_mm=20.0,
                mid_y_mm=20.0,
            ),
            # Bottom SMD part on open area -> can flip right in place (shift ~0)
            ComponentRecord(
                designator="LED_BOT1",
                footprint="LED0805",
                mount_type="smd",
                side="bottom",
                mid_x_mm=12.0,
                mid_y_mm=28.0,
            ),
        ]
        report = analyze_flip_feasibility(components=comps, clearance_mm=0.6)
        self.assertTrue(report.needs_flip)
        self.assertTrue(report.all_flippable)
        by_des = {p.designator: p for p in report.proposals}
        self.assertTrue(by_des["R_BOT1"].flippable)
        self.assertGreater(by_des["R_BOT1"].shift_distance_mm or 0.0, 0.0)
        self.assertTrue(by_des["LED_BOT1"].flippable)
        self.assertEqual(by_des["LED_BOT1"].shift_distance_mm, 0.0)

    def test_netlist_diff_verifies_equivalence_and_catches_broken_wire(self) -> None:
        before = {
            "components": {
                "g1": {
                    "props": {"Designator": "D4", "Supplier Part": "C2905650", "Add into BOM": "yes"},
                    "pinInfoMap": {"1": {"number": "1", "net": "5V"}, "2": {"number": "2", "net": "VBUS"}},
                },
                "g2": {
                    "props": {"Designator": "J1", "Supplier Part": "C431533", "Add into BOM": "yes"},
                    "pinInfoMap": {"1": {"number": "1", "net": "12V"}, "2": {"number": "2", "net": "GND"}},
                },
            }
        }
        after_good = {
            "components": {
                "g1": {
                    "props": {"Designator": "D4", "Supplier Part": "C8598", "Add into BOM": "yes"},
                    "pinInfoMap": {"1": {"number": "1", "net": "5V"}, "2": {"number": "2", "net": "VBUS"}},
                },
                "g2": {
                    "props": {"Designator": "J1", "Supplier Part": "C431533", "Add into BOM": "no"},
                    "pinInfoMap": {"1": {"number": "1", "net": "12V"}, "2": {"number": "2", "net": "GND"}},
                },
            }
        }
        actions = [
            OptimizationAction(
                tier="yellow",
                action_type="replace_basic",
                bom_key="C2905650",
                designators=["D4"],
                original_lcsc="C2905650",
                original_mpn="1N5819W",
                original_footprint="SOD-123",
                original_class="extended",
                original_stock=1000,
                target_lcsc="C8598",
                target_mpn="B5819W SL",
            ),
            OptimizationAction(
                tier="blue",
                action_type="hand_solder_dnp",
                bom_key="C431533",
                designators=["J1"],
                original_lcsc="C431533",
                original_mpn="DC005",
                original_footprint="DC-IN-TH",
                original_class="extended",
                original_stock=1000,
            ),
        ]
        ok_diff = diff_netlists(before, after_good, expected_actions=actions)
        self.assertTrue(ok_diff.equivalent_connectivity)
        self.assertEqual(len(ok_diff.verified_replacements), 1)
        self.assertEqual(ok_diff.verified_dnp_designators, ["J1"])
        self.assertEqual(ok_diff.property_mismatches, [])

        # Break a wire on D4 pin 1 -> must fail equivalence!
        after_broken = {
            "components": {
                "g1": {
                    "props": {"Designator": "D4", "Supplier Part": "C8598", "Add into BOM": "yes"},
                    "pinInfoMap": {"1": {"number": "1", "net": "GND"}, "2": {"number": "2", "net": "VBUS"}},
                },
                "g2": after_good["components"]["g2"],
            }
        }
        bad_diff = diff_netlists(before, after_broken, expected_actions=actions)
        self.assertFalse(bad_diff.equivalent_connectivity)
        self.assertEqual(len(bad_diff.connectivity_diffs), 1)


if __name__ == "__main__":
    unittest.main()
