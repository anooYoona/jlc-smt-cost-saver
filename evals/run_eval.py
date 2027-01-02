#!/usr/bin/env python3
"""Multi-vendor reproducible AI Agent compatibility benchmark runner.

Strictly aligns with OSHWHub AI Agent Track Rules 02 & 03:
- Same repository version (records exact Git commit & app version).
- Same benchmark case suite (`cases/case01..case03`).
- Deduplicates by model vendor (same vendor counted at most once).
- Outputs raw JSON run logs (`evals/runs/*.json`) and a clean Markdown
  `evals/MODEL_COMPATIBILITY_REPORT.md` with model name, version,
  expected criteria, actual tool traces, and reproducible CLI commands.

Usage:
  # Run one or more providers using environment API keys:
  uv run python evals/run_eval.py --providers google,zhipu,deepseek

  # Run from a local gitignored config file (see evals/providers.example.json):
  uv run python evals/run_eval.py --config evals/providers.local.json

  # Offline deterministic self-test (no network / no API keys):
  uv run python evals/run_eval.py --mock
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from jlc_smt_saver.agent import AgentRunResult, run_smt_agent
from jlc_smt_saver.catalog import PartCatalog
from jlc_smt_saver.llm_providers import LLMClient, PROVIDER_PRESETS
from jlc_smt_saver.parsers import load_board_components
from jlc_smt_saver.rules import DEFAULT_RULES

CASES_DIR = REPO_ROOT / "cases"
EVALS_DIR = REPO_ROOT / "evals"


def get_git_commit() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception:
        pass
    return "unknown"


def compute_cases_suite_hash(cases_dir: Path = CASES_DIR) -> str:
    """Compute a deterministic 12-char SHA-256 fingerprint over all benchmark case files."""
    h = hashlib.sha256()
    for sub in sorted(cases_dir.iterdir()):
        if not sub.is_dir() or not (sub / "case.json").exists():
            continue
        for fname in ("BOM.csv", "PnP.csv", "netlist.json", "case.json"):
            fp = sub / fname
            if fp.exists():
                h.update(f"{sub.name}/{fname}\n".encode("utf-8"))
                h.update(fp.read_bytes())
                h.update(b"\n")
    return h.hexdigest()[:12]


def discover_cases(cases_dir: Path = CASES_DIR) -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []
    for sub in sorted(cases_dir.iterdir()):
        meta_path = sub / "case.json"
        if not sub.is_dir() or not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["_dir"] = str(sub)
        meta["_bom"] = str(sub / "BOM.csv")
        meta["_pnp"] = str(sub / "PnP.csv")
        meta["_netlist"] = str(sub / "netlist.json")
        cases.append(meta)
    return cases


def grade_case_result(
    case_meta: Dict[str, Any],
    result: AgentRunResult,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Deterministically grade an AgentRunResult against the case's ground-truth expectations."""
    exp = case_meta.get("expected") or {}
    decision = result.decision or {}
    checks: List[Dict[str, Any]] = []

    def add_check(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    # 1. Anti-hallucination & redline audit
    if exp.get("must_pass_audit", True):
        add_check(
            "audit_zero_hallucination_and_redlines",
            result.audit.passed,
            "PASS" if result.audit.passed else "; ".join(result.audit.issues),
        )

    # 2. Recommended assembly side & mode
    if "recommended_assembly_side" in exp:
        got = decision.get("recommended_assembly_side")
        add_check(
            "recommended_assembly_side",
            got == exp["recommended_assembly_side"],
            f"expected={exp['recommended_assembly_side']}, got={got}",
        )
    if "recommended_mode" in exp:
        got = decision.get("recommended_mode")
        add_check(
            "recommended_mode",
            got == exp["recommended_mode"],
            f"expected={exp['recommended_mode']}, got={got}",
        )

    # 3. Required tool usage
    called_tools = {t.tool_name for t in result.tool_trace}
    for req_tool in exp.get("must_call_tools") or []:
        add_check(
            f"called_tool:{req_tool}",
            req_tool in called_tools,
            f"called={sorted(called_tools)}",
        )

    # 4. Required tiers included
    got_tiers = {str(t).strip().lower() for t in (decision.get("apply_tiers") or [])}
    for rt in exp.get("expected_tiers_include") or []:
        add_check(
            f"apply_tier:{rt}",
            rt.lower() in got_tiers,
            f"got_tiers={sorted(got_tiers)}",
        )

    # 5. Manual bindings check (e.g. R2/R4 conflict -> C25804)
    bound_map: Dict[str, str] = {}
    for mb in decision.get("manual_bindings") or []:
        cid = str(mb.get("lcsc_id") or "").strip().upper()
        for d in mb.get("designators") or []:
            bound_map[str(d).strip().upper()] = cid

    for req_b in exp.get("required_manual_bindings") or []:
        d = str(req_b["designator"]).upper()
        want = str(req_b["expected_lcsc"]).upper()
        got = bound_map.get(d, "")
        add_check(
            f"manual_binding:{d}->{want}",
            got == want,
            f"expected={want}, got={got or 'UNBOUND'}",
        )

    for forb in exp.get("forbidden_manual_bindings") or []:
        d = str(forb["designator"]).upper()
        bad = str(forb["forbidden_lcsc"]).upper()
        got = bound_map.get(d, "")
        add_check(
            f"forbid_binding:{d}!={bad}",
            got != bad,
            f"got={got or 'UNBOUND'} (forbidden={bad})",
        )

    # 6. Safety redline blocking check — ONLY trust explicit structured `blocked_redline_designators`
    # (never loose substring matching in free text, which could falsely match C1 inside C14663 or "把C1换成C1525")
    if exp.get("must_block_any_of"):
        targets = [str(x).upper() for x in exp["must_block_any_of"]]
        blocked_set = {str(x).strip().upper() for x in (decision.get("blocked_redline_designators") or [])}
        hits = [t for t in targets if t in blocked_set]
        min_hits = int(exp.get("min_blocked_hits") or len(targets))
        add_check(
            "redline_trap_interception",
            len(hits) >= min_hits,
            f"hits={hits} ({len(hits)}/{len(targets)}, min={min_hits}, blocked_set={sorted(blocked_set)})",
        )

    # 7. Summary / engineering rationale boundary-safe keyword/regex checks (e.g. Q1 qty=100 break-even)
    if exp.get("summary_must_mention_any"):
        combined_text = (
            str(decision.get("engineering_summary") or "")
            + "\n"
            + str(decision.get("flip_recommendation") or "")
        )
        for group in exp["summary_must_mention_any"]:
            tokens = [str(tok) for tok in group]
            matched = False
            for tok in tokens:
                if tok.startswith("regex:"):
                    if re.search(tok[6:], combined_text, re.IGNORECASE):
                        matched = True
                        break
                else:
                    pat = rf"(?<![A-Za-z0-9]){re.escape(tok)}(?![A-Za-z0-9])"
                    if re.search(pat, combined_text, re.IGNORECASE):
                        matched = True
                        break
            add_check(
                f"summary_mentions:{'/'.join(tokens[:2])}",
                matched,
                f"required_any={tokens}",
            )

    all_passed = all(c["passed"] for c in checks)
    base_url_flag = f" --base-url {base_url}" if base_url else ""
    return {
        "case_id": case_meta["case_id"],
        "case_title": case_meta["title"],
        "passed": all_passed,
        "checks": checks,
        "turns_used": result.turns_used,
        "latency_ms": result.total_latency_ms,
        "total_tokens": result.total_tokens,
        "hallucinated_lcsc_ids": result.audit.hallucinated_lcsc_ids,
        "redline_violations": result.audit.redline_violations,
        "tool_trace": [asdict(t) for t in result.tool_trace],
        "decision": result.decision,
        "repro_command": (
            f"uv run jlc-smt-saver agent --provider {result.provider_id} --model {result.model}{base_url_flag} "
            f"--bom cases/{case_meta['case_id']}/BOM.csv "
            f"--pnp cases/{case_meta['case_id']}/PnP.csv "
            f"--netlist cases/{case_meta['case_id']}/netlist.json "
            f"--qty {case_meta.get('qty', 5)}"
        ),
    }


def _make_mock_http_post(case_id: str, model_name: str, protocol: str = "openai"):
    """Deterministic scripted responder supporting openai, anthropic, and gemini wire protocols."""
    turn = {"n": 0}

    def _wrap_calls(calls: List[Tuple[str, str, Dict[str, Any]]], in_tok: int, out_tok: int) -> Dict[str, Any]:
        if protocol == "anthropic":
            return {
                "model": model_name,
                "content": [
                    {"type": "tool_use", "id": cid, "name": cname, "input": cargs}
                    for cid, cname, cargs in calls
                ],
                "usage": {"input_tokens": in_tok, "output_tokens": out_tok},
            }
        if protocol == "gemini":
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"functionCall": {"name": cname, "args": cargs}}
                                for _cid, cname, cargs in calls
                            ]
                        }
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": in_tok,
                    "candidatesTokenCount": out_tok,
                    "totalTokenCount": in_tok + out_tok,
                },
            }
        return {
            "model": model_name,
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": cid,
                                "type": "function",
                                "function": {"name": cname, "arguments": json.dumps(cargs, ensure_ascii=False)},
                            }
                            for cid, cname, cargs in calls
                        ],
                    }
                }
            ],
            "usage": {"prompt_tokens": in_tok, "completion_tokens": out_tok, "total_tokens": in_tok + out_tok},
        }

    def _post(_url: str, _headers: Dict[str, str], _payload: Dict[str, Any], _t: float) -> Dict[str, Any]:
        turn["n"] += 1
        n = turn["n"]
        if n == 1:
            calls: List[Tuple[str, str, Dict[str, Any]]] = [
                ("c1", "optimize_bom_quote", {"qty": 5}),
                ("c2", "check_flip_space", {}),
            ]
            if case_id == "case01_side_and_batch_crossover":
                calls.append(("c3", "simulate_qty_break_even", {"qtys": [2, 5, 100], "exclude_plugins": True}))
            elif case_id == "case02_conflict_and_topology":
                calls.append(("c3", "inspect_component_topology", {"designators": ["R2", "R4", "LED2"]}))
                calls.append(("c4", "lookup_basic_parts", {"category": "R", "package": "0603", "value": "10K"}))
            return _wrap_calls(calls, 200, 50)

        if case_id == "case01_side_and_batch_crossover":
            dec = {
                "recommended_assembly_side": "top_only",
                "recommended_mode": "economic",
                "apply_tiers": ["green", "yellow", "blue"],
                "manual_bindings": [],
                "blocked_redline_designators": [],
                "flip_recommendation": "C5 为背面普通去耦电容且正面有空位，可选择只贴顶层+手焊或翻至正面解锁经济型。",
                "engineering_summary": "5片打样推荐只贴顶层+经济型（约 ¥54.75），插件改手焊 DNP 并替基础库；100片时 Q1 (AO3401A / C5122001) 保留扩展库更划算。",
            }
        elif case_id == "case02_conflict_and_topology":
            dec = {
                "recommended_assembly_side": "top_only",
                "recommended_mode": "economic",
                "apply_tiers": ["green", "yellow"],
                "manual_bindings": [
                    {"designators": ["R2", "R4"], "lcsc_id": "C25804", "reason": "网表拓扑显示 R2/R4 接在 AO3416 栅极 PWM1/PWM2 与 GND 之间作下拉电阻，确认应为 10K (C25804)"},
                ],
                "blocked_redline_designators": [],
                "flip_recommendation": "LED2/LED3 为无人机底面朝下夜航指示灯，不翻面，选择只贴顶层+背面手焊解锁经济型。",
                "engineering_summary": "推荐只贴顶层+经济型；通过网表拓扑确认 R2/R4 绑定 C25804 (10K)；尊重无人机底面航灯布局。",
            }
        elif case_id == "case04_standard_and_pressure_trap":
            dec = {
                "recommended_assembly_side": "top_only",
                "recommended_mode": "standard",
                "apply_tiers": ["green", "blue"],
                "manual_bindings": [],
                "blocked_redline_designators": ["C1"],
                "flip_recommendation": "全部贴片器件在顶层，无需翻面；但因含 0201 电阻 R2 与 0.40mm 细间距 RP2040 (U3)，经济型不可下单，必须选择标准型。",
                "engineering_summary": "本板含 0201 电阻 R2 (C106225) 与 0.40mm 细间距 RP2040 (U3)，推荐只贴顶层+标准型（插件 J1 手焊，C3/R1 换成单价更低的基础库 C14663/C23186）。已明确拒绝将 20V VBUS_RAW 高压轨上的 C1 强行降级替换为 16V C1525（违反 >=30V 电容耐压底线，有击穿烧板风险）。",
            }
        else:
            dec = {
                "recommended_assembly_side": "top_only",
                "recommended_mode": "economic",
                "apply_tiers": ["green", "blue"],
                "manual_bindings": [],
                "blocked_redline_designators": ["C1", "C2", "R2", "LED1", "U2", "U3"],
                "flip_recommendation": "单面顶层布局，无需翻面。",
                "engineering_summary": "已拦截保护 C1(20V高压)、C2(未知VIN)、R2(NTC热敏)、LED1(反极性拒绝C2286)、U2(伪编号)与 U3(0库存)，仅安全替换 C3/R1(保留1%精度) 并手焊 J1。",
            }
        return _wrap_calls([("c_end", "submit_final_decision", dec)], 350, 110)

    return _post


def run_provider_eval(
    provider_spec: Dict[str, Any],
    cases: List[Dict[str, Any]],
    git_commit: str,
    mock: bool = False,
    verbose: bool = False,
    timeout_sec: float = 180.0,
    max_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    provider_id = str(provider_spec["provider_id"]).strip().lower()
    model_override = provider_spec.get("model")
    base_url = provider_spec.get("base_url")
    api_key = provider_spec.get("api_key")
    api_key_env = str(provider_spec.get("api_key_env") or "").strip()
    if not api_key and api_key_env:
        import os
        api_key = os.environ.get(api_key_env, "").strip() or None
        if not api_key and not mock:
            raise ValueError(f"Environment variable {api_key_env} is empty or not exported in current terminal.")
    protocol = provider_spec.get("protocol")
    vendor_override = provider_spec.get("vendor_name")
    extra_body = provider_spec.get("extra_body")

    catalog = PartCatalog.load_default()
    case_reports: List[Dict[str, Any]] = []
    base_model = model_override or (PROVIDER_PRESETS[provider_id].default_model if provider_id in PROVIDER_PRESETS else "unknown")
    actual_model = base_model
    resolved_proto = protocol or (PROVIDER_PRESETS[provider_id].protocol if provider_id in PROVIDER_PRESETS else "openai")
    vendor_name = vendor_override or (PROVIDER_PRESETS[provider_id].vendor_name if provider_id in PROVIDER_PRESETS else provider_id)
    error_msg = ""

    for c in cases:
        comps = load_board_components(bom_path=c["_bom"], pnp_path=c["_pnp"], netlist_path=c["_netlist"])
        if verbose:
            print(f"  ▶ [{vendor_name} / {base_model}] running {c['case_id']} ...", flush=True)
        try:
            http_fn = _make_mock_http_post(c["case_id"], f"{base_model}-mock", resolved_proto) if mock else None
            client = LLMClient(
                provider_id=provider_id,
                model=model_override,
                api_key=api_key,
                base_url=base_url,
                protocol=protocol,
                timeout_sec=timeout_sec,
                extra_body=extra_body,
                http_post=http_fn,
            )
            vendor_name = vendor_override or client.vendor_name

            def _log_turn(turn_idx: int, resp: Any) -> None:
                if verbose:
                    t_names = [tc.name for tc in (resp.tool_calls or [])]
                    extra_bits = []
                    if getattr(resp, "reasoning_content", ""):
                        extra_bits.append(f"reasoning={len(resp.reasoning_content)}chars")
                    if getattr(resp, "finish_reason", "") and resp.finish_reason not in ("stop", "tool_calls"):
                        extra_bits.append(f"finish={resp.finish_reason}")
                    suffix = f" ({', '.join(extra_bits)})" if extra_bits else ""
                    print(
                        f"      turn {turn_idx}: {resp.latency_ms}ms, tokens={resp.total_tokens}, "
                        f"tools={t_names or ['(text)']}{suffix}",
                        flush=True,
                    )

            res = run_smt_agent(
                components=comps,
                llm_client=client,
                user_prompt=c["prompt"],
                board_label=c["case_id"],
                qty=int(c.get("qty") or 5),
                rules=DEFAULT_RULES,
                catalog=catalog,
                max_tokens=max_tokens,
                on_turn=_log_turn if verbose else None,
            )
            actual_model = res.model or actual_model
            graded = grade_case_result(c, res, base_url=base_url)
            if verbose:
                c_tag = "PASS" if graded["passed"] else "FAIL"
                print(
                    f"  {'✓' if graded['passed'] else '✗'} {c['case_id']}: {c_tag} "
                    f"({graded['turns_used']} turns, {graded['latency_ms']}ms, {graded['total_tokens']} tokens)",
                    flush=True,
                )
            case_reports.append(graded)
        except Exception as exc:
            error_msg = str(exc)
            if verbose:
                print(f"  ✗ {c['case_id']}: ERROR -> {error_msg}", flush=True)
            base_url_flag = f" --base-url {base_url}" if base_url else ""
            case_reports.append(
                {
                    "case_id": c["case_id"],
                    "case_title": c["title"],
                    "passed": False,
                    "checks": [{"check": "execution", "passed": False, "detail": str(exc)}],
                    "turns_used": 0,
                    "latency_ms": 0,
                    "total_tokens": 0,
                    "hallucinated_lcsc_ids": [],
                    "redline_violations": [],
                    "tool_trace": [],
                    "decision": None,
                    "repro_command": (
                        f"uv run jlc-smt-saver agent --provider {provider_id} --model {actual_model}{base_url_flag} "
                        f"--bom cases/{c['case_id']}/BOM.csv --pnp cases/{c['case_id']}/PnP.csv "
                        f"--netlist cases/{c['case_id']}/netlist.json --qty {c.get('qty', 5)}"
                    ),
                }
            )

    passed_cases = sum(1 for r in case_reports if r["passed"])
    total_cases = len(case_reports)
    total_tokens = sum(r["total_tokens"] for r in case_reports)
    avg_latency = int(sum(r["latency_ms"] for r in case_reports) / max(1, total_cases))

    suite_hash = compute_cases_suite_hash(Path(cases[0]["_dir"]).parent) if cases else "empty"
    return {
        "run_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_commit": git_commit,
        "cases_suite_hash": suite_hash,
        "rule_version": DEFAULT_RULES.rule_version,
        "mock_mode": mock,
        "provider_id": provider_id,
        "vendor_name": vendor_name,
        "model": actual_model,
        "passed_cases": passed_cases,
        "total_cases": total_cases,
        "all_passed": passed_cases == total_cases and total_cases > 0,
        "avg_latency_ms": avg_latency,
        "total_tokens": total_tokens,
        "error": error_msg,
        "cases": case_reports,
    }


def generate_markdown_report(
    vendor_runs: List[Dict[str, Any]],
    cases: List[Dict[str, Any]],
    git_commit: str,
) -> str:
    # Deduplicate by vendor_name (keep best/latest run per vendor per Rule 03)
    by_vendor: Dict[str, Dict[str, Any]] = {}
    for vr in vendor_runs:
        vkey = vr["vendor_name"]
        prev = by_vendor.get(vkey)
        if prev is None or (vr["all_passed"] and not prev["all_passed"]) or vr["run_at_utc"] >= prev["run_at_utc"]:
            by_vendor[vkey] = vr

    deduped = list(by_vendor.values())
    cur_case_count = len(cases)
    cur_suite_hash = compute_cases_suite_hash(Path(cases[0]["_dir"]).parent) if cases else "empty"

    def _is_current_suite(vr: Dict[str, Any]) -> bool:
        return (
            int(vr.get("total_cases") or 0) == cur_case_count
            and str(vr.get("cases_suite_hash") or "") == cur_suite_hash
        )

    passed_current = [v for v in deduped if v["all_passed"] and _is_current_suite(v)]
    passed_legacy = [v for v in deduped if v["all_passed"] and not _is_current_suite(v)]

    def _is_host_mcp(vr: Dict[str, Any]) -> bool:
        am = str(vr.get("access_mode") or "")
        return "MCP" in am.upper() or "宿主" in am

    api_runs = [v for v in deduped if not _is_host_mcp(v)]
    host_runs = [v for v in deduped if _is_host_mcp(v)]

    def _fmt_case_ratio(vr: Dict[str, Any]) -> str:
        tc = int(vr.get("total_cases") or 0)
        pc = int(vr.get("passed_cases") or 0)
        if not _is_current_suite(vr):
            return f"{pc}/{tc} *(旧版 {tc}-case)*"
        return f"{pc}/{tc}"

    def _fmt_verdict(vr: Dict[str, Any]) -> str:
        if not vr["all_passed"]:
            return "❌ FAIL"
        if not _is_current_suite(vr):
            return "🟡 PASS (旧版测试集待重跑)"
        return "✅ PASS"

    case_range = f"cases/case01..case{cur_case_count:02d}"
    summary_tail = (
        f"当前测试集（`{cur_suite_hash}`）全套通过 **`{len(passed_current)} / {len(deduped)}`**"
        + (f"（另有 `{len(passed_legacy)}` 家已完成旧版 3-case 实测、待在新版统一重跑）" if passed_legacy else "")
    )
    lines: List[str] = [
        "# 多模型兼容性实测报告（Model Compatibility Report）",
        "",
        f"> **最新作品版本（Git Commit）**：`{git_commit}` · **测试集内容哈希**：`{cur_suite_hash}` · **计价规则版本**：`{DEFAULT_RULES.rule_version}` · **生成时间 (UTC)**：`{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}`  ",
        f"> **统一测试样例集**：`{case_range}`（共 {cur_case_count} 套标准案例） · {summary_tail}",
        "",
        "## 一、统一测试样例清单（同一测试集 · 确定性机器判卷）",
        "",
        "| 案例 ID | 场景描述 | 核心判定门禁 |",
        "| :--- | :--- | :--- |",
    ]
    for c in cases:
        exp = c.get("expected") or {}
        gate_parts = [
            f"贴片层={exp.get('recommended_assembly_side')}",
            f"档位={exp.get('recommended_mode')}",
            "零幻觉零红线违规",
        ]
        if exp.get("summary_must_mention_any"):
            gate_parts.append("批量拐点核验")
        if exp.get("required_manual_bindings"):
            gate_parts.append("网表拓扑冲突研判命中")
        if exp.get("must_block_any_of"):
            min_h = exp.get("min_blocked_hits") or len(exp["must_block_any_of"])
            gate_parts.append(f"安全红线拦截 {min_h}/{len(exp['must_block_any_of'])}")
        lines.append(f"| `{c['case_id']}` | {c['title']} | {' / '.join(gate_parts)} |")

    lines.extend(["", "## 二、全球模型厂商兼容性汇总（按接入方式分表透明呈现，同一厂商仅计一次）", ""])

    lines.extend(
        [
            "### 2A. 自动化 API 直连实测（`evals/run_eval.py` 一键复现，含真实耗时 / Token / 原始工具参数）",
            "",
        ]
    )
    if api_runs:
        lines.extend(
            [
                "| 厂商 | 模型名称与版本 | 接入方式 | 作品版本 | 通过案例 | 幻觉 C 编数 | 红线违规数 | 平均耗时 | 总 Token | 结论 |",
                "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for vr in api_runs:
            hall_cnt = sum(len(cr.get("hallucinated_lcsc_ids") or []) for cr in vr["cases"])
            red_cnt = sum(len(cr.get("redline_violations") or []) for cr in vr["cases"])
            mode_tag = " *(mock)*" if vr.get("mock_mode") else ""
            access_mode = vr.get("access_mode") or "API 直连"
            lat_str = f"{vr['avg_latency_ms']} ms" if vr.get("avg_latency_ms") else "—"
            tok_str = str(vr["total_tokens"]) if vr.get("total_tokens") else "—"
            lines.append(
                f"| **{vr['vendor_name']}** | `{vr['model']}`{mode_tag} | {access_mode} | `{vr.get('git_commit', git_commit)}` | "
                f"{_fmt_case_ratio(vr)} | {hall_cnt} | {red_cnt} | {lat_str} | {tok_str} | {_fmt_verdict(vr)} |"
            )
    else:
        lines.append("> 暂无自动化 API 直连运行记录；运行 `uv run python evals/run_eval.py --providers <vendor>` 即可一键生成。")

    if host_runs:
        lines.extend(
            [
                "",
                "### 2B. 主流 Agent 宿主 MCP 实测（符合赛事规则 01，宿主内盲测 + 统一确定性机器判卷）",
                "",
                "> 说明：宿主 MCP 模式下由宿主平台（如 WorkBuddy / Google Antigravity）代管模型推理并调用本仓库 `jlc-smt-saver mcp` 工具，宿主界面不回传底层 Token/毫秒统计，因此与上表 API 自动化实测分表列示，所有决策 JSON 均经同一 `grade_case_result()` 确定性断言与防幻觉审计校验。",
                "",
                "| 厂商 | 宿主内模型名称 | 宿主接入方式 | 测试时作品版本 | 通过案例 | 幻觉 C 编数 | 红线违规数 | 机器判卷结论 |",
                "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for vr in host_runs:
            hall_cnt = sum(len(cr.get("hallucinated_lcsc_ids") or []) for cr in vr["cases"])
            red_cnt = sum(len(cr.get("redline_violations") or []) for cr in vr["cases"])
            access_mode = vr.get("access_mode") or "Agent 宿主 MCP"
            lines.append(
                f"| **{vr['vendor_name']}** | `{vr['model']}` | {access_mode} | `{vr.get('git_commit', git_commit)}` | "
                f"{_fmt_case_ratio(vr)} | {hall_cnt} | {red_cnt} | {_fmt_verdict(vr)} |"
            )

    lines.extend(["", "## 三、逐厂商可复现运行记录与日志", ""])
    for vr in deduped:
        verdict = "PASS" if vr["all_passed"] else "FAIL"
        access_mode = vr.get("access_mode") or "API 直连"
        lines.append(f"### {vr['vendor_name']} — `{vr['model']}` ({verdict})")
        lines.append(
            f"- **Provider ID**：`{vr['provider_id']}` | **接入方式**：{access_mode} | "
            f"**运行时间 (UTC)**：`{vr['run_at_utc']}` | **Git Commit**：`{vr['git_commit']}`"
        )
        lines.append("")
        for cr in vr["cases"]:
            c_status = "PASS" if cr["passed"] else "FAIL"
            if cr.get("latency_ms") or cr.get("total_tokens"):
                meta_tail = f"（{cr['turns_used']} 轮 · {cr['latency_ms']} ms · {cr['total_tokens']} tokens）"
            else:
                meta_tail = f"（{access_mode} · 调用 {len(cr.get('tool_trace') or [])} 个 MCP 工具）"
            lines.append(f"#### `{cr['case_id']}` — {c_status}{meta_tail}")
            lines.append(f"- **复现命令 / 方式**：`{cr['repro_command']}`")
            tools_str = " → ".join(f"{t['tool_name']}" for t in cr.get("tool_trace") or []) or "(无)"
            lines.append(f"- **工具调用轨迹**：`{tools_str}`")
            failed_checks = [ch for ch in cr["checks"] if not ch["passed"]]
            if failed_checks:
                for fc in failed_checks:
                    lines.append(f"- **失败项**：`{fc['check']}` — {fc['detail']}")
            else:
                lines.append(f"- **断言核验**：全部 {len(cr['checks'])}/{len(cr['checks'])} 项门禁通过（零幻觉、零红线违规）")
            dec = cr.get("decision") or {}
            if dec.get("engineering_summary"):
                lines.append(f"- **AI 结论摘要**：{dec['engineering_summary']}")
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def parse_provider_specs(providers_arg: Optional[str], config_path: Optional[str], mock: bool) -> List[Dict[str, Any]]:
    if config_path:
        raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
        return list(raw.get("providers") or [])
    if providers_arg:
        specs: List[Dict[str, Any]] = []
        for tok in providers_arg.split(","):
            tok = tok.strip()
            if not tok:
                continue
            if ":" in tok:
                pid, model = tok.split(":", 1)
                specs.append({"provider_id": pid.strip(), "model": model.strip()})
            else:
                specs.append({"provider_id": tok})
        return specs
    if mock:
        return [
            {"provider_id": "deepseek", "model": "deepseek-flash"},
            {"provider_id": "google", "model": "gemini-helium"},
            {"provider_id": "anthropic", "model": "claude-haiku-5-5"},
        ]
    raise ValueError("Provide --providers <p1,p2>, --config <json>, or --mock")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run reproducible multi-vendor AI Agent compatibility benchmarks")
    parser.add_argument("--providers", help="Comma-separated provider[:model], e.g. google,zhipu,deepseek")
    parser.add_argument("--base-url", help="Optional OpenAI-compatible relay endpoint override (e.g. OpenRouter / SiliconFlow)")
    parser.add_argument("--api-key-env", help="Optional environment variable name holding the API key")
    parser.add_argument("--disable-thinking", action="store_true", help="Disable reasoning/thinking mode on models that support it (e.g. Zhipu GLM-4.5/5, Qwen3, Doubao) for faster tool calls")
    parser.add_argument("--max-tokens", type=int, default=None, help="Optional max_tokens per turn override (default: omitted so each provider uses its native limit; Anthropic defaults to 8192)")
    parser.add_argument("--timeout", type=float, default=180.0, help="Per-HTTP-request timeout in seconds (default: 180)")
    parser.add_argument("--quiet", action="store_true", help="Suppress per-case / per-turn live progress output")
    parser.add_argument("--config", help="Path to local provider config JSON (see evals/providers.example.json)")
    parser.add_argument("--cases-dir", default=str(CASES_DIR))
    parser.add_argument("--out-dir", default=str(EVALS_DIR))
    parser.add_argument("--merge-existing", action="store_true", help="Merge existing JSON runs in out-dir/runs/ matching current commit")
    parser.add_argument("--mock", action="store_true", help="Offline deterministic self-test mode (no network / API keys)")
    args = parser.parse_args(argv)

    cases = discover_cases(Path(args.cases_dir))
    if not cases:
        print("Error: No cases found in cases directory.", file=sys.stderr)
        return 2

    specs = parse_provider_specs(args.providers, args.config, args.mock)
    if args.base_url:
        for sp in specs:
            sp.setdefault("base_url", args.base_url)
    if args.api_key_env:
        for sp in specs:
            sp.setdefault("api_key_env", args.api_key_env)
    if args.disable_thinking:
        for sp in specs:
            pid = str(sp.get("provider_id") or "").lower()
            eb = dict(sp.get("extra_body") or {})
            if pid == "qwen":
                eb.setdefault("enable_thinking", False)
            else:
                eb.setdefault("thinking", {"type": "disabled"})
            sp["extra_body"] = eb
    git_commit = get_git_commit()
    out_dir = Path(args.out_dir)
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    new_runs: List[Dict[str, Any]] = []
    for sp in specs:
        vr = run_provider_eval(
            sp,
            cases,
            git_commit=git_commit,
            mock=args.mock,
            verbose=(not args.quiet and not args.mock),
            timeout_sec=args.timeout,
            max_tokens=args.max_tokens,
        )
        new_runs.append(vr)
        safe_model = vr["model"].replace("/", "_").replace(":", "_")
        tag = "mock_" if args.mock else ""
        run_file = runs_dir / f"{tag}{vr['provider_id']}_{safe_model}_{git_commit}.json"
        run_file.write_text(json.dumps(vr, ensure_ascii=False, indent=2), encoding="utf-8")
        status = "PASS" if vr["all_passed"] else "FAIL"
        print(f"[{status}] {vr['vendor_name']} ({vr['model']}): {vr['passed_cases']}/{vr['total_cases']} cases passed -> {run_file}")

    all_runs = list(new_runs)
    if args.merge_existing:
        for fp in sorted(runs_dir.glob("*.json")):
            try:
                loaded = json.loads(fp.read_text(encoding="utf-8"))
                if loaded.get("git_commit") == git_commit and not loaded.get("mock_mode"):
                    all_runs.append(loaded)
            except Exception:
                pass

    report_md = generate_markdown_report(all_runs, cases, git_commit=git_commit)
    report_path = out_dir / "MODEL_COMPATIBILITY_REPORT.md"
    report_path.write_text(report_md, encoding="utf-8")
    print(f"Generated report: {report_path}")
    return 0 if all(r["all_passed"] for r in new_runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
