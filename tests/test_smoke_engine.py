"""Core unit tests for JLC SMT Cost Saver (parsers, context redlines, and cost solver)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jlc_smt_saver.context_analyzer import (
    analyze_circuit_context,
    validate_replacement_candidate,
)
from jlc_smt_saver.cost_engine import (
    build_what_if_scenarios,
    choose_optimal_mode,
    evaluate_process_and_cost,
)
from jlc_smt_saver.models import ComponentRecord, ReplacementCandidate
from jlc_smt_saver.parsers import load_board_components


class TestParsersAndContext(unittest.TestCase):
    def test_utf16_bom_pnp_and_netlist_merge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bom_p = root / "BOM.csv"
            pnp_p = root / "PnP.csv"
            net_p = root / "netlist.json"

            bom_content = (
                "No.\tQuantity\tComment\tDesignator\tFootprint\tValue\tManufacturer Part\tSupplier Part\n"
                "1\t2\t10uF 25V\tC1,C2\tC1206\t10uF\tCL31A106KBHNNNE\tC13585\n"
                "2\t1\t10k 1%\tR1\tR0603\t10k\t0603WAF1002T5E\tC25804\n"
                "3\t1\tHDR4\tJ1\tHDR-TH_4P-P2.54-V-M\t\tPZ254V\tC2691448\n"
            )
            bom_p.write_bytes(bom_content.encode("utf-16"))

            pnp_content = (
                "Designator\tFootprint\tMid X\tMid Y\tPins\tLayer\tSMD\n"
                "C1\tC1206\t10mm\t20mm\t2\tT\tYes\n"
                "C2\tC1206\t15mm\t20mm\t2\tT\tYes\n"
                "R1\tR0603\t20mm\t20mm\t2\tT\tYes\n"
                "J1\tHDR-TH_4P-P2.54-V-M\t30mm\t20mm\t4\tT\tYes\n"
            )
            pnp_p.write_bytes(pnp_content.encode("utf-16"))

            net_data = {
                "components": {
                    "g1": {
                        "props": {
                            "Designator": "C1",
                            "Supplier Part": "C13585",
                            "JLCPCB Part Class": "Basic Part",
                            "Voltage Rating": "25V",
                            "Description": "10uF 25V X5R",
                        },
                        "pinInfoMap": {
                            "1": {"number": "1", "name": "1", "net": "VBUS_RAW"},
                            "2": {"number": "2", "name": "2", "net": "GND"},
                        },
                    },
                    "g2": {
                        "props": {
                            "Designator": "R1",
                            "Supplier Part": "C25804",
                            "JLCPCB Part Class": "Extended Part",
                            "Description": "10kΩ ±1%",
                        },
                        "pinInfoMap": {
                            "1": {"number": "1", "name": "1", "net": "BUCK_FB"},
                            "2": {"number": "2", "name": "2", "net": "GND"},
                        },
                    },
                    "g3": {
                        "props": {
                            "Designator": "J1",
                            "Supplier Part": "C2691448",
                            "JLCPCB Part Class": "Extended Part",
                        },
                        "pinInfoMap": {
                            "1": {"number": "1", "name": "1", "net": "CC1"},
                            "2": {"number": "2", "name": "2", "net": "CC2"},
                        },
                    },
                }
            }
            net_p.write_text(json.dumps(net_data), encoding="utf-8")

            comps = load_board_components(bom_p, pnp_p, net_p)
            by_des = {c.designator: c for c in comps}
            self.assertEqual(len(comps), 4)
            self.assertEqual(by_des["C1"].part_class, "basic")
            self.assertEqual(by_des["J1"].mount_type, "plugin")
            self.assertEqual(by_des["R1"].tolerance_pct, 1.0)

            sens = analyze_circuit_context(comps)
            self.assertIn("HIGH_VOLTAGE_RAIL", sens["C1"].risk_tags)
            self.assertGreaterEqual(sens["C1"].min_required_voltage_v or 0, 30.0)
            self.assertTrue(sens["R1"].lock_tolerance)


class TestSafetyRedlines(unittest.TestCase):
    def test_block_high_voltage_capacitor_downgrade(self) -> None:
        comp = ComponentRecord(
            designator="C1",
            lcsc_id="C13585",
            footprint="C1206",
            mount_type="smd",
            part_class="extended",
            voltage_rating_v=25.0,
            dielectric="X7R",
            pin_nets={"1": "VBUS_RAW", "2": "GND"},
        )
        # Add PD marker component on CC1/CC2 so VBUS_RAW resolves to 20V PD rail
        pd_marker = ComponentRecord(
            designator="U1",
            mpn="HUSB238",
            mount_type="smd",
            pin_nets={"1": "CC1", "2": "CC2"},
        )
        sens = analyze_circuit_context([comp, pd_marker])["C1"]

        bad_cand = ReplacementCandidate(
            lcsc_id="C99999",
            footprint="C1206",
            part_class="basic",
            voltage_rating_v=16.0,
            dielectric="X7R",
            stock_count=50000,
        )
        res_bad = validate_replacement_candidate(comp, sens, bad_cand)
        self.assertFalse(res_bad.allowed)
        self.assertEqual(res_bad.tier, "red")

        good_cand = ReplacementCandidate(
            lcsc_id="C88888",
            footprint="C1206",
            part_class="basic",
            voltage_rating_v=50.0,
            dielectric="X7R",
            stock_count=50000,
        )
        res_good = validate_replacement_candidate(comp, sens, good_cand)
        self.assertTrue(res_good.allowed)
        self.assertEqual(res_good.tier, "green")

    def test_block_feedback_tolerance_and_xtal_dielectric_downgrade(self) -> None:
        fb_r = ComponentRecord(
            designator="R7",
            lcsc_id="C11111",
            footprint="R0603",
            mount_type="smd",
            part_class="extended",
            tolerance_pct=1.0,
            pin_nets={"1": "BUCK_FB", "2": "GND"},
        )
        xtal_c = ComponentRecord(
            designator="C4",
            lcsc_id="C22222",
            footprint="C0603",
            mount_type="smd",
            part_class="extended",
            voltage_rating_v=50.0,
            dielectric="C0G/NP0",
            pin_nets={"1": "XTAL_IN", "2": "GND"},
        )
        sens = analyze_circuit_context([fb_r, xtal_c])

        res_r = validate_replacement_candidate(
            fb_r,
            sens["R7"],
            ReplacementCandidate(
                lcsc_id="C33333",
                footprint="R0603",
                part_class="basic",
                tolerance_pct=5.0,
                stock_count=10000,
            ),
        )
        self.assertFalse(res_r.allowed)
        self.assertEqual(res_r.tier, "red")

        res_c = validate_replacement_candidate(
            xtal_c,
            sens["C4"],
            ReplacementCandidate(
                lcsc_id="C44444",
                footprint="C0603",
                part_class="basic",
                voltage_rating_v=50.0,
                dielectric="X7R",
                stock_count=10000,
            ),
        )
        self.assertFalse(res_c.allowed)
        self.assertEqual(res_c.tier, "red")

    def test_block_sot23_pinout_mismatch(self) -> None:
        mos = ComponentRecord(
            designator="Q1",
            lcsc_id="C193019",
            footprint="SOT-23-3",
            mount_type="smd",
            part_class="extended",
            pin_nets={"1": "GATE_DRV", "2": "GND", "3": "LOAD"},
            pin_names={"1": "G", "2": "S", "3": "D"},
        )
        sens = analyze_circuit_context([mos])["Q1"]

        wrong_pinout = ReplacementCandidate(
            lcsc_id="C20917",
            footprint="SOT-23-3",
            part_class="basic",
            stock_count=100000,
            pin_names={"1": "S", "2": "G", "3": "D"},
        )
        res_bad = validate_replacement_candidate(mos, sens, wrong_pinout)
        self.assertFalse(res_bad.allowed)
        self.assertEqual(res_bad.tier, "red")

        right_pinout = ReplacementCandidate(
            lcsc_id="C20917",
            footprint="SOT-23-3",
            part_class="basic",
            stock_count=100000,
            pin_names={"1": "GATE", "2": "SOURCE", "3": "DRAIN"},
        )
        res_ok = validate_replacement_candidate(mos, sens, right_pinout)
        self.assertTrue(res_ok.allowed)
        self.assertEqual(res_ok.tier, "yellow")


class TestCostEngine(unittest.TestCase):
    def test_double_sided_blocks_economic_and_suggests_flip(self) -> None:
        comps = [
            ComponentRecord(designator="R1", lcsc_id="C10001", footprint="R0603", mount_type="smd", part_class="basic", side="top"),
            ComponentRecord(designator="R2", lcsc_id="C10001", footprint="R0603", mount_type="smd", part_class="basic", side="bottom"),
        ]
        econ = evaluate_process_and_cost(comps, qty=5, mode="economic")
        self.assertFalse(econ.eligible)
        self.assertTrue(any(b.code == "DOUBLE_SIDE_SMD" for b in econ.blockers))

        std = evaluate_process_and_cost(comps, qty=5, mode="standard")
        self.assertTrue(std.eligible)
        mode, _ = choose_optimal_mode(econ, std)
        self.assertEqual(mode, "standard")

    def test_extended_count_crossover_economic_vs_standard(self) -> None:
        # 20 irreplacable extended ICs: Economic feeder fee = 400 (+50 eng = 450) vs Standard = 150+60+160 = 370
        comps = [
            ComponentRecord(
                designator=f"U{i}",
                lcsc_id=f"C5000{i}",
                footprint="SOIC-8",
                mount_type="smd",
                part_class="extended",
                side="top",
                pin_count=8,
            )
            for i in range(1, 21)
        ]
        econ = evaluate_process_and_cost(comps, qty=5, mode="economic")
        std = evaluate_process_and_cost(comps, qty=5, mode="standard")
        self.assertTrue(econ.eligible)
        self.assertGreater(econ.total_cost, std.total_cost)
        mode, _ = choose_optimal_mode(econ, std)
        self.assertEqual(mode, "standard")

    def test_what_if_plugin_dnp_and_passive_basic_savings(self) -> None:
        comps = [
            ComponentRecord(designator="C1", lcsc_id="C113803", footprint="C0603", mount_type="smd", part_class="extended", side="top"),
            ComponentRecord(designator="J1", lcsc_id="C474881", footprint="CONN-TH_P5.00", mount_type="plugin", part_class="extended", side="top", pin_count=2),
        ]
        scenarios = build_what_if_scenarios(comps, qty=5)
        by_name = {s.name: s for s in scenarios}
        self.assertGreater(by_name["plugin_dnp"].savings_vs_baseline, 19.0)
        self.assertGreater(
            by_name["plugin_dnp_plus_passive_basic"].savings_vs_baseline,
            by_name["plugin_dnp"].savings_vs_baseline,
        )

    def test_calibrated_processing_fees_match_official_jlc_pdfs_to_the_fen(self) -> None:
        # Exact E1 Mini V1.3Y_K optimized SMD BOM (7 Basic types + 4 Extended types, 5 PCS):
        # Top: 32 parts (69 logical pins + 1 SOT-89-3 thermal tab = 70 physical pads)
        # Bottom: 8 parts (LED2..5 + R12..15 = 16 physical pads; total = 86 pads)
        comps = []
        for i in (1, 2, 3, 4, 6, 8, 9):
            comps.append(ComponentRecord(designator=f"C{i}", lcsc_id="C14663", footprint="C0603", mount_type="smd", part_class="basic", side="top", pin_count=2))
        for i in (5, 7):
            comps.append(ComponentRecord(designator=f"C{i}", lcsc_id="C45783", footprint="C0805", mount_type="smd", part_class="basic", side="top", pin_count=2))
        for i in (10, 11):
            comps.append(ComponentRecord(designator=f"C{i}", lcsc_id="C335982", footprint="CAP-SMD_BD6.3", mount_type="smd", part_class="extended", side="top", pin_count=2))
        for i in (1, 2, 3, 4):
            comps.append(ComponentRecord(designator=f"D{i}", lcsc_id="C8598", footprint="SOD-123", mount_type="smd", part_class="basic", side="top", pin_count=2))
        comps.append(ComponentRecord(designator="LED1", lcsc_id="C94868", footprint="LED_0805", mount_type="smd", part_class="extended", side="top", pin_count=2))
        for i in (2, 3, 4, 5):
            comps.append(ComponentRecord(designator=f"LED{i}", lcsc_id="C94868", footprint="LED_0805", mount_type="smd", part_class="extended", side="bottom", pin_count=2))
        for i in (1, 2, 3, 4):
            comps.append(ComponentRecord(designator=f"Q{i}", lcsc_id="C479060", footprint="SOT-23-3", mount_type="smd", part_class="extended", side="top", pin_count=3))
        for i in (1, 3, 5, 7):
            comps.append(ComponentRecord(designator=f"R{i}", lcsc_id="C23182", footprint="R0603", mount_type="smd", part_class="basic", side="top", pin_count=2))
        for i in (2, 4, 6, 8, 11):
            comps.append(ComponentRecord(designator=f"R{i}", lcsc_id="C25804", footprint="R0603", mount_type="smd", part_class="basic", side="top", pin_count=2))
        comps.append(ComponentRecord(designator="R9", lcsc_id="C21190", footprint="R0603", mount_type="smd", part_class="basic", side="top", pin_count=2))
        for i in (12, 13, 14, 15):
            comps.append(ComponentRecord(designator=f"R{i}", lcsc_id="C21190", footprint="R0603", mount_type="smd", part_class="basic", side="bottom", pin_count=2))
        comps.append(ComponentRecord(designator="R10", lcsc_id="C4216", footprint="R0603", mount_type="smd", part_class="basic", side="top", pin_count=2))
        # U1 SOT-89-3 has 3 schematic pins + 1 physical thermal tab pad = 4 pads!
        comps.append(ComponentRecord(designator="U1", lcsc_id="C236721", footprint="SOT-89-3_L4.5-W2.5", mount_type="smd", part_class="extended", side="top", pin_count=3))

        # 1) Top-Only Economic (official PDF processing fee = 50 + 0 + 80 + 3.50 = ¥133.50)
        top_eco = evaluate_process_and_cost(comps, qty=5, mode="economic", assembly_side="top_only")
        self.assertEqual(top_eco.total_smd_joints, 70)
        self.assertEqual(top_eco.joint_cost, 3.50)
        self.assertEqual(top_eco.extended_feeder_fee, 80.00)
        self.assertEqual(top_eco.processing_fee, 133.50)

        # 2) Top-Only Standard (official PDF processing fee = 150 + 50 + 88 + 3.50 + 3.23 = ¥294.73)
        top_std = evaluate_process_and_cost(comps, qty=5, mode="standard", assembly_side="top_only")
        self.assertEqual(top_std.stencil_fee, 50.00)
        self.assertEqual(top_std.packaging_fee, 3.23)
        self.assertEqual(top_std.joint_cost, 3.50)
        self.assertEqual(top_std.processing_fee, 294.73)

        # 3) Double-Side Standard (official PDF processing fee = 300 + 100 + 88 + 4.30 + 3.23 = ¥495.53)
        both_std = evaluate_process_and_cost(comps, qty=5, mode="standard", assembly_side="both")
        self.assertEqual(both_std.total_smd_joints, 86)
        self.assertEqual(both_std.stencil_fee, 100.00)
        self.assertEqual(both_std.joint_cost, 4.30)
        self.assertEqual(both_std.processing_fee, 495.53)

    def test_jlceda_large_area_smd_joint_discount_rule(self) -> None:
        from jlc_smt_saver.rules import SmtRuleConfig
        rules_json = Path(__file__).resolve().parents[1] / "src" / "jlc_smt_saver" / "data" / "rules_cn_calibrated.json"
        rules = SmtRuleConfig.from_json_file(rules_json)
        self.assertTrue(rules.calibrated)
        self.assertEqual(rules.standard_stencil_fee_per_side, 50.0)

        comps = [
            ComponentRecord(designator="R1", lcsc_id="C25804", footprint="R0603", mount_type="smd", part_class="basic", side="top", pin_count=2),
        ]
        # 100 cm^2 * 5 pcs = 0.05 m^2 <= 1.0 m^2 -> regular 0.01/pad
        small = evaluate_process_and_cost(comps, qty=5, mode="economic", rules=rules, board_area_cm2=100.0, is_jlceda_design=True)
        self.assertFalse(small.large_area_joint_discount_applied)
        self.assertEqual(small.smd_joint_unit_fee, 0.01)

        # 100 cm^2 * 101 pcs = 1.01 m^2 > 1.0 m^2 AND JLCEDA design -> half-price 0.005/pad!
        large_eda = evaluate_process_and_cost(comps, qty=101, mode="economic", rules=rules, board_area_cm2=100.0, is_jlceda_design=True)
        self.assertTrue(large_eda.large_area_joint_discount_applied)
        self.assertEqual(large_eda.smd_joint_unit_fee, 0.005)
        self.assertEqual(large_eda.joint_cost, round(2 * 101 * 0.005, 2))

        # Same >1 m^2 area but NOT JLCEDA design -> stays 0.01/pad!
        large_other = evaluate_process_and_cost(comps, qty=101, mode="economic", rules=rules, board_area_cm2=100.0, is_jlceda_design=False)
        self.assertFalse(large_other.large_area_joint_discount_applied)
        self.assertEqual(large_other.smd_joint_unit_fee, 0.01)

    def test_cli_enforces_minimum_qty_two(self) -> None:
        import contextlib
        import io
        from jlc_smt_saver.cli import build_parser

        parser = build_parser()
        # qty=2 is allowed (minimum JLC domestic SMT assembly quantity)
        ns = parser.parse_args(["optimize", "--bom", "dummy.csv", "--qty", "2"])
        self.assertEqual(ns.qty, 2)

        # qty=1 or qty=0 must be rejected cleanly by argparse
        for bad in ("1", "0", "-5"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as ctx:
                parser.parse_args(["optimize", "--bom", "dummy.csv", "--qty", bad])
            self.assertNotEqual(ctx.exception.code, 0)

    def test_fine_pitch_boundaries_and_soic16_hand_solderability(self) -> None:
        from jlc_smt_saver.cost_engine import is_unhand_solderable

        # 1) Leaded QFP-48 at 0.40mm pitch -> allowed in Economic (0.40 >= 0.40)
        qfp40 = [ComponentRecord(designator="U1", lcsc_id="C1", footprint="LQFP-48_L7.0-W7.0-P0.40", mount_type="smd", part_class="extended", side="top", pin_count=48)]
        self.assertTrue(evaluate_process_and_cost(qfp40, qty=5, mode="economic").eligible)

        # 2) Leadless QFN-56 at 0.40mm pitch (RP2040) -> blocked in Economic, cleanly supported in Standard (0 warnings)
        qfn40 = [ComponentRecord(designator="U1", lcsc_id="C2040", footprint="QFN-56_L7.0-W7.0-P0.40-BL-EP", mount_type="smd", part_class="extended", side="top", pin_count=56)]
        self.assertFalse(evaluate_process_and_cost(qfn40, qty=5, mode="economic").eligible)
        std_qfn40 = evaluate_process_and_cost(qfn40, qty=5, mode="standard")
        self.assertTrue(std_qfn40.eligible)
        self.assertFalse(any(w.code == "FINE_PITCH" for w in std_qfn40.warnings))

        # 3) 0.35mm IC -> blocked in Economic, cleanly supported in Standard (0.35 >= 0.35, 0 FINE_PITCH warnings!)
        ic35 = [ComponentRecord(designator="U1", lcsc_id="C2", footprint="TQFP-64_P0.35", mount_type="smd", part_class="extended", side="top", pin_count=64)]
        self.assertFalse(evaluate_process_and_cost(ic35, qty=5, mode="economic").eligible)
        std_35 = evaluate_process_and_cost(ic35, qty=5, mode="standard")
        self.assertFalse(any(w.code == "FINE_PITCH" for w in std_35.warnings))

        # 4) 0.30mm IC -> blocked in Economic AND warns in Standard (< 0.35mm)
        ic30 = [ComponentRecord(designator="U1", lcsc_id="C3", footprint="QFN-24_P0.30", mount_type="smd", part_class="extended", side="top", pin_count=24)]
        self.assertFalse(evaluate_process_and_cost(ic30, qty=5, mode="economic").eligible)
        std_30 = evaluate_process_and_cost(ic30, qty=5, mode="standard")
        self.assertTrue(any(w.code == "FINE_PITCH" for w in std_30.warnings))

        # 5) SOIC-16 1.27mm coarse pitch is hand-solderable; QFN/ESP32/0201 are NOT
        soic16 = ComponentRecord(designator="U4", footprint="SOIC-16_L9.9-W3.9-P1.27", mount_type="smd", pin_count=16)
        self.assertFalse(is_unhand_solderable(soic16))
        self.assertTrue(is_unhand_solderable(qfn40[0]))
        self.assertTrue(is_unhand_solderable(ComponentRecord(designator="R2", footprint="R0201", mount_type="smd", pin_count=2)))


if __name__ == "__main__":
    unittest.main()
