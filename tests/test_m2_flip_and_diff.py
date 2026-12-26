"""Tests for M2a bottom-to-top PCB flip advisor and M2b netlist equivalence diff guard."""

from __future__ import annotations

import unittest

from jlc_smt_saver.cost_engine import evaluate_assembly_side_matrix
from jlc_smt_saver.eda_writeback import diff_netlists
from jlc_smt_saver.models import ComponentRecord
from jlc_smt_saver.optimizer import OptimizationAction
from jlc_smt_saver.pcb_flip import analyze_flip_feasibility


class TestM2FlipAndNetlistGuard(unittest.TestCase):
    def test_flip_respects_bottom_led_orientation_and_flags_ordinary_passive_only(self) -> None:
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
            # Ordinary non-sensitive bottom resistor near free top space -> flippable!
            ComponentRecord(
                designator="R_BOT1",
                footprint="R0603",
                mount_type="smd",
                side="bottom",
                mid_x_mm=12.0,
                mid_y_mm=28.0,
            ),
            # Downward-facing bottom LED -> MUST NOT recommend moving to Top (respect original design!)
            ComponentRecord(
                designator="LED_BOT1",
                footprint="LED0805",
                mount_type="smd",
                side="bottom",
                mid_x_mm=28.0,
                mid_y_mm=12.0,
            ),
        ]
        report = analyze_flip_feasibility(components=comps, clearance_mm=0.6)
        self.assertTrue(report.needs_flip)
        self.assertTrue(report.all_space_available)
        self.assertEqual(report.ai_review_required_count, 1)
        by_des = {p.designator: p for p in report.proposals}
        # Ordinary bottom resistor near open top space -> auto_clear
        self.assertTrue(by_des["R_BOT1"].space_available)
        self.assertEqual(by_des["R_BOT1"].review_status, "auto_clear")
        # Bottom LED -> NOT hard-blocked; geometric top spot is computed AND flagged for AI context review!
        self.assertTrue(by_des["LED_BOT1"].space_available)
        self.assertIsNotNone(by_des["LED_BOT1"].suggested_top_x_mm)
        self.assertEqual(by_des["LED_BOT1"].review_status, "needs_ai_context_review")
        self.assertTrue(any("LED" in clue for clue in by_des["LED_BOT1"].context_clues))

    def test_three_side_assembly_matrix_without_layout_edits(self) -> None:
        comps = [
            ComponentRecord(designator="R1", lcsc_id="C25804", footprint="R0603", mount_type="smd", part_class="basic", side="top"),
            ComponentRecord(designator="LED2", lcsc_id="C2297", footprint="LED0805", mount_type="smd", part_class="basic", side="bottom"),
        ]
        m = evaluate_assembly_side_matrix(comps, qty=5)
        self.assertEqual(m["top_only"]["best_mode"], "economic")
        self.assertEqual(m["top_only"]["best_breakdown"].other_side_manual_count, 1)
        self.assertEqual(m["bottom_only"]["best_mode"], "economic")
        self.assertEqual(m["both"]["best_mode"], "standard")
        self.assertLess(m["top_only"]["best_total"], m["both"]["best_total"])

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
