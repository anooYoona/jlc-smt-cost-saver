"""Tests for M4 EasyEDA Pro `.eext` extension manifest, entry exports, archive integrity & JS/Python pricing parity."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from jlc_smt_saver.cost_engine import evaluate_process_and_cost
from jlc_smt_saver.models import ComponentRecord

EXT_ROOT = Path(__file__).resolve().parents[1] / "extension"
JSC_BIN = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
sys.path.insert(0, str(EXT_ROOT))
import build_eext  # type: ignore


class TestM4EextPackage(unittest.TestCase):
    def test_build_and_validate_eext_archive(self) -> None:
        manifest = build_eext.validate_manifest()
        self.assertEqual(manifest["name"], "jlc-smt-cost-saver")
        self.assertEqual(len(manifest["uuid"]), 32)
        self.assertIn("sch", manifest["headerMenus"])
        self.assertIn("pcb", manifest["headerMenus"])

        with tempfile.TemporaryDirectory(prefix="jlc_smt_eext_test_") as td:
            out_path = build_eext.build_eext(dist_dir=Path(td))
            self.assertTrue(out_path.exists())
            self.assertGreater(out_path.stat().st_size, 10_000)

            with zipfile.ZipFile(out_path, "r") as zf:
                names = set(zf.namelist())
                for required in (
                    "extension.json",
                    "dist/index.js",
                    "iframe/panel.html",
                    "iframe/rules_data.js",
                    "iframe/catalog_data.js",
                    "images/logo.png",
                    "README.md",
                    "LICENSE",
                ):
                    self.assertIn(required, names)

                # Verify PNG signature on generated 512x512 logo
                logo_bytes = zf.read("images/logo.png")
                self.assertTrue(logo_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

                # Verify rules_data.js is synced from rules_cn_calibrated.json
                rules_js = zf.read("iframe/rules_data.js").decode("utf-8")
                r_prefix = "window.JLC_SMT_RULES = "
                r_idx = rules_js.index(r_prefix) + len(r_prefix)
                rules_payload = json.loads(rules_js[r_idx:].strip().rstrip(";"))
                self.assertEqual(rules_payload["rule_version"], "jlc-cn-calibrated-202612")
                self.assertEqual(rules_payload["standard_setup_fee_double"], 300.0)

                # Verify embedded catalog JS parses cleanly and carries >= 90 real parts
                cat_js = zf.read("iframe/catalog_data.js").decode("utf-8")
                prefix = "window.JLC_SMT_SNAPSHOT = "
                idx = cat_js.index(prefix) + len(prefix)
                payload = json.loads(cat_js[idx:].strip().rstrip(";"))
                self.assertGreaterEqual(len(payload.get("parts", [])), 90)

                # Verify entry script uses EasyEDA Pro IIFE global export (not raw ES Module)
                entry_js = zf.read("dist/index.js").decode("utf-8")
                self.assertIn("var edaEsbuildExportName", entry_js)
                self.assertNotIn("export function", entry_js)
                self.assertNotIn("export async function", entry_js)

                # Verify panel HTML contains core UI controls, inlined rules & snapshot, session-only key guard, and no external CDN scripts
                html = zf.read("iframe/panel.html").decode("utf-8")
                self.assertIn("scanCurrentEdaProject", html)
                self.assertIn("applyCheckedToEda", html)
                self.assertIn("exportOptimizedBomCsv", html)
                self.assertIn("window.JLC_SMT_RULES", html)
                self.assertIn("window.JLC_SMT_SNAPSHOT", html)
                self.assertIn('id="aiRememberKey" type="checkbox"', html)
                self.assertNotIn('id="aiRememberKey" type="checkbox" checked', html)
                self.assertNotIn("https://cdn.", html)

    @unittest.skipUnless(JSC_BIN.exists(), "macOS JavaScriptCore (jsc) not available on this host")
    def test_js_panel_pricing_matches_python_engine_to_the_fen(self) -> None:
        """Execute panel.html's real JS evalCost() with auto-generated rules_data.js and verify ¥0.00 delta vs Python."""
        build_eext.sync_rules_js()
        build_eext.sync_catalog_js()

        panel_html = (EXT_ROOT / "iframe" / "panel.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script>([\s\S]*?)</script>", panel_html)
        self.assertTrue(scripts, "Expected inline script block in panel.html")
        panel_js = scripts[-1]

        # Test fixture covering Basic/Extended, SOT-89-3 thermal tab (4 pads), top/bottom double-side, plugin, and 0201 fine pkg
        board_a = [
            ComponentRecord(designator="C1", lcsc_id="C14663", footprint="C0603", mount_type="smd", part_class="basic", side="top", pin_count=2, unit_price_cny=0.02),
            ComponentRecord(designator="C2", lcsc_id="C14663", footprint="C0603", mount_type="smd", part_class="basic", side="top", pin_count=2, unit_price_cny=0.02),
            ComponentRecord(designator="U1", lcsc_id="C236721", footprint="SOT-89-3_L4.5-W2.5", mount_type="smd", part_class="extended", side="top", pin_count=3, unit_price_cny=0.45),
            ComponentRecord(designator="Q1", lcsc_id="C479060", footprint="SOT-23-3", mount_type="smd", part_class="extended", side="top", pin_count=3, unit_price_cny=0.35),
            ComponentRecord(designator="LED2", lcsc_id="C94868", footprint="LED_0805", mount_type="smd", part_class="extended", side="bottom", pin_count=2, unit_price_cny=0.10),
            ComponentRecord(designator="R12", lcsc_id="C21190", footprint="R0603", mount_type="smd", part_class="basic", side="bottom", pin_count=2, unit_price_cny=0.01),
            ComponentRecord(designator="J1", lcsc_id="C2691448", footprint="HDR-TH_4P-P2.54", mount_type="plugin", part_class="extended", side="top", pin_count=4, unit_price_cny=0.80),
        ]
        board_fine = [
            ComponentRecord(designator="C1", lcsc_id="C14663", footprint="C0201", mount_type="smd", part_class="basic", side="top", pin_count=2, unit_price_cny=0.01),
            ComponentRecord(designator="U2", lcsc_id="C999111", footprint="QFN-24_L4.0-W4.0-P0.35-EP", mount_type="smd", part_class="extended", side="top", pin_count=24, unit_price_cny=3.50),
        ]

        def to_js_comps(comps: list[ComponentRecord]) -> list[dict]:
            return [
                {
                    "designator": c.designator,
                    "lcsc": c.lcsc_id,
                    "mpn": c.mpn,
                    "value": c.value,
                    "comment": c.comment,
                    "footprint": c.footprint,
                    "mountType": c.mount_type,
                    "partClass": c.part_class,
                    "side": c.side,
                    "pinCount": c.pin_count,
                    "unitPriceCny": c.unit_price_cny,
                    "addIntoBom": c.add_into_bom,
                }
                for c in comps
            ]

        checks = [
            ("board_a", board_a, 5, "economic", "top_only"),
            ("board_a", board_a, 5, "standard", "top_only"),
            ("board_a", board_a, 5, "economic", "both"),
            ("board_a", board_a, 5, "standard", "both"),
            ("board_a", board_a, 50, "standard", "both"),
            ("board_fine", board_fine, 5, "economic", "top_only"),
            ("board_fine", board_fine, 5, "standard", "top_only"),
        ]

        harness = "\n".join(
            [
                "var window = globalThis;",
                "var _noopEl = { style: {}, classList: { add: function(){}, remove: function(){} }, addEventListener: function(){}, value: '5' };",
                "var document = { getElementById: function(id){ return id === 'scanBtn' ? null : _noopEl; }, querySelectorAll: function(){ return []; } };",
                "var localStorage = { getItem: function(){ return null; }, setItem: function(){} };",
                (EXT_ROOT / "iframe" / "rules_data.js").read_text(encoding="utf-8"),
                (EXT_ROOT / "iframe" / "catalog_data.js").read_text(encoding="utf-8"),
                panel_js,
                "var api = window.__JLC_SMT_TEST_API__;",
                f"var boards = {{ board_a: {json.dumps(to_js_comps(board_a))}, board_fine: {json.dumps(to_js_comps(board_fine))} }};",
                f"var checks = {json.dumps([(b, q, m, s) for (b, _, q, m, s) in checks])};",
                "var out = checks.map(function(c){ var r = api.evalCost(boards[c[0]], c[1], c[2], c[3]); return { eligible: r.eligible, processingFee: r.processingFee, compCost: r.compCost, total: r.total }; });",
                "print(JSON.stringify(out));",
            ]
        )
        with tempfile.TemporaryDirectory(prefix="jlc_smt_jsc_") as td:
            js_file = Path(td) / "parity.js"
            js_file.write_text(harness, encoding="utf-8")
            proc = subprocess.run([str(JSC_BIN), str(js_file)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"jsc failed:\nstdout={proc.stdout}\nstderr={proc.stderr}")
            js_results = json.loads(proc.stdout.strip().splitlines()[-1])

        for idx, (_name, comps, qty, mode, side) in enumerate(checks):
            py_res = evaluate_process_and_cost(comps, qty=qty, mode=mode, assembly_side=side)
            js_res = js_results[idx]
            self.assertEqual(js_res["eligible"], py_res.eligible, f"Eligibility mismatch on check {idx}")
            self.assertAlmostEqual(js_res["processingFee"], py_res.processing_fee, places=2, msg=f"Processing fee mismatch on check {idx}")
            self.assertAlmostEqual(js_res["compCost"], py_res.component_cost, places=2, msg=f"Component cost mismatch on check {idx}")
            self.assertAlmostEqual(js_res["total"], py_res.total_cost, places=2, msg=f"Total cost mismatch on check {idx}")

    @unittest.skipUnless(JSC_BIN.exists(), "macOS JavaScriptCore (jsc) not available on this host")
    def test_js_panel_recommendation_matches_python_across_all_4_cases(self) -> None:
        """Verify panel.html's chooseBestPracticalSide() matches Python's side/mode & practicality flags on cases 01..04."""
        from jlc_smt_saver.catalog import PartCatalog
        from jlc_smt_saver.optimizer import build_optimization_plan
        from jlc_smt_saver.parsers import load_board_components

        build_eext.sync_rules_js()
        build_eext.sync_catalog_js()
        panel_html = (EXT_ROOT / "iframe" / "panel.html").read_text(encoding="utf-8")
        panel_js = re.findall(r"<script>([\s\S]*?)</script>", panel_html)[-1]

        repo_root = Path(__file__).resolve().parents[1]
        cat = PartCatalog.load_default()
        case_dirs = sorted(p for p in (repo_root / "cases").iterdir() if p.is_dir() and (p / "case.json").exists())
        self.assertEqual(len(case_dirs), 4)

        js_boards: dict[str, list[dict]] = {}
        py_expected: dict[str, tuple[str, str, dict[str, bool]]] = {}
        for cdir in case_dirs:
            comps = load_board_components(cdir / "BOM.csv", cdir / "PnP.csv", cdir / "netlist.json")
            plan = build_optimization_plan(comps, qty=5, catalog=cat)
            assert plan.recommendation is not None
            cat.enrich_components(comps)
            # Build JS components (with plugin DNP matching plan's blue tier)
            dnp_set = {d for a in plan.actions_by_tier("blue") for d in a.designators}
            js_boards[cdir.name] = [
                {
                    "designator": c.designator,
                    "lcsc": c.lcsc_id,
                    "mpn": c.mpn,
                    "value": c.value,
                    "comment": c.comment,
                    "footprint": c.footprint,
                    "mountType": c.mount_type,
                    "partClass": c.part_class,
                    "side": c.side,
                    "pinCount": c.pin_count,
                    "unitPriceCny": c.unit_price_cny,
                    "addIntoBom": c.add_into_bom,
                    "_dnp": c.designator in dnp_set,
                }
                for c in comps
            ]
            prac_map = {sc.assembly_side: sc.practical for sc in plan.side_comparisons}
            py_expected[cdir.name] = (
                plan.recommendation.assembly_side,
                plan.recommendation.mode,
                prac_map,
            )

        harness = "\n".join(
            [
                "var window = globalThis;",
                "var _noopEl = { style: {}, classList: { add: function(){}, remove: function(){} }, addEventListener: function(){}, value: '5' };",
                "var document = { getElementById: function(id){ return id === 'scanBtn' ? null : _noopEl; }, querySelectorAll: function(){ return []; } };",
                "var localStorage = { getItem: function(){ return null; }, setItem: function(){} };",
                (EXT_ROOT / "iframe" / "rules_data.js").read_text(encoding="utf-8"),
                (EXT_ROOT / "iframe" / "catalog_data.js").read_text(encoding="utf-8"),
                panel_js,
                "var api = window.__JLC_SMT_TEST_API__;",
                f"var boards = {json.dumps(js_boards)};",
                "var out = {};",
                "Object.keys(boards).forEach(function(k){",
                "  var r = api.chooseBestPracticalSide(boards[k], 5);",
                "  var pm = {}; r.all.forEach(function(x){ pm[x.assemblySide] = x.practical; });",
                "  out[k] = { side: r.winner.assemblySide, mode: r.winner.best.mode, practical: pm };",
                "});",
                "print(JSON.stringify(out));",
            ]
        )
        with tempfile.TemporaryDirectory(prefix="jlc_smt_jsc_rec_") as td:
            js_file = Path(td) / "rec_parity.js"
            js_file.write_text(harness, encoding="utf-8")
            proc = subprocess.run([str(JSC_BIN), str(js_file)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"jsc failed:\nstdout={proc.stdout}\nstderr={proc.stderr}")
            js_out = json.loads(proc.stdout.strip().splitlines()[-1])

        for cname, (exp_side, exp_mode, exp_prac) in py_expected.items():
            got = js_out[cname]
            self.assertEqual(got["side"], exp_side, f"{cname}: recommended side mismatch")
            self.assertEqual(got["mode"], exp_mode, f"{cname}: recommended mode mismatch")
            self.assertEqual(got["practical"], exp_prac, f"{cname}: side practicality mismatch")

    @unittest.skipUnless(JSC_BIN.exists(), "macOS JavaScriptCore (jsc) not available on this host")
    def test_js_pitch_boundaries_and_soic16_solderability_match_python(self) -> None:
        """Verify JS panel matches Python on QFP-0.40 vs QFN-0.40 pitch boundaries and SOIC-16 hand-solderability."""
        from jlc_smt_saver.cost_engine import is_unhand_solderable

        build_eext.sync_rules_js()
        build_eext.sync_catalog_js()
        panel_html = (EXT_ROOT / "iframe" / "panel.html").read_text(encoding="utf-8")
        panel_js = re.findall(r"<script>([\s\S]*?)</script>", panel_html)[-1]

        probes = [
            ComponentRecord(designator="U1", lcsc_id="C1", footprint="LQFP-48_L7.0-W7.0-P0.40", mount_type="smd", part_class="extended", side="top", pin_count=48),
            ComponentRecord(designator="U2", lcsc_id="C2040", footprint="QFN-56_L7.0-W7.0-P0.40-BL-EP", mount_type="smd", part_class="extended", side="top", pin_count=56),
            ComponentRecord(designator="U3", lcsc_id="C2", footprint="SOIC-16_L9.9-W3.9-P1.27", mount_type="smd", part_class="extended", side="top", pin_count=16),
        ]
        js_probes = [
            {"designator": c.designator, "lcsc": c.lcsc_id, "footprint": c.footprint, "mountType": c.mount_type, "partClass": c.part_class, "side": c.side, "pinCount": c.pin_count, "addIntoBom": True}
            for c in probes
        ]
        harness = "\n".join(
            [
                "var window = globalThis;",
                "var _noopEl = { style: {}, classList: { add: function(){}, remove: function(){} }, addEventListener: function(){}, value: '5' };",
                "var document = { getElementById: function(id){ return id === 'scanBtn' ? null : _noopEl; }, querySelectorAll: function(){ return []; } };",
                "var localStorage = { getItem: function(){ return null; }, setItem: function(){} };",
                (EXT_ROOT / "iframe" / "rules_data.js").read_text(encoding="utf-8"),
                (EXT_ROOT / "iframe" / "catalog_data.js").read_text(encoding="utf-8"),
                panel_js,
                "var api = window.__JLC_SMT_TEST_API__;",
                f"var probes = {json.dumps(js_probes)};",
                "var out = probes.map(function(p){ return { econEligible: api.evalCost([p], 5, 'economic', 'top_only').eligible, unhand: api.isUnhandSolderable(p) }; });",
                "print(JSON.stringify(out));",
            ]
        )
        with tempfile.TemporaryDirectory(prefix="jlc_smt_jsc_pitch_") as td:
            js_file = Path(td) / "pitch.js"
            js_file.write_text(harness, encoding="utf-8")
            proc = subprocess.run([str(JSC_BIN), str(js_file)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"jsc failed:\n{proc.stderr}")
            js_res = json.loads(proc.stdout.strip().splitlines()[-1])

        for i, comp in enumerate(probes):
            py_elig = evaluate_process_and_cost([comp], qty=5, mode="economic", assembly_side="top_only").eligible
            py_unhand = is_unhand_solderable(comp)
            self.assertEqual(js_res[i]["econEligible"], py_elig, f"Pitch eligibility mismatch for {comp.footprint}")
            self.assertEqual(js_res[i]["unhand"], py_unhand, f"Unhand-solderable mismatch for {comp.footprint}")


if __name__ == "__main__":
    unittest.main()
