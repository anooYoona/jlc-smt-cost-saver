"""Tests for M2a bottom-to-top PCB flip advisor and M2b netlist equivalence diff guard."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jlc_smt_saver.catalog import PartCatalog
from jlc_smt_saver.cost_engine import evaluate_assembly_side_matrix
from jlc_smt_saver.eda_writeback import (
    _build_manual_writeback_actions,
    _resolve_and_clone_target,
    diff_netlists,
)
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

    def test_clone_by_default_never_mutates_source_or_wipes_sibling_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td)
            orig = proj_dir / "E1_Nano.eprj2"
            other = proj_dir / "AnotherBoard.eprj2"
            orig.write_text("ORIGINAL_CONTENT", encoding="utf-8")
            other.write_text("OTHER_CONTENT", encoding="utf-8")

            # 1) No out_project -> creates E1_Nano_smt_opt.eprj2 without touching orig
            _root1, clone1, _art1, cloned1 = _resolve_and_clone_target(orig, output_project_dir=None, allow_in_place=False)
            self.assertTrue(cloned1)
            self.assertEqual(clone1.name, "E1_Nano_smt_opt.eprj2")
            self.assertNotEqual(clone1, orig)
            self.assertTrue(clone1.exists())
            self.assertEqual(orig.read_text(encoding="utf-8"), "ORIGINAL_CONTENT")

            # 2) Second run auto-increments to _v2 so previous backup is preserved
            _root2, clone2, _art2, cloned2 = _resolve_and_clone_target(orig, output_project_dir=None, allow_in_place=False)
            self.assertTrue(cloned2)
            self.assertEqual(clone2.name, "E1_Nano_smt_opt_v2.eprj2")

            # 3) Passing parent folder as out_project MUST NOT delete sibling projects!
            _root3, clone3, _art3, cloned3 = _resolve_and_clone_target(orig, output_project_dir=proj_dir, allow_in_place=False)
            self.assertTrue(cloned3)
            self.assertEqual(clone3.name, "E1_Nano_smt_opt_v3.eprj2")
            self.assertTrue(other.exists())
            self.assertEqual(other.read_text(encoding="utf-8"), "OTHER_CONTENT")

    def test_manual_writeback_actions_allow_safe_and_block_redline_violations(self) -> None:
        cat = PartCatalog.load_default()
        comps = [
            ComponentRecord(
                designator="R2",
                value="10K",
                mpn="0603WAF470JT5E",
                footprint="R0603",
                mount_type="smd",
                pin_nets={"1": "PWM1", "2": "GND"},
            ),
            ComponentRecord(
                designator="C1",
                value="100nF",
                footprint="C0402",
                voltage_rating_v=50.0,
                mount_type="smd",
                pin_nets={"1": "VBUS_RAW", "2": "GND"},
            ),
            ComponentRecord(
                designator="U1",
                mpn="HUSB238_002DD",
                footprint="DFN-10",
                mount_type="smd",
                pin_nets={"1": "VBUS_RAW", "2": "CC1", "3": "GND"},
            ),
            ComponentRecord(
                designator="R_NTC",
                value="10K",
                description="NTC Thermistor 10k",
                footprint="R0603",
                mount_type="smd",
                pin_nets={"1": "NTC1", "2": "GND"},
            ),
        ]
        # Safe conflict resolution R2 -> C25804 + manual DNP U3 -> allowed!
        acts, errs = _build_manual_writeback_actions(
            manual_bindings=[{"designators": ["R2"], "lcsc_id": "C25804", "reason": "gate pulldown"}],
            manual_dnp_designators=["U3"],
            components=comps,
            catalog=cat,
        )
        self.assertEqual(errs, [])
        self.assertEqual(len(acts), 2)
        self.assertEqual(acts[0].target_lcsc, "C25804")
        self.assertEqual(acts[1].action_type, "hand_solder_dnp")

        # Unsafe manual bindings: 20V C1 -> 16V C1525, NTC -> C25804, pseudo C9900059493 -> ALL blocked!
        _acts2, errs2 = _build_manual_writeback_actions(
            manual_bindings=[
                {"designators": ["C1"], "lcsc_id": "C1525"},
                {"designators": ["R_NTC"], "lcsc_id": "C25804"},
                {"designators": ["R2"], "lcsc_id": "C9900059493"},
            ],
            manual_dnp_designators=None,
            components=comps,
            catalog=cat,
        )
        self.assertEqual(len(errs2), 3)


if __name__ == "__main__":
    unittest.main()
