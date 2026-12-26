"""Tests for JLC SMT checkout-ready Before/After BOM + PnP exporter."""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from jlc_smt_saver.catalog import CatalogEntry, PartCatalog
from jlc_smt_saver.exporter import export_checkout_verification_pack
from jlc_smt_saver.models import ComponentRecord
from jlc_smt_saver.optimizer import build_optimization_plan


class TestCheckoutExporter(unittest.TestCase):
    def test_export_before_and_after_jlc_checkout_files(self) -> None:
        cat = PartCatalog(
            entries={
                "C1588": CatalogEntry(
                    lcsc_id="C1588",
                    part_class="basic",
                    mount_type="smd",
                    category="C",
                    mpn="CL10B102KB8NNNC",
                    package_norm="C0603",
                    value_si=1e-9,
                    voltage_rating_v=50.0,
                    tolerance_pct=10.0,
                    dielectric="X7R",
                    stock_count=2_000_000,
                    unit_price_cny=0.02,
                )
            },
            metadata={"updated_at": "test-snap"},
        )
        comps = [
            ComponentRecord(
                designator="C1",
                lcsc_id="C100040",
                mpn="CC0603KRX7R9BB102",
                value="1nF",
                footprint="C0603",
                mount_type="smd",
                part_class="extended",
                side="top",
                mid_x_mm=12.5,
                mid_y_mm=24.0,
                rotation_deg=90.0,
                voltage_rating_v=50.0,
                tolerance_pct=10.0,
                dielectric="X7R",
                unit_price_cny=0.02,
                stock_count=100000,
            ),
            ComponentRecord(
                designator="J1",
                lcsc_id="C474881",
                mpn="KF301-5.0-2P",
                footprint="CONN-TH_P5.00_KF301-5.0-2P",
                mount_type="plugin",
                part_class="extended",
                side="top",
                mid_x_mm=30.0,
                mid_y_mm=10.0,
                rotation_deg=180.0,
                pin_count=2,
                unit_price_cny=0.5,
                stock_count=50000,
            ),
            ComponentRecord(
                designator="U1",
                lcsc_id="C9900059493",
                mpn="SW3538",
                footprint="QFN-28",
                mount_type="smd",
                part_class="unknown",
                side="top",
                mid_x_mm=40.0,
                mid_y_mm=40.0,
                rotation_deg=0.0,
                pin_count=28,
            ),
        ]
        plan = build_optimization_plan(comps, qty=5, catalog=cat, allow_plugin_dnp=True)

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "verify"
            res = export_checkout_verification_pack(
                components=comps,
                plan=plan,
                catalog=cat,
                output_dir=out,
                tiers={"green", "yellow", "blue"},
                board_label="UnitTestBoard",
            )
            self.assertEqual(res["before_bom_rows"], 3)
            self.assertEqual(res["before_pnp_rows"], 3)
            # J1 moved to Blue DNP -> removed from BOTH after BOM and after PnP
            self.assertEqual(res["after_bom_rows"], 2)
            self.assertEqual(res["after_pnp_rows"], 2)

            with Path(res["after_bom"]).open("r", encoding="utf-8-sig") as f:
                after_bom = list(csv.DictReader(f))
            lcsc_by_des = {r["Designator"]: r["LCSC Part #"] for r in after_bom}
            self.assertEqual(lcsc_by_des["C1"], "C1588")
            self.assertEqual(lcsc_by_des["U1"], "C9900059493")
            self.assertNotIn("J1", lcsc_by_des)

            with Path(res["after_pnp"]).open("r", encoding="utf-8-sig") as f:
                after_pnp = list(csv.DictReader(f))
            pnp_by_des = {r["Designator"]: r for r in after_pnp}
            self.assertEqual(pnp_by_des["C1"]["Rotation"], "90")
            self.assertEqual(pnp_by_des["C1"]["Layer"], "Top")
            self.assertNotIn("J1", pnp_by_des)

            md = Path(res["verify_md"]).read_text(encoding="utf-8")
            self.assertIn("SMT 加工费小计", md)
            self.assertIn("嘉立创官网实际计价回填表", md)


if __name__ == "__main__":
    unittest.main()
