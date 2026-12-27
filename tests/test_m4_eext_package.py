"""Tests for M4 EasyEDA Pro `.eext` extension manifest, entry exports, and archive integrity."""

from __future__ import annotations

import json
import sys
import unittest
import zipfile
from pathlib import Path

EXT_ROOT = Path(__file__).resolve().parents[1] / "extension"
sys.path.insert(0, str(EXT_ROOT))
import build_eext  # type: ignore


class TestM4EextPackage(unittest.TestCase):
    def test_build_and_validate_eext_archive(self) -> None:
        manifest = build_eext.validate_manifest()
        self.assertEqual(manifest["name"], "jlc-smt-cost-saver")
        self.assertEqual(len(manifest["uuid"]), 32)
        self.assertIn("sch", manifest["headerMenus"])
        self.assertIn("pcb", manifest["headerMenus"])

        out_path = build_eext.build_eext()
        self.assertTrue(out_path.exists())
        self.assertGreater(out_path.stat().st_size, 10_000)

        with zipfile.ZipFile(out_path, "r") as zf:
            names = set(zf.namelist())
            for required in (
                "extension.json",
                "dist/index.js",
                "iframe/panel.html",
                "iframe/catalog_data.js",
                "images/logo.png",
                "README.md",
                "LICENSE",
            ):
                self.assertIn(required, names)

            # Verify PNG signature on generated 512x512 logo
            logo_bytes = zf.read("images/logo.png")
            self.assertTrue(logo_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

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

            # Verify panel HTML contains core UI controls, inlined snapshot, and no external CDN scripts
            html = zf.read("iframe/panel.html").decode("utf-8")
            self.assertIn("scanCurrentEdaProject", html)
            self.assertIn("applyCheckedToEda", html)
            self.assertIn("exportOptimizedBomCsv", html)
            self.assertIn("window.JLC_SMT_SNAPSHOT", html)
            self.assertNotIn("https://cdn.", html)


if __name__ == "__main__":
    unittest.main()
