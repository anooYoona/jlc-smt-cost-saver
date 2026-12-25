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


if __name__ == "__main__":
    unittest.main()
