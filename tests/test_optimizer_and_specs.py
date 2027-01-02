"""M1 tests for value/package normalizers, 4-tier optimizer, LED polarity guard, and qty crossover."""

from __future__ import annotations

import unittest

from jlc_smt_saver.catalog import CatalogEntry, PartCatalog
from jlc_smt_saver.models import ComponentRecord
from jlc_smt_saver.optimizer import build_optimization_plan
from jlc_smt_saver.specs import (
    normalize_package,
    parse_capacitance_farads,
    parse_resistance_ohms,
    values_match,
)


class TestSpecsNormalizer(unittest.TestCase):
    def test_resistance_parsing(self) -> None:
        self.assertTrue(values_match(parse_resistance_ohms("10kΩ"), 10000.0))
        self.assertTrue(values_match(parse_resistance_ohms("4k7"), 4700.0))
        self.assertTrue(values_match(parse_resistance_ohms("4.7kΩ"), 4700.0))
        self.assertTrue(values_match(parse_resistance_ohms("5.1kΩ 50V RMC06035.1K1%N"), 5100.0))
        self.assertTrue(values_match(parse_resistance_ohms("0Ω"), 0.0))
        self.assertTrue(values_match(parse_resistance_ohms("20mΩ"), 0.02))
        self.assertTrue(values_match(parse_resistance_ohms("1MΩ"), 1_000_000.0))
        self.assertFalse(values_match(parse_resistance_ohms("20mΩ"), parse_resistance_ohms("20MΩ")))

    def test_default_snapshot_loaded_and_sanitized(self) -> None:
        cat = PartCatalog.load_default()
        self.assertGreaterEqual(len(cat.entries), 90)
        ao3401 = cat.get("C15127")
        self.assertIsNotNone(ao3401)
        self.assertEqual(ao3401.voltage_rating_v, 30.0)
        r5k1 = cat.get("C269716")
        self.assertIsNotNone(r5k1)
        self.assertTrue(values_match(r5k1.value_si, 5100.0))

    def test_capacitance_parsing(self) -> None:
        self.assertTrue(
            values_match(parse_capacitance_farads("100nF"), parse_capacitance_farads("0.1uF"))
        )
        self.assertTrue(
            values_match(parse_capacitance_farads("1000pF"), parse_capacitance_farads("1nF"))
        )
        self.assertTrue(values_match(parse_capacitance_farads("22uF"), 22e-6))

    def test_package_normalization(self) -> None:
        self.assertEqual(normalize_package("C0603", "C"), "C0603")
        self.assertEqual(normalize_package("0603", "C"), "C0603")
        self.assertEqual(normalize_package("SOD-123_L2.7-W1.6-LS3.7-RD-1", "D"), "SOD-123")
        self.assertEqual(normalize_package("SOT-23-3_L3.0-W1.7-P0.95-LS2.9-BR", "Q"), "SOT-23-3")
        self.assertEqual(normalize_package("LED-SMD_L1.6-W0.8-R-RD", "LED"), "LED-0603")
        self.assertEqual(normalize_package("LED0603-RD", "LED"), "LED-0603")


class TestFourTierOptimizer(unittest.TestCase):
    def _sample_catalog(self) -> PartCatalog:
        entries = {
            # Safe 50V 100nF Basic cap
            "C14663": CatalogEntry(
                lcsc_id="C14663",
                part_class="basic",
                mount_type="smd",
                category="C",
                mpn="CC0603KRX7R9BB104",
                package_norm="C0603",
                value_si=100e-9,
                voltage_rating_v=50.0,
                tolerance_pct=10.0,
                dielectric="X7R",
                stock_count=30_000_000,
                unit_price_cny=0.02,
            ),
            # Low-voltage 16V 100nF Basic cap (trap for 20V rail!)
            "C1591": CatalogEntry(
                lcsc_id="C1591",
                part_class="basic",
                mount_type="smd",
                category="C",
                mpn="CL10B104KO8NNNC",
                package_norm="C0603",
                value_si=100e-9,
                voltage_rating_v=16.0,
                tolerance_pct=10.0,
                dielectric="X7R",
                stock_count=20_000_000,
                unit_price_cny=0.01,
            ),
            # 100k 1% Basic resistor
            "C25803": CatalogEntry(
                lcsc_id="C25803",
                part_class="basic",
                mount_type="smd",
                category="R",
                mpn="0603WAF1003T5E",
                package_norm="R0603",
                value_si=100_000.0,
                voltage_rating_v=75.0,
                tolerance_pct=1.0,
                stock_count=15_000_000,
                unit_price_cny=0.015,
            ),
            # 100k 5% Basic resistor (trap for BUCK_FB 1% net!)
            "C999999": CatalogEntry(
                lcsc_id="C999999",
                part_class="basic",
                mount_type="smd",
                category="R",
                mpn="FAKE_5PCT_100K",
                package_norm="R0603",
                value_si=100_000.0,
                voltage_rating_v=75.0,
                tolerance_pct=5.0,
                stock_count=10_000_000,
                unit_price_cny=0.005,
            ),
            # Basic Green LED with Pin 1=A, Pin 2=K (opposite of 19-217/GHC which has Pin 1=C, Pin 2=A!)
            "C2290": CatalogEntry(
                lcsc_id="C2290",
                part_class="basic",
                mount_type="smd",
                category="LED",
                mpn="KT-0603G",
                package_norm="LED-0603",
                stock_count=5_000_000,
                unit_price_cny=0.05,
                active_family="LED-GREEN",
                pin_names={"1": "A", "2": "K"},
            ),
            # Basic B5819W diode with Pin 1=K, Pin 2=A
            "C8598": CatalogEntry(
                lcsc_id="C8598",
                part_class="basic",
                mount_type="smd",
                category="D",
                mpn="B5819W",
                package_norm="SOD-123",
                voltage_rating_v=40.0,
                stock_count=8_000_000,
                unit_price_cny=0.12,
                active_family="B5819W",
                pin_names={"1": "K", "2": "A"},
            ),
        }
        return PartCatalog(entries=entries, metadata={"updated_at": "test-fixture"})

    def test_reversed_led_polarity_is_blocked_red(self) -> None:
        led_reversed = ComponentRecord(
            designator="LED2",
            lcsc_id="C72043",
            mpn="19-217/GHC-YR1S2/3T",
            comment="GREEN LED",
            footprint="LED0603-RD",
            mount_type="smd",
            part_class="extended",
            pin_nets={"1": "NET_STDBY", "2": "NET_STDBY_R"},
            pin_names={"1": "C", "2": "A"},
        )
        plan = build_optimization_plan([led_reversed], qty=5, catalog=self._sample_catalog())
        reds = plan.actions_by_tier("red")
        self.assertEqual(len(reds), 1)
        self.assertEqual(reds[0].original_lcsc, "C72043")
        self.assertTrue(
            any("引脚/极性冲突" in v for rej in reds[0].rejected_candidates for v in rej.violations)
        )

    def test_100v_cap_on_20v_rail_selects_50v_yellow_and_blocks_16v(self) -> None:
        cap_vbus = ComponentRecord(
            designator="C7",
            lcsc_id="C113803",
            mpn="CC0603KRX7R0BB104",
            value="100nF",
            footprint="C0603",
            mount_type="smd",
            part_class="extended",
            voltage_rating_v=100.0,
            tolerance_pct=10.0,
            dielectric="X7R",
            pin_nets={"1": "VBUS_RAW", "2": "GND"},
        )
        pd_ic = ComponentRecord(
            designator="U2",
            lcsc_id="C7471904",
            mpn="HUSB238",
            footprint="DFN-10",
            mount_type="smd",
            part_class="extended",
            pin_nets={"1": "CC1", "2": "CC2"},
        )
        plan = build_optimization_plan([cap_vbus, pd_ic], qty=5, catalog=self._sample_catalog())
        yellows = plan.actions_by_tier("yellow")
        self.assertEqual(len(yellows), 1)
        self.assertEqual(yellows[0].target_lcsc, "C14663")
        self.assertTrue(
            any(rej.lcsc_id == "C1591" for rej in yellows[0].rejected_candidates)
        )

    def test_precision_fb_resistor_picks_1pct_green_and_rejects_5pct(self) -> None:
        r_fb = ComponentRecord(
            designator="R11",
            lcsc_id="C2906980",
            mpn="FRC0603F1003TS",
            value="100kΩ",
            footprint="R0603",
            mount_type="smd",
            part_class="extended",
            voltage_rating_v=75.0,
            tolerance_pct=1.0,
            pin_nets={"1": "BUCK_FB", "2": "GND"},
        )
        plan = build_optimization_plan([r_fb], qty=5, catalog=self._sample_catalog())
        greens = plan.actions_by_tier("green")
        self.assertEqual(len(greens), 1)
        self.assertEqual(greens[0].target_lcsc, "C25803")
        self.assertTrue(
            any(rej.lcsc_id == "C999999" for rej in greens[0].rejected_candidates)
        )

    def test_high_qty_flips_uneconomical_replacement(self) -> None:
        # Original extended part costs ¥0.01; Basic candidate costs ¥0.12 (delta +¥0.11/pc)
        # At qty=5 (1 pc/board): delta = +¥0.55 vs ¥20 feeder fee -> net save +¥19.45 (replace!)
        # At qty=500 (1 pc/board): delta = +¥55.00 vs ¥20 feeder fee -> net save -¥35.00 (do NOT replace!)
        diode = ComponentRecord(
            designator="D3",
            lcsc_id="C393519",
            mpn="B5819W",
            footprint="SOD-123_L2.7-W1.6-LS3.7-RD-1",
            mount_type="smd",
            part_class="extended",
            voltage_rating_v=40.0,
            unit_price_cny=0.01,
            stock_count=50000,
            pin_nets={"1": "NET1", "2": "NET2"},
            pin_names={"1": "K", "2": "A"},
        )
        cat = self._sample_catalog()
        plan_5 = build_optimization_plan([diode], qty=5, catalog=cat)
        self.assertEqual(len(plan_5.actions_by_tier("yellow")), 1)

        plan_500 = build_optimization_plan([diode], qty=500, catalog=cat)
        self.assertEqual(len(plan_500.actions_by_tier("yellow")), 0)
        keeps = plan_500.actions_by_tier("keep")
        self.assertEqual(len(keeps), 1)
        self.assertTrue(
            any("不划算" in v for rej in keeps[0].rejected_candidates for v in rej.violations)
        )

    def test_ntc_thermistor_not_replaced_by_fixed_resistor(self) -> None:
        ntc = ComponentRecord(
            designator="R2",
            lcsc_id="C316397",
            mpn="SDNT1608X103F3380FTF",
            value="10kΩ",
            footprint="R0603_1",
            mount_type="smd",
            part_class="extended",
            description="10kΩ ±1% NTC Thermistor 0603",
            pin_nets={"1": "GND", "2": "NTC1"},
        )
        cat = PartCatalog.load_default()
        plan = build_optimization_plan([ntc], qty=5, catalog=cat)
        self.assertEqual(len(plan.actions_by_tier("green")), 0)
        self.assertEqual(len(plan.actions_by_tier("yellow")), 0)

    def test_unknown_vin_35v_cap_blocks_25v_downgrade(self) -> None:
        cap = ComponentRecord(
            designator="C4",
            lcsc_id="C6119901",
            mpn="CGA0805X5R226M350MT",
            value="22uF",
            footprint="C0805",
            mount_type="smd",
            part_class="extended",
            voltage_rating_v=35.0,
            dielectric="X5R",
            pin_nets={"1": "GND", "2": "VIN"},
        )
        cat = PartCatalog.load_default()
        plan = build_optimization_plan([cap], qty=5, catalog=cat)
        self.assertEqual(len(plan.actions_by_tier("green")), 0)
        self.assertEqual(len(plan.actions_by_tier("yellow")), 0)
        reds = plan.actions_by_tier("red")
        self.assertEqual(len(reds), 1)
        self.assertTrue(any(rej.lcsc_id == "C45783" for rej in reds[0].rejected_candidates))

    def test_pseudo_c99_lcsc_flagged_red(self) -> None:
        ic = ComponentRecord(
            designator="U2",
            lcsc_id="C9900059493",
            mpn="SW3538",
            footprint="QFN-28_L4.0-W4.0-P0.40-TL",
            mount_type="smd",
            part_class="unknown",
        )
        plan = build_optimization_plan([ic], qty=5, catalog=self._sample_catalog())
        reds = plan.actions_by_tier("red")
        self.assertEqual(len(reds), 1)
        self.assertTrue(any("伪 C 编号" in r for r in reds[0].reasons))

    def test_missing_lcsc_auto_binds_basic_part_and_catches_value_mpn_conflict(self) -> None:
        cat = PartCatalog.load_default()
        # 1. Clean missing-LCSC 100nF C0603 -> auto-binds to Basic C14663 under Yellow!
        c_missing = ComponentRecord(
            designator="C1",
            lcsc_id="",
            mpn="100nF",
            value="100nF",
            footprint="C0603",
            mount_type="smd",
            part_class="unknown",
            pin_nets={"1": "+3V3", "2": "GND"},
        )
        # 2. Copy-paste bug: Value='10K' with leftover MPN='0603WAF470JT5E' (47Ω) -> RED conflict alert!
        r_conflict = ComponentRecord(
            designator="R2",
            lcsc_id="",
            mpn="0603WAF470JT5E",
            value="10K",
            footprint="R0603",
            mount_type="smd",
            part_class="unknown",
            pin_nets={"1": "GATE", "2": "GND"},
        )
        plan = build_optimization_plan([c_missing, r_conflict], qty=5, catalog=cat)
        yellows = plan.actions_by_tier("yellow")
        self.assertEqual(len(yellows), 1)
        self.assertEqual(yellows[0].action_type, "bind_basic")
        self.assertEqual(yellows[0].target_lcsc, "C14663")

        reds = plan.actions_by_tier("red")
        self.assertEqual(len(reds), 1)
        self.assertEqual(reds[0].designators, ["R2"])
        self.assertTrue(any("参数冲突拦截" in r for r in reds[0].reasons))
        self.assertTrue(any("C25804" in r for r in reds[0].reasons))

    def test_template_placeholders_do_not_merge_distinct_values_and_strip_stale_basic(self) -> None:
        import json
        import tempfile
        from pathlib import Path
        from jlc_smt_saver.parsers import load_board_components

        netlist = {
            "components": {
                "g1": {
                    "props": {
                        "Designator": "R9",
                        "Value": "1K",
                        "Name": "={Value}",
                        "Footprint": "R0603",
                        "Supplier Part": "",
                    },
                    "pinInfoMap": {"1": {"number": "1", "net": "+3V3"}, "2": {"number": "2", "net": "N1"}},
                },
                "g2": {
                    "props": {
                        "Designator": "R10",
                        "Value": "33K",
                        "Name": "={Value}",
                        "Footprint": "R0603",
                        "Supplier Part": "",
                    },
                    "pinInfoMap": {"1": {"number": "1", "net": "ADC_1"}, "2": {"number": "2", "net": "GND"}},
                },
                "g3": {
                    "props": {
                        "Designator": "R2",
                        "Value": "10K",
                        "Manufacturer Part": "0603WAF470JT5E",
                        "Footprint": "R0603",
                        "Supplier Part": "",
                        "JLCPCB Part Class": "Basic Part",
                    },
                    "pinInfoMap": {"1": {"number": "1", "net": "GATE"}, "2": {"number": "2", "net": "GND"}},
                },
            }
        }
        with tempfile.TemporaryDirectory() as td:
            nf = Path(td) / "netlist.json"
            nf.write_text(json.dumps(netlist), encoding="utf-8")
            comps = load_board_components(netlist_path=nf)

        by_des = {c.designator: c for c in comps}
        self.assertEqual(by_des["R9"].mpn, "")
        self.assertEqual(by_des["R10"].mpn, "")
        self.assertNotEqual(by_des["R9"].bom_key, by_des["R10"].bom_key)
        # Copy-pasted Basic Part class without LCSC ID MUST be normalized to unknown
        self.assertEqual(by_des["R2"].part_class, "unknown")

        cat = PartCatalog.load_default()
        plan = build_optimization_plan(comps, qty=5, catalog=cat)
        yellows = {tuple(a.designators): a.target_lcsc for a in plan.actions_by_tier("yellow")}
        self.assertEqual(yellows.get(("R9",)), "C21190")
        self.assertEqual(yellows.get(("R10",)), "C4216")

    def test_missing_lcsc_led_flags_opposite_polarity_candidates(self) -> None:
        cat = PartCatalog.load_default()
        led = ComponentRecord(
            designator="LED1",
            lcsc_id="",
            comment="LED_0805-R",
            footprint="LED_0805",
            mount_type="smd",
            part_class="unknown",
            pin_names={"1": "C", "2": "A"},
            pin_nets={"1": "GND", "2": "N1"},
        )
        plan = build_optimization_plan([led], qty=5, catalog=cat)
        reds = plan.actions_by_tier("red")
        self.assertEqual(len(reds), 1)
        self.assertTrue(any("极性相反" in r for r in reds[0].reasons))

    def test_standard_mode_missing_lcsc_passive_bind_basic(self) -> None:
        """Regression test: Standard-only board (0.40mm QFN) + NO_LCSC passive must bind cleanly without AttributeError."""
        cat = PartCatalog.load_default()
        qfn = ComponentRecord(
            designator="U2",
            lcsc_id="C2040",
            mpn="RP2040",
            footprint="QFN-56_L7.0-W7.0-P0.40-BL-EP",
            mount_type="smd",
            part_class="extended",
            pin_count=56,
            pin_nets={"1": "+3V3", "2": "GND"},
        )
        cap_missing = ComponentRecord(
            designator="C1",
            lcsc_id="",
            value="100nF",
            footprint="C0603",
            mount_type="smd",
            part_class="unknown",
            pin_nets={"1": "+3V3", "2": "GND"},
        )
        plan = build_optimization_plan([qfn, cap_missing], qty=5, catalog=cat)
        self.assertEqual(plan.baseline_best_mode, "standard")
        yellows = plan.actions_by_tier("yellow")
        self.assertEqual(len(yellows), 1)
        self.assertEqual(yellows[0].target_lcsc, "C14663")
        self.assertTrue(any("标准型按总料种收" in r for r in yellows[0].reasons))


if __name__ == "__main__":
    unittest.main()
