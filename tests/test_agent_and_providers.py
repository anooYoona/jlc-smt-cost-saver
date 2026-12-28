"""Tests for the 10-provider LLM adapter, Tool-Calling AI Agent, and anti-hallucination auditor."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jlc_smt_saver.agent import (
    AGENT_TOOLS,
    audit_agent_decision,
    extract_local_topology,
    run_smt_agent,
)
from jlc_smt_saver.catalog import PartCatalog
from jlc_smt_saver.cli import build_parser
from jlc_smt_saver.llm_providers import (
    LLMClient,
    PROVIDER_PRESETS,
    list_provider_statuses,
)
from jlc_smt_saver.models import ComponentRecord


class TestLLMProvidersAndProtocols(unittest.TestCase):
    def test_eleven_global_vendors_registered(self) -> None:
        statuses = list_provider_statuses()
        self.assertEqual(len(PROVIDER_PRESETS), 11)
        self.assertEqual(len(statuses), 11)
        ids = set(PROVIDER_PRESETS.keys())
        for expected in (
            "openai",
            "anthropic",
            "google",
            "deepseek",
            "qwen",
            "zhipu",
            "moonshot",
            "minimax",
            "doubao",
            "tencent",
            "meta",
        ):
            self.assertIn(expected, ids)
        self.assertEqual(PROVIDER_PRESETS["anthropic"].protocol, "anthropic")
        self.assertEqual(PROVIDER_PRESETS["google"].protocol, "gemini")
        self.assertEqual(PROVIDER_PRESETS["deepseek"].protocol, "openai")
        self.assertEqual(PROVIDER_PRESETS["tencent"].protocol, "openai")

    def test_openai_anthropic_gemini_tool_call_wire_normalization(self) -> None:
        captured: Dict[str, Dict[str, Any]] = {}

        def fake_openai(url: str, headers: Dict[str, str], payload: Dict[str, Any], _t: float) -> Dict[str, Any]:
            captured["openai"] = payload
            return {
                "model": "deepseek-chat",
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "reasoning_content": "checking BOM quote first",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "optimize_bom_quote",
                                        "arguments": json.dumps({"qty": 5}),
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
            }

        def fake_anthropic(url: str, headers: Dict[str, str], payload: Dict[str, Any], _t: float) -> Dict[str, Any]:
            captured["anthropic"] = payload
            self.assertIn("x-api-key", headers)
            return {
                "model": "claude-sonnet-4-20250514",
                "content": [
                    {"type": "text", "text": "Checking topology"},
                    {"type": "tool_use", "id": "toolu_1", "name": "inspect_component_topology", "input": {"designators": ["R2"]}},
                ],
                "usage": {"input_tokens": 200, "output_tokens": 40},
            }

        def fake_gemini(url: str, headers: Dict[str, str], payload: Dict[str, Any], _t: float) -> Dict[str, Any]:
            captured["gemini"] = payload
            self.assertNotIn("key=", url)
            self.assertEqual(headers.get("x-goog-api-key"), "fake-gem-key")
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "functionCall": {"name": "lookup_basic_parts", "args": {"category": "R", "package": "0603", "value": "10K"}},
                                    "thoughtSignature": "sig-abc-123",
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 90, "candidatesTokenCount": 25, "totalTokenCount": 115},
            }

        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "analyze"},
        ]

        c_oai = LLMClient("deepseek", api_key="sk-test", http_post=fake_openai)
        r_oai = c_oai.chat_with_tools(msgs, AGENT_TOOLS)
        self.assertEqual(r_oai.tool_calls[0].name, "optimize_bom_quote")
        self.assertEqual(r_oai.tool_calls[0].arguments["qty"], 5)
        self.assertEqual(r_oai.total_tokens, 150)
        self.assertEqual(r_oai.reasoning_content, "checking BOM quote first")
        self.assertNotIn("max_tokens", captured["openai"])

        # Second turn back to OpenAI-compatible thinking models must echo reasoning_content
        oai_msgs2 = msgs + [
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": r_oai.reasoning_content,
                "tool_calls": [{"id": "call_1", "name": "optimize_bom_quote", "arguments": {"qty": 5}}],
            },
            {"role": "tool", "tool_call_id": "call_1", "name": "optimize_bom_quote", "content": "{}"},
        ]
        c_oai.chat_with_tools(oai_msgs2, AGENT_TOOLS)
        asst_turn = next(m for m in captured["openai"]["messages"] if m["role"] == "assistant")
        self.assertEqual(asst_turn["reasoning_content"], "checking BOM quote first")

        c_ant = LLMClient("anthropic", api_key="sk-ant", http_post=fake_anthropic)
        r_ant = c_ant.chat_with_tools(msgs, AGENT_TOOLS)
        self.assertEqual(r_ant.tool_calls[0].name, "inspect_component_topology")
        self.assertEqual(r_ant.tool_calls[0].arguments["designators"], ["R2"])
        self.assertIn("system", captured["anthropic"])
        self.assertEqual(captured["anthropic"]["max_tokens"], 8192)

        c_gem = LLMClient("google", api_key="fake-gem-key", http_post=fake_gemini)
        r_gem = c_gem.chat_with_tools(msgs, AGENT_TOOLS)
        self.assertEqual(r_gem.tool_calls[0].name, "lookup_basic_parts")
        self.assertEqual(r_gem.tool_calls[0].arguments["value"], "10K")
        self.assertEqual(r_gem.raw_parts[0]["thoughtSignature"], "sig-abc-123")
        self.assertIn("systemInstruction", captured["gemini"])
        self.assertNotIn("maxOutputTokens", captured["gemini"]["generationConfig"])

        # Second turn back to Gemini must preserve thoughtSignature verbatim
        msgs2 = msgs + [
            {"role": "assistant", "content": "", "tool_calls": [{"id": "gem_call_0", "name": "lookup_basic_parts", "arguments": {"value": "10K"}}], "_provider_parts": r_gem.raw_parts},
            {"role": "tool", "tool_call_id": "gem_call_0", "name": "lookup_basic_parts", "content": "{\"matches\": []}"},
        ]
        c_gem.chat_with_tools(msgs2, AGENT_TOOLS)
        model_turn = next(c for c in captured["gemini"]["contents"] if c["role"] == "model")
        self.assertEqual(model_turn["parts"][0]["thoughtSignature"], "sig-abc-123")


class TestSMTToolCallingAgent(unittest.TestCase):
    def _sample_board_with_conflict_and_traps(self) -> List[ComponentRecord]:
        return [
            # MOSFET driven by ESP32 PWM1, with R2 gate pulldown (Value=10K vs stale MPN 47R!)
            ComponentRecord(
                designator="Q1",
                lcsc_id="C479060",
                mpn="AO3416",
                footprint="SOT-23-3L",
                part_class="extended",
                mount_type="smd",
                side="top",
                pin_count=3,
                pin_names={"1": "G", "2": "S", "3": "D"},
                pin_nets={"1": "PWM1", "2": "GND", "3": "M1_NEG"},
            ),
            ComponentRecord(
                designator="R2",
                lcsc_id="",
                value="10K",
                comment="10K",
                mpn="0603WAF470JT5E",  # 47 ohm stale copy-paste MPN!
                footprint="R0603",
                part_class="unknown",
                mount_type="smd",
                side="top",
                pin_count=2,
                pin_nets={"1": "PWM1", "2": "GND"},
            ),
            # Ordinary extended 0603 1nF cap on 3.3V rail -> safe green replacement
            ComponentRecord(
                designator="C1",
                lcsc_id="C100040",
                value="1nF",
                mpn="CC0603KRX7R9BB102",
                footprint="C0603",
                part_class="extended",
                mount_type="smd",
                side="top",
                pin_count=2,
                voltage_rating_v=50.0,
                pin_nets={"1": "+3V3", "2": "GND"},
            ),
            # Bottom nav LED -> keeps layout, top_only + manual bottom LED
            ComponentRecord(
                designator="LED2",
                lcsc_id="",
                comment="LED_0805-R",
                footprint="LED_0805",
                part_class="unknown",
                mount_type="smd",
                side="bottom",
                mid_x_mm=10.0,
                mid_y_mm=10.0,
                pin_count=2,
                pin_names={"1": "C", "2": "A"},
                pin_nets={"1": "GND", "2": "LED_DRV"},
            ),
            # High-voltage unknown VIN 35V cap -> must stay redline protected!
            ComponentRecord(
                designator="C4",
                lcsc_id="C6119901",
                value="22uF",
                mpn="CGA0805X5R226M350MT",
                footprint="C0805",
                part_class="extended",
                mount_type="smd",
                side="top",
                pin_count=2,
                voltage_rating_v=35.0,
                pin_nets={"1": "VIN", "2": "GND"},
            ),
        ]

    def test_local_topology_extracts_mosfet_gate_pulldown_context(self) -> None:
        comps = self._sample_board_with_conflict_and_traps()
        topo = extract_local_topology(comps, ["R2"])
        self.assertEqual(len(topo["inspected"]), 1)
        r2 = topo["inspected"][0]
        pwm_conn = next(c for c in r2["connections"] if c["net"] == "PWM1")
        self.assertTrue(any(p["designator"] == "Q1" and p["pin_name"] == "G" for p in pwm_conn["peers"]))

    def test_multi_turn_agent_resolves_conflict_and_passes_audit(self) -> None:
        comps = self._sample_board_with_conflict_and_traps()
        turn_idx = {"n": 0}

        def scripted_llm(_url: str, _headers: Dict[str, str], payload: Dict[str, Any], _t: float) -> Dict[str, Any]:
            turn_idx["n"] += 1
            n = turn_idx["n"]
            if n == 1:
                return {
                    "model": "mock-gpt",
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {"id": "c1", "type": "function", "function": {"name": "optimize_bom_quote", "arguments": json.dumps({"qty": 5})}},
                                {"id": "c2", "type": "function", "function": {"name": "check_flip_space", "arguments": "{}"}},
                            ],
                        }
                    }],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                }
            if n == 2:
                return {
                    "model": "mock-gpt",
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {"id": "c3", "type": "function", "function": {"name": "inspect_component_topology", "arguments": json.dumps({"designators": ["R2", "LED2"]})}},
                                {"id": "c4", "type": "function", "function": {"name": "lookup_basic_parts", "arguments": json.dumps({"category": "R", "package": "0603", "value": "10K"})}},
                            ],
                        }
                    }],
                    "usage": {"prompt_tokens": 180, "completion_tokens": 30, "total_tokens": 210},
                }
            # Turn 3: submit grounded, safe final decision
            decision = {
                "recommended_assembly_side": "top_only",
                "recommended_mode": "economic",
                "apply_tiers": ["green", "yellow", "blue"],
                "manual_bindings": [
                    {
                        "designators": ["R2"],
                        "lcsc_id": "C25804",
                        "reason": "R2 接在 Q1 (AO3416) 栅极 PWM1 与 GND 间作下拉电阻，确认应为 10K (C25804) 而非 47Ω",
                    }
                ],
                "blocked_redline_designators": ["C4"],
                "flip_recommendation": "LED2 为无人机底面指示灯，尊重原结构不翻面，选择只贴顶层+背面手焊解锁经济型。",
                "engineering_summary": "推荐只贴顶层+经济型；R2 按网表拓扑确认绑定 C25804 (10K)；C4 位于未知 VIN 轨保持 35V 原耐压不降级。",
            }
            return {
                "model": "mock-gpt",
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "c5", "type": "function", "function": {"name": "submit_final_decision", "arguments": json.dumps(decision, ensure_ascii=False)}}
                        ],
                    }
                }],
                "usage": {"prompt_tokens": 240, "completion_tokens": 90, "total_tokens": 330},
            }

        client = LLMClient("deepseek", model="mock-gpt", api_key="sk-mock", http_post=scripted_llm)
        result = run_smt_agent(
            components=comps,
            llm_client=client,
            board_label="E1_Mini_Drone_Test",
            qty=5,
            catalog=PartCatalog.load_default(),
        )
        self.assertEqual(result.turns_used, 3)
        self.assertEqual(len(result.tool_trace), 5)
        self.assertEqual(result.total_tokens, 660)
        self.assertTrue(result.audit.passed, f"Unexpected audit issues: {result.audit.issues}")
        self.assertIsNotNone(result.decision)
        self.assertEqual(result.decision["recommended_assembly_side"], "top_only")
        self.assertEqual(result.decision["manual_bindings"][0]["lcsc_id"], "C25804")

    def test_auditor_catches_hallucinated_lcsc_and_illegal_double_side_economic(self) -> None:
        comps = self._sample_board_with_conflict_and_traps()

        def bad_llm(_url: str, _headers: Dict[str, str], _payload: Dict[str, Any], _t: float) -> Dict[str, Any]:
            bad_decision = {
                "recommended_assembly_side": "both",
                "recommended_mode": "economic",  # Illegal on double-sided board!
                "apply_tiers": ["green"],
                "manual_bindings": [
                    {"designators": ["R2"], "lcsc_id": "C999888777", "reason": "fabricated"},
                    {"designators": ["C4"], "lcsc_id": "C45783", "reason": "unsafe 25V on unknown VIN"},
                ],
                "blocked_redline_designators": [],
                "engineering_summary": "bad",
            }
            return {
                "model": "bad-llm",
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {"id": "c_bad", "type": "function", "function": {"name": "submit_final_decision", "arguments": json.dumps(bad_decision)}}
                        ],
                    }
                }],
            }

        client = LLMClient("openai", model="bad-llm", api_key="sk-mock", http_post=bad_llm)
        res = run_smt_agent(components=comps, llm_client=client, board_label="BadTest", qty=5)
        self.assertFalse(res.audit.passed)
        self.assertIn("C999888777", res.audit.hallucinated_lcsc_ids)
        self.assertTrue(any("C4" in v for v in res.audit.redline_violations))
        self.assertTrue(any("both + economic" in v for v in res.audit.redline_violations))

    def test_cli_agent_and_providers_subcommands_parse(self) -> None:
        parser = build_parser()
        ns_prov = parser.parse_args(["providers", "--json"])
        self.assertEqual(ns_prov.command, "providers")
        ns_agent = parser.parse_args(
            ["agent", "--provider", "deepseek", "--bom", "dummy.csv", "--qty", "2", "--prompt", "省到最便宜"]
        )
        self.assertEqual(ns_agent.command, "agent")
        self.assertEqual(ns_agent.provider, "deepseek")
        self.assertEqual(ns_agent.qty, 2)


if __name__ == "__main__":
    unittest.main()
