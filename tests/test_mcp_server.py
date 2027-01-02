"""Tests for the zero-dependency MCP stdio server (JSON-RPC 2.0 protocol, tools, resources, and real subprocess stdio)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jlc_smt_saver.mcp_server import (
    MCP_TOOLS,
    build_host_mcp_config,
    handle_jsonrpc_message,
    serve_stdio,
)


def _write_sample_board_files(tmp_dir: Path) -> tuple[Path, Path]:
    """Create a minimal EasyEDA Pro netlist.json + PnP CSV with a Value/MPN conflict and bottom LED."""
    netlist = {
        "components": {
            "q1": {
                "props": {
                    "Designator": "Q1",
                    "Supplier Part": "C479060",
                    "Manufacturer Part": "AO3416",
                    "FootprintName": "SOT-23-3L",
                    "Add into BOM": "yes",
                },
                "pinInfoMap": {
                    "1": {"number": "1", "name": "G", "net": "PWM1"},
                    "2": {"number": "2", "name": "S", "net": "GND"},
                    "3": {"number": "3", "name": "D", "net": "M1_NEG"},
                },
            },
            "r2": {
                "props": {
                    "Designator": "R2",
                    "Supplier Part": "",
                    "Value": "10K",
                    "Manufacturer Part": "0603WAF470JT5E",
                    "FootprintName": "R0603",
                    "Add into BOM": "yes",
                },
                "pinInfoMap": {
                    "1": {"number": "1", "name": "1", "net": "PWM1"},
                    "2": {"number": "2", "name": "2", "net": "GND"},
                },
            },
            "c1": {
                "props": {
                    "Designator": "C1",
                    "Supplier Part": "C100040",
                    "Value": "1nF",
                    "Manufacturer Part": "CC0603KRX7R9BB102",
                    "FootprintName": "C0603",
                    "Voltage Rating": "50V",
                    "Add into BOM": "yes",
                },
                "pinInfoMap": {
                    "1": {"number": "1", "name": "1", "net": "+3V3"},
                    "2": {"number": "2", "name": "2", "net": "GND"},
                },
            },
            "led2": {
                "props": {
                    "Designator": "LED2",
                    "Supplier Part": "",
                    "Name": "LED_0805-R",
                    "FootprintName": "LED_0805",
                    "Add into BOM": "yes",
                },
                "pinInfoMap": {
                    "1": {"number": "1", "name": "C", "net": "GND"},
                    "2": {"number": "2", "name": "A", "net": "LED_DRV"},
                },
            },
        }
    }
    nl_path = tmp_dir / "netlist.json"
    nl_path.write_text(json.dumps(netlist, ensure_ascii=False), encoding="utf-8")

    pnp_path = tmp_dir / "PnP.csv"
    pnp_path.write_text(
        "Designator,Mid X,Mid Y,Layer,Rotation,Footprint,SMD\n"
        "Q1,10,10,T,0,SOT-23-3L,Yes\n"
        "R2,15,10,T,0,R0603,Yes\n"
        "C1,20,10,T,0,C0603,Yes\n"
        "LED2,12,18,B,0,LED_0805,Yes\n",
        encoding="utf-8",
    )
    return nl_path, pnp_path


class TestMCPServer(unittest.TestCase):
    def test_initialize_tools_list_and_resources(self) -> None:
        init_resp = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "test", "version": "1.0"}},
            }
        )
        self.assertIsNotNone(init_resp)
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "jlc-smt-cost-saver")

        # Notifications must return None
        self.assertIsNone(handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        tools_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert tools_resp is not None
        names = [t["name"] for t in tools_resp["result"]["tools"]]
        self.assertEqual(len(names), len(MCP_TOOLS))
        self.assertIn("jlc_smt_optimize_bom", names)
        self.assertIn("jlc_smt_inspect_topology", names)
        self.assertIn("jlc_smt_lookup_basic_parts", names)
        self.assertIn("jlc_smt_apply_writeback", names)

        res_list = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
        assert res_list is not None
        uris = {r["uri"] for r in res_list["result"]["resources"]}
        self.assertIn("jlc-smt://rules/cn-calibrated", uris)
        self.assertIn("jlc-smt://guide/redlines", uris)

        rules_read = handle_jsonrpc_message(
            {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "jlc-smt://rules/cn-calibrated"}}
        )
        assert rules_read is not None
        rules_json = json.loads(rules_read["result"]["contents"][0]["text"])
        self.assertTrue(rules_json["calibrated"])
        self.assertEqual(rules_json["standard_stencil_fee_per_side"], 50.0)

    def test_mcp_tool_calls_end_to_end_and_error_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nl_path, pnp_path = _write_sample_board_files(Path(td))

            # 1) Lookup Basic Parts (0603 10K -> C25804)
            r_lookup = handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "jlc_smt_lookup_basic_parts",
                        "arguments": {"category": "R", "package": "0603", "value": "10K"},
                    },
                }
            )
            assert r_lookup is not None
            self.assertFalse(r_lookup["result"]["isError"])
            ids = [m["lcsc_id"] for m in r_lookup["result"]["structuredContent"]["matches"]]
            self.assertIn("C25804", ids)

            # 2) Inspect 2-hop topology around conflict resistor R2 -> sees Q1 gate on PWM1!
            r_topo = handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {
                        "name": "jlc_smt_inspect_topology",
                        "arguments": {"netlist": str(nl_path), "pnp": str(pnp_path), "designators": ["R2"]},
                    },
                }
            )
            assert r_topo is not None
            self.assertFalse(r_topo["result"]["isError"])
            r2_conns = r_topo["result"]["structuredContent"]["inspected"][0]["connections"]
            pwm_conn = next(c for c in r2_conns if c["net"] == "PWM1")
            self.assertTrue(any(p["designator"] == "Q1" and p["pin_name"] == "G" for p in pwm_conn["peers"]))

            # 3) Optimize BOM with 3-side comparison + explicit top-level recommendation
            r_opt = handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {
                        "name": "jlc_smt_optimize_bom",
                        "arguments": {"netlist": str(nl_path), "pnp": str(pnp_path), "qty": 2},
                    },
                }
            )
            assert r_opt is not None
            self.assertFalse(r_opt["result"]["isError"])
            sc = r_opt["result"]["structuredContent"]
            self.assertEqual(sc["qty"], 2)
            self.assertEqual(len(sc["side_comparisons"]), 3)
            self.assertIsNotNone(sc["recommendation"])
            self.assertEqual(sc["recommendation"]["assembly_side"], "top_only")
            self.assertIn("protected_items", sc)
            self.assertIn("quote_semantics_note", sc)
            self.assertIn("DNP", sc["quote_semantics_note"])
            inv = sc.get("pending_ai_investigations") or {}
            self.assertTrue(inv.get("needs_flip_check"))
            self.assertIn("R2", inv.get("topology_designators") or [])
            self.assertIn("LED2", inv.get("topology_designators") or [])
            by_side = {row["assembly_side"]: row for row in sc["side_comparisons"]}
            self.assertEqual(by_side["both"]["before_setup_fee"], 300.0)
            self.assertEqual(by_side["both"]["before_stencil_fee"], 100.0)
            self.assertEqual(by_side["top_only"]["before_setup_fee"], 50.0)
            self.assertEqual(by_side["top_only"]["before_stencil_fee"], 0.0)
            self.assertIn("after_safe_includes_plugin_dnp", by_side["top_only"])

            # 3b) Simulate quantities must agree with optimize on top_only + economic
            r_sim = handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 120,
                    "method": "tools/call",
                    "params": {
                        "name": "jlc_smt_simulate_quantities",
                        "arguments": {"netlist": str(nl_path), "pnp": str(pnp_path), "qtys": [2, 5]},
                    },
                }
            )
            assert r_sim is not None
            self.assertFalse(r_sim["result"]["isError"])
            sim_rows = r_sim["result"]["structuredContent"]["simulations"]
            self.assertEqual(len(sim_rows), 2)
            self.assertEqual(sim_rows[0]["recommended_assembly_side"], "top_only")
            self.assertEqual(sim_rows[0]["recommended_mode"], "economic")

            # 4) Flip space check detects bottom LED2 needing AI whole-board review
            r_flip = handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 13,
                    "method": "tools/call",
                    "params": {
                        "name": "jlc_smt_check_flip_space",
                        "arguments": {"netlist": str(nl_path), "pnp": str(pnp_path)},
                    },
                }
            )
            assert r_flip is not None
            self.assertFalse(r_flip["result"]["isError"])
            self.assertEqual(r_flip["result"]["structuredContent"]["bottom_smd_count"], 1)
            self.assertEqual(r_flip["result"]["structuredContent"]["ai_review_required_count"], 1)

            # 5) Minimum qty guard (< 2 returns isError=True cleanly without crashing)
            r_bad_qty = handle_jsonrpc_message(
                {
                    "jsonrpc": "2.0",
                    "id": 14,
                    "method": "tools/call",
                    "params": {
                        "name": "jlc_smt_optimize_bom",
                        "arguments": {"netlist": str(nl_path), "qty": 1},
                    },
                }
            )
            assert r_bad_qty is not None
            self.assertTrue(r_bad_qty["result"]["isError"])

    def test_real_subprocess_stdio_roundtrip(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        cfg = build_host_mcp_config(repo_root)
        self.assertIn("jlc-smt-cost-saver", cfg["mcpServers"])

        # Drive the actual CLI `python -m jlc_smt_saver.cli mcp` over stdio pipes
        requests = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": "jlc_smt_lookup_basic_parts", "arguments": {"category": "LED", "package": "LED-0805", "keyword": "Red"}},
                    }
                ),
            ]
        ) + "\n"

        proc = subprocess.run(
            [sys.executable, "-m", "jlc_smt_saver.cli", "mcp"],
            input=requests,
            text=True,
            capture_output=True,
            cwd=str(repo_root),
            env={"PYTHONPATH": str(repo_root / "src")},
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        # 4 requests with id (1 notification ignored) -> exactly 4 JSON-RPC lines, zero stdout pollution
        self.assertEqual(len(lines), 4, f"Unexpected stdout lines: {lines}")
        parsed = [json.loads(ln) for ln in lines]
        self.assertEqual([p["id"] for p in parsed], [1, 2, 3, 4])
        self.assertEqual(len(parsed[2]["result"]["tools"]), 8)
        matches = parsed[3]["result"]["structuredContent"]["matches"]
        self.assertTrue(any(m["lcsc_id"] == "C84256" for m in matches))

    def test_in_memory_serve_stdio_handles_parse_error(self) -> None:
        in_buf = io.StringIO("not-valid-json\n" + json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n")
        out_buf = io.StringIO()
        rc = serve_stdio(stdin=in_buf, stdout=out_buf)
        self.assertEqual(rc, 0)
        lines = [json.loads(ln) for ln in out_buf.getvalue().splitlines() if ln.strip()]
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assertEqual(lines[1]["id"], 9)

    def test_apply_writeback_passes_valid_keyword_args(self) -> None:
        from unittest.mock import patch
        from jlc_smt_saver.eda_writeback import WritebackClosureResult

        captured: dict = {}

        def _fake_apply(
            source_project_path,
            plan,
            tiers,
            output_project_dir=None,
            artifacts_dir=None,
            cli=None,
            timeout_ms=120000,
            manual_bindings=None,
            manual_dnp_designators=None,
            components=None,
            catalog=None,
            allow_in_place=False,
        ):
            captured["source_project_path"] = source_project_path
            captured["tiers"] = tiers
            captured["output_project_dir"] = output_project_dir
            captured["manual_bindings"] = manual_bindings
            captured["manual_dnp_designators"] = manual_dnp_designators
            captured["allow_in_place"] = allow_in_place
            return WritebackClosureResult(
                passed=True,
                target_project_path=str(output_project_dir or source_project_path),
                applied_tiers=sorted(tiers),
                applied_sch_count=1,
                applied_pcb_count=1,
                sch_erc_errors=0,
                before_pcb_drc_total_count=0,
                pcb_drc_state="pass",
                pcb_drc_total_count=0,
                reopen_erc_errors=0,
                reopen_drc_total_count=0,
                new_drc_regressions=0,
                format_validate_passed=True,
                reopen_netlist_equivalent=True,
            )

        with tempfile.TemporaryDirectory() as td:
            nl_path, pnp_path = _write_sample_board_files(Path(td))
            with patch("jlc_smt_saver.mcp_server._load_components", return_value=([], "MockBoard")), patch(
                "jlc_smt_saver.mcp_server.apply_plan_to_eprj3", side_effect=_fake_apply
            ):
                resp = handle_jsonrpc_message(
                    {
                        "jsonrpc": "2.0",
                        "id": 99,
                        "method": "tools/call",
                        "params": {
                            "name": "jlc_smt_apply_writeback",
                            "arguments": {
                                "project": "/tmp/demo.eprj3",
                                "out_project": "/tmp/demo_out",
                                "tiers": ["green", "blue"],
                                "manual_bindings": [{"designators": ["R2"], "lcsc_id": "C25804"}],
                                "manual_dnp_designators": ["U3"],
                                "qty": 5,
                            },
                        },
                    }
                )
            assert resp is not None
            self.assertFalse(resp["result"]["isError"], resp)
            self.assertEqual(captured["source_project_path"], "/tmp/demo.eprj3")
            self.assertEqual(captured["output_project_dir"], "/tmp/demo_out")
            self.assertEqual(captured["tiers"], {"green", "blue"})
            self.assertEqual(captured["manual_bindings"], [{"designators": ["R2"], "lcsc_id": "C25804"}])
            self.assertEqual(captured["manual_dnp_designators"], ["U3"])
            self.assertFalse(captured["allow_in_place"])


if __name__ == "__main__":
    unittest.main()
