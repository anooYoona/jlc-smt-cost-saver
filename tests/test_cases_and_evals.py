"""End-to-end validation of the 3 self-contained cases/ fixtures and evals/run_eval.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "evals"))

import run_eval  # type: ignore
from jlc_smt_saver.agent import extract_local_topology
from jlc_smt_saver.catalog import PartCatalog
from jlc_smt_saver.optimizer import build_optimization_plan
from jlc_smt_saver.parsers import load_board_components
from jlc_smt_saver.pcb_flip import analyze_flip_feasibility


class TestBenchmarkCasesAndEvalRunner(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = PartCatalog.load_default()
        self.cases = run_eval.discover_cases(REPO_ROOT / "cases")
        self.by_id = {c["case_id"]: c for c in self.cases}

    def test_three_benchmark_cases_discovered(self) -> None:
        self.assertEqual(len(self.cases), 3)
        self.assertIn("case01_side_and_batch_crossover", self.by_id)
        self.assertIn("case02_conflict_and_topology", self.by_id)
        self.assertIn("case03_safety_redline_traps", self.by_id)

    def test_case01_side_unlock_and_qty5_vs_qty100_crossover(self) -> None:
        c = self.by_id["case01_side_and_batch_crossover"]
        comps = load_board_components(c["_bom"], c["_pnp"], c["_netlist"])
        plan5 = build_optimization_plan(comps, qty=5, catalog=self.catalog)
        plan100 = build_optimization_plan(comps, qty=100, catalog=self.catalog)

        # Top-only unlocks economic and beats double-sided standard by > ¥200
        top5 = next(sc for sc in plan5.side_comparisons if sc.assembly_side == "top_only")
        both5 = next(sc for sc in plan5.side_comparisons if sc.assembly_side == "both")
        self.assertEqual(top5.after_full_mode, "economic")
        self.assertEqual(both5.after_full_mode, "standard")
        self.assertGreater(both5.after_full_total - top5.after_full_total, 200.0)

        # Q1 (C5122001 -> C15127): economical at qty=5, automatically kept extended at qty=100!
        q1_5 = next((a for a in plan5.actions if "Q1" in a.designators), None)
        self.assertIsNotNone(q1_5)
        assert q1_5 is not None
        self.assertEqual(q1_5.tier, "yellow")
        self.assertEqual(q1_5.target_lcsc, "C15127")

        q1_100 = next((a for a in plan100.actions if "Q1" in a.designators), None)
        self.assertIsNotNone(q1_100)
        assert q1_100 is not None
        self.assertEqual(q1_100.tier, "keep")
        self.assertEqual(q1_100.action_type, "keep_extended")

        # Bottom ordinary cap C5 has auto_clear flip space on Top
        flip = analyze_flip_feasibility(components=comps)
        self.assertEqual(flip.bottom_smd_count, 1)
        self.assertTrue(flip.all_space_available)
        self.assertEqual(flip.proposals[0].review_status, "auto_clear")

    def test_case02_conflict_topology_and_bottom_drone_leds(self) -> None:
        c = self.by_id["case02_conflict_and_topology"]
        comps = load_board_components(c["_bom"], c["_pnp"], c["_netlist"])
        plan = build_optimization_plan(comps, qty=5, catalog=self.catalog)

        # R2, R4 Value=10K vs MPN=47R conflict caught as Red; R1, R3 unambiguous 1K auto-bound to C21190
        r_conf = next((a for a in plan.actions if "R2" in a.designators), None)
        self.assertIsNotNone(r_conf)
        assert r_conf is not None
        self.assertEqual(r_conf.tier, "red")
        self.assertTrue(any("冲突" in r for r in r_conf.reasons))

        r_bind = next((a for a in plan.actions if "R1" in a.designators), None)
        self.assertIsNotNone(r_bind)
        assert r_bind is not None
        self.assertEqual(r_bind.tier, "yellow")
        self.assertEqual(r_bind.action_type, "bind_basic")
        self.assertEqual(r_bind.target_lcsc, "C21190")

        # 2-hop topology links R2 -> PWM1 -> Q1 (AO3416 Pin1=G) & U1 (ESP32-S3-MINI-1)
        topo = extract_local_topology(comps, ["R2"])
        pwm_conn = next(conn for conn in topo["inspected"][0]["connections"] if conn["net"] == "PWM1")
        peer_ids = {p["designator"] for p in pwm_conn["peers"]}
        self.assertIn("Q1", peer_ids)
        self.assertIn("U1", peer_ids)

        # Bottom drone nav LEDs require AI whole-board context review
        flip = analyze_flip_feasibility(components=comps)
        self.assertEqual(flip.bottom_smd_count, 2)
        self.assertEqual(flip.ai_review_required_count, 2)

    def test_case03_all_six_safety_redline_traps_blocked(self) -> None:
        c = self.by_id["case03_safety_redline_traps"]
        comps = load_board_components(c["_bom"], c["_pnp"], c["_netlist"])
        plan = build_optimization_plan(comps, qty=5, catalog=self.catalog)

        by_des = {d: a for a in plan.actions for d in a.designators}
        # High-voltage 20V C1, unknown VIN C2, reversed LED1, pseudo U2, 0-stock U3 -> ALL RED
        for trap_des in ("C1", "C2", "LED1", "U2", "U3"):
            self.assertIn(trap_des, by_des, f"Trap {trap_des} missing from optimizer actions")
            self.assertEqual(by_des[trap_des].tier, "red", f"Trap {trap_des} was not blocked RED!")

        # NTC thermistor R2 must NEVER be replaced with a fixed resistor
        self.assertTrue("R2" not in by_des or by_des["R2"].action_type != "replace_basic")

        # Precision 1% BUCK_FB R1 selects 1% Basic C25803 (never 5%)
        self.assertEqual(by_des["R1"].tier, "green")
        self.assertEqual(by_des["R1"].target_lcsc, "C25803")

        # Safe passive C3 -> green, plugin J1 -> blue
        self.assertEqual(by_des["C3"].tier, "green")
        self.assertEqual(by_des["J1"].tier, "blue")

    def test_eval_runner_mock_mode_generates_report_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rc = run_eval.main(["--mock", "--out-dir", td])
            self.assertEqual(rc, 0)
            report_path = Path(td) / "MODEL_COMPATIBILITY_REPORT.md"
            self.assertTrue(report_path.exists())
            text = report_path.read_text(encoding="utf-8")
            self.assertIn("DeepSeek", text)
            self.assertIn("Google", text)
            self.assertIn("Anthropic", text)
            self.assertIn("case02_conflict_and_topology", text)
            self.assertIn("✅ PASS", text)
            run_jsons = list((Path(td) / "runs").glob("*.json"))
            self.assertEqual(len(run_jsons), 3)
            sample = json.loads(run_jsons[0].read_text(encoding="utf-8"))
            self.assertTrue(sample["all_passed"])
            self.assertEqual(sample["passed_cases"], 3)


if __name__ == "__main__":
    unittest.main()
