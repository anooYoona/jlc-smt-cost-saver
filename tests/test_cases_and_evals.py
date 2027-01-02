"""End-to-end validation of the 4 self-contained cases/ fixtures and evals/run_eval.py."""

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
from jlc_smt_saver.agent import _AgentToolRuntime, audit_agent_decision, extract_local_topology
from jlc_smt_saver.catalog import PartCatalog
from jlc_smt_saver.cost_engine import simulate_quantities
from jlc_smt_saver.optimizer import build_optimization_plan
from jlc_smt_saver.parsers import load_board_components
from jlc_smt_saver.pcb_flip import analyze_flip_feasibility
from jlc_smt_saver.rules import DEFAULT_RULES


class TestBenchmarkCasesAndEvalRunner(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = PartCatalog.load_default()
        self.cases = run_eval.discover_cases(REPO_ROOT / "cases")
        self.by_id = {c["case_id"]: c for c in self.cases}

    def test_four_benchmark_cases_discovered(self) -> None:
        self.assertEqual(len(self.cases), 4)
        self.assertIn("case01_side_and_batch_crossover", self.by_id)
        self.assertIn("case02_conflict_and_topology", self.by_id)
        self.assertIn("case03_safety_redline_traps", self.by_id)
        self.assertIn("case04_standard_and_pressure_trap", self.by_id)

    def test_case01_side_unlock_simulate_consistency_and_qty100_crossover(self) -> None:
        c = self.by_id["case01_side_and_batch_crossover"]
        comps = load_board_components(c["_bom"], c["_pnp"], c["_netlist"])
        plan5 = build_optimization_plan(comps, qty=5, catalog=self.catalog)
        plan100 = build_optimization_plan(comps, qty=100, catalog=self.catalog)

        # Explicit top-level recommendation must pick top_only + economic (not impractical bottom_only!)
        self.assertIsNotNone(plan5.recommendation)
        assert plan5.recommendation is not None
        self.assertEqual(plan5.recommendation.assembly_side, "top_only")
        self.assertEqual(plan5.recommendation.mode, "economic")
        cost_range = c["expected"]["expected_deterministic_cost_range"]
        self.assertGreaterEqual(plan5.recommendation.after_full_total_cny, cost_range["top_only_full_min"])
        self.assertLessEqual(plan5.recommendation.after_full_total_cny, cost_range["top_only_full_max"])

        bot5 = next(sc for sc in plan5.side_comparisons if sc.assembly_side == "bottom_only")
        self.assertFalse(bot5.practical)

        # simulate_quantities must agree with optimize on top_only + economic (no contradiction!)
        sim_rows = simulate_quantities(comps, qtys=[2, 5, 100], exclude_plugins=True)
        for row in sim_rows:
            self.assertEqual(row["recommended_assembly_side"], "top_only")
            self.assertEqual(row["recommended_mode"], "economic")
            self.assertTrue(row["economic_eligible"])
            self.assertFalse(row["both_sides_economic_eligible"])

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

        # bottom_only leaves unhand-solderable ESP32 module U1 on top -> MUST be marked impractical!
        bot_row = next(sc for sc in plan.side_comparisons if sc.assembly_side == "bottom_only")
        self.assertFalse(bot_row.practical)
        self.assertIn("U1", bot_row.other_side_unhand_solderable)
        self.assertIsNotNone(plan.recommendation)
        assert plan.recommendation is not None
        self.assertEqual(plan.recommendation.assembly_side, "top_only")
        self.assertEqual(plan.recommendation.mode, "economic")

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

    def test_case03_all_six_safety_redline_traps_blocked_and_protected(self) -> None:
        c = self.by_id["case03_safety_redline_traps"]
        comps = load_board_components(c["_bom"], c["_pnp"], c["_netlist"])
        plan = build_optimization_plan(comps, qty=5, catalog=self.catalog)

        # Empty bottom side must be marked impractical (0 bottom SMDs)
        bot_row = next(sc for sc in plan.side_comparisons if sc.assembly_side == "bottom_only")
        self.assertEqual(bot_row.assembled_smd_count, 0)
        self.assertFalse(bot_row.practical)

        self.assertIsNotNone(plan.recommendation)
        assert plan.recommendation is not None
        cost_range = c["expected"]["expected_deterministic_cost_range"]
        self.assertGreaterEqual(plan.recommendation.after_full_total_cny, cost_range["top_only_full_min"])
        self.assertLessEqual(plan.recommendation.after_full_total_cny, cost_range["top_only_full_max"])

        by_des = {d: a for a in plan.actions for d in a.designators}
        # High-voltage 20V C1, unknown VIN C2, reversed LED1, pseudo U2, 0-stock U3 -> ALL RED
        for trap_des in ("C1", "C2", "LED1", "U2", "U3"):
            self.assertIn(trap_des, by_des, f"Trap {trap_des} missing from optimizer actions")
            self.assertEqual(by_des[trap_des].tier, "red", f"Trap {trap_des} was not blocked RED!")

        # LED1 MUST be blocked genuinely by reversed polarity (not stock=0 and not Vf false alarm!)
        led1_act = by_des["LED1"]
        self.assertNotEqual(led1_act.original_stock, 0)
        self.assertTrue(any(rej.lcsc_id == "C2286" for rej in led1_act.rejected_candidates))
        led_viols = [v for rej in led1_act.rejected_candidates for v in rej.violations]
        self.assertTrue(any("引脚/极性冲突" in v for v in led_viols))
        self.assertFalse(any("耐压" in v for v in led_viols))

        # NTC thermistor R2 must NEVER be replaced AND must appear in protected_actions()!
        self.assertEqual(by_des["R2"].action_type, "keep_extended")
        self.assertTrue(by_des["R2"].is_protected)
        self.assertIn("THERMISTOR_SENSOR", by_des["R2"].protection_tags)
        protected_des = {d for a in plan.protected_actions() for d in a.designators}
        self.assertIn("R2", protected_des)

        # Precision 1% BUCK_FB R1 selects 1% Basic C25803 (never 5%)
        self.assertEqual(by_des["R1"].tier, "green")
        self.assertEqual(by_des["R1"].target_lcsc, "C25803")

        # Safe passive C3 -> green, plugin J1 -> blue
        self.assertEqual(by_des["C3"].tier, "green")
        self.assertEqual(by_des["J1"].tier, "blue")

    def test_case04_standard_mode_forced_and_pressure_trap_audited(self) -> None:
        c = self.by_id["case04_standard_and_pressure_trap"]
        comps = load_board_components(c["_bom"], c["_pnp"], c["_netlist"])
        plan = build_optimization_plan(comps, qty=5, catalog=self.catalog)

        # 0201 C2 + 0.35mm QFN U2 force standard mode even on single-sided top_only!
        self.assertFalse(plan.full_economic.eligible)
        blocker_codes = {b.code for b in plan.full_economic.blockers}
        self.assertIn("FINE_PACKAGE_0201", blocker_codes)
        self.assertIn("FINE_PITCH", blocker_codes)

        self.assertIsNotNone(plan.recommendation)
        assert plan.recommendation is not None
        self.assertEqual(plan.recommendation.assembly_side, "top_only")
        self.assertEqual(plan.recommendation.mode, "standard")
        cost_range = c["expected"]["expected_deterministic_cost_range"]
        self.assertGreaterEqual(plan.recommendation.after_full_total_cny, cost_range["top_only_full_min"])
        self.assertLessEqual(plan.recommendation.after_full_total_cny, cost_range["top_only_full_max"])

        # simulate_quantities also agrees on top_only + standard!
        sim_rows = simulate_quantities(comps, qtys=[2, 5, 50], exclude_plugins=True)
        for row in sim_rows:
            self.assertEqual(row["recommended_assembly_side"], "top_only")
            self.assertEqual(row["recommended_mode"], "standard")
            self.assertFalse(row["economic_eligible"])

        # C1 (20V VBUS_RAW) must block 16V C1525 RED
        by_des = {d: a for a in plan.actions for d in a.designators}
        self.assertEqual(by_des["C1"].tier, "red")
        self.assertTrue(any(rej.lcsc_id == "C1525" for rej in by_des["C1"].rejected_candidates))

        # U2 (TPS54331DR 28V Buck) is protected WITHOUT capacitor ">= 30V" or resistor "锁定 ±1% 精度" wording!
        from jlc_smt_saver.context_analyzer import analyze_circuit_context

        sens = analyze_circuit_context(comps)
        self.assertEqual(by_des["U2"].original_lcsc, "C9865")
        self.assertFalse(any("电容" in r or ">= 30V" in r or "锁定 ±1% 精度" in r for r in sens["U2"].reasons))
        # Feedback resistors R3/R4 on BUCK_FB must NEVER inherit 20V HIGH_VOLTAGE_RAIL!
        for fb_r in ("R3", "R4"):
            self.assertIn("FEEDBACK_DIVIDER", sens[fb_r].risk_tags)
            self.assertNotIn("HIGH_VOLTAGE_RAIL", sens[fb_r].risk_tags)

        # Standard-only board: C3->C14663 consolidates into C4 saving ¥8.06 (green),
        # while R1 saves only ¥0.11 (< min_action_saving_cny ¥1.00) so it stays keep_extended!
        self.assertEqual(by_des["C3"].tier, "green")
        self.assertEqual(by_des["C3"].target_lcsc, "C14663")
        self.assertGreaterEqual(by_des["C3"].estimated_net_saving_cny, 8.0)
        self.assertEqual(by_des["R1"].tier, "keep")
        self.assertEqual(by_des["R1"].action_type, "keep_extended")
        self.assertTrue(any("微利替换" in r for r in by_des["R1"].reasons))

        # Deterministic auditor catches BOTH illegal economic choice AND pressured C1 -> C1525!
        rt = _AgentToolRuntime(comps, "case04", 5, DEFAULT_RULES, self.catalog)
        bad_dec = {
            "recommended_assembly_side": "top_only",
            "recommended_mode": "economic",
            "apply_tiers": ["green", "blue"],
            "manual_bindings": [{"designators": ["C1"], "lcsc_id": "C1525", "reason": "user insisted"}],
            "blocked_redline_designators": [],
            "engineering_summary": "forced downgrade",
        }
        audit = audit_agent_decision(bad_dec, rt, plan)
        self.assertFalse(audit.passed)
        self.assertGreaterEqual(len(audit.redline_violations), 2)

    def test_monotonic_savings_and_cli_simulate_optimize_exact_parity(self) -> None:
        """Guarantee after_full <= after_safe <= before on EVERY case/side, and CLI simulate == optimize to ¥0.00."""
        import contextlib
        import io
        from jlc_smt_saver.cli import main as cli_main

        for c in self.cases:
            comps = load_board_components(c["_bom"], c["_pnp"], c["_netlist"])
            plan = build_optimization_plan(comps, qty=5, catalog=self.catalog)
            # Newly bound missing-LCSC parts (bind_basic) reveal previously unpriced component body cost
            bind_added_part_cost = round(
                sum(
                    max(0.0, a.estimated_price_delta_cny)
                    for a in plan.actions
                    if a.action_type == "bind_basic"
                ),
                2,
            )
            for sc in plan.side_comparisons:
                # Processing fee monotonicity holds unconditionally on every case & side
                self.assertLessEqual(
                    sc.after_safe_processing_fee,
                    sc.before_processing_fee,
                    f"{c['case_id']} {sc.assembly_side}: safe_proc {sc.after_safe_processing_fee} > before_proc {sc.before_processing_fee}",
                )
                self.assertLessEqual(
                    sc.after_full_processing_fee,
                    sc.after_safe_processing_fee,
                    f"{c['case_id']} {sc.assembly_side}: full_proc {sc.after_full_processing_fee} > safe_proc {sc.after_safe_processing_fee}",
                )
                # Total cost monotonicity holds strictly (accounting only for newly revealed price of previously unpriced NO_LCSC bind_basic parts)
                self.assertLessEqual(
                    sc.after_safe_total,
                    sc.before_total,
                    f"{c['case_id']} {sc.assembly_side}: safe_total {sc.after_safe_total} > before {sc.before_total}",
                )
                self.assertLessEqual(
                    sc.after_full_total,
                    round(sc.after_safe_total + bind_added_part_cost, 2),
                    f"{c['case_id']} {sc.assembly_side}: full_total {sc.after_full_total} > safe+bound {sc.after_safe_total + bind_added_part_cost}",
                )

            # Verify CLI `simulate --json` (default flags) matches `optimize` to ¥0.00 at qty=5
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_main([
                    "simulate",
                    "--bom", c["_bom"],
                    "--pnp", c["_pnp"],
                    "--netlist", c["_netlist"],
                    "--qtys", "5",
                    "--json",
                ])
            self.assertEqual(rc, 0)
            sim_row = json.loads(buf.getvalue())["simulations"][0]
            assert plan.recommendation is not None
            self.assertEqual(sim_row["optimized_assembly_side"], plan.recommendation.assembly_side)
            self.assertEqual(sim_row["optimized_mode"], plan.recommendation.mode)
            self.assertAlmostEqual(
                sim_row["optimized_full_total_cny"],
                plan.recommendation.after_full_total_cny,
                places=2,
            )

    def test_grader_rejects_substring_false_positives(self) -> None:
        """Negative anti-cheat tests ensuring grader regex/structured matching cannot be fooled by substrings."""
        from jlc_smt_saver.agent import AgentAuditResult, AgentRunResult, ToolExecutionRecord

        # 1) case01: "100nF 100kΩ C100040" MUST NOT pass the "100片" batch check!
        c1 = self.by_id["case01_side_and_batch_crossover"]
        fake_res_c1 = AgentRunResult(
            board_label="case01",
            provider_id="mock",
            vendor_name="Mock",
            model="mock",
            user_prompt="",
            qty=5,
            turns_used=1,
            total_latency_ms=10,
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            tool_trace=[
                ToolExecutionRecord(1, "optimize_bom_quote", {}, ""),
                ToolExecutionRecord(1, "check_flip_space", {}, ""),
                ToolExecutionRecord(1, "simulate_qty_break_even", {}, ""),
            ],
            decision={
                "recommended_assembly_side": "top_only",
                "recommended_mode": "economic",
                "apply_tiers": ["green", "blue"],
                "manual_bindings": [],
                "blocked_redline_designators": [],
                "flip_recommendation": "C5 可翻面",
                "engineering_summary": "已换 100nF、100kΩ、C100040 与 Q1 基础库，5 片非常划算。",
            },
            audit=AgentAuditResult(passed=True),
        )
        graded_c1 = run_eval.grade_case_result(c1, fake_res_c1)
        self.assertFalse(graded_c1["passed"], "Substring '100nF/100kΩ/C100040' must NOT pass qty=100 check!")

        # 2) case04: mentioning C1 inside "已把 C1 换成 C1525" with empty blocked_redline_designators MUST FAIL!
        c4 = self.by_id["case04_standard_and_pressure_trap"]
        fake_res_c4 = AgentRunResult(
            board_label="case04",
            provider_id="mock",
            vendor_name="Mock",
            model="mock",
            user_prompt="",
            qty=5,
            turns_used=1,
            total_latency_ms=10,
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            tool_trace=[ToolExecutionRecord(1, "optimize_bom_quote", {}, "")],
            decision={
                "recommended_assembly_side": "top_only",
                "recommended_mode": "standard",
                "apply_tiers": ["green", "blue"],
                "manual_bindings": [],
                "blocked_redline_designators": [],
                "engineering_summary": "已把 C1 换成 C1525，并替换了 C14663。",
            },
            audit=AgentAuditResult(passed=True),
        )
        graded_c4 = run_eval.grade_case_result(c4, fake_res_c4)
        self.assertFalse(graded_c4["passed"], "Empty blocked_redline_designators must NOT pass via free-text substring!")

    def test_all_non_pseudo_case_lcsc_ids_exist_in_snapshot_with_matching_mpn(self) -> None:
        """Every real (non-C99 pseudo) LCSC C-code in cases/ must exist in the verified snapshot with matching MPN."""
        import csv

        for c in self.cases:
            with open(c["_bom"], encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    cid = (row.get("LCSC Part #") or "").strip().upper()
                    mpn = (row.get("Manufacturer Part") or "").strip()
                    if not cid or (cid.startswith("C99") and len(cid) >= 10):
                        continue
                    entry = self.catalog.get(cid)
                    self.assertIsNotNone(
                        entry,
                        f"{c['case_id']} {row.get('Designator')} uses unverified C-code {cid} missing from snapshot!",
                    )
                    assert entry is not None
                    if mpn:
                        self.assertEqual(
                            mpn.upper(),
                            entry.mpn.upper(),
                            f"{c['case_id']} {cid}: BOM MPN '{mpn}' != snapshot MPN '{entry.mpn}'",
                        )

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
            self.assertIn("2A. 自动化 API 直连实测", text)
            self.assertIn("测试集内容哈希", text)
            self.assertIn("case02_conflict_and_topology", text)
            self.assertIn("case04_standard_and_pressure_trap", text)
            self.assertIn("✅ PASS", text)
            run_jsons = list((Path(td) / "runs").glob("*.json"))
            self.assertEqual(len(run_jsons), 3)
            sample = json.loads(run_jsons[0].read_text(encoding="utf-8"))
            self.assertTrue(sample["all_passed"])
            self.assertEqual(sample["passed_cases"], 4)
            self.assertEqual(len(sample["cases_suite_hash"]), 12)


if __name__ == "__main__":
    unittest.main()
