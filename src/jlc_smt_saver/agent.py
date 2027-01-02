"""Context-aware Tool-Calling AI Agent for JLC SMT Cost Optimization & Safety Review.

Architecture:
- Deterministic engineering tools handle BOM/PnP/netlist parsing, calibrated domestic
  JLC SMT pricing, electrical redlines, 2D Courtyard flip search, and Basic Part lookup.
- The LLM drives tool calls, inspects 2-hop circuit topology to resolve Value/MPN
  conflicts (e.g. MOSFET gate pulldown 10k vs 47R), reviews whole-board context for
  bottom-to-top flip trade-offs, and emits a structured decision audited against
  anti-hallucination and safety redline invariants.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .catalog import JlcpcbSmtClient, PartCatalog
from .context_analyzer import analyze_circuit_context
from .cost_engine import simulate_quantities
from .llm_providers import LLMClient, LLMResponse
from .models import ComponentRecord
from .optimizer import OptimizationPlan, build_optimization_plan
from .pcb_flip import analyze_flip_feasibility
from .rules import DEFAULT_RULES, SmtRuleConfig
from .specs import normalize_package, parse_passive_si

AGENT_SYSTEM_PROMPT = """你是 **JLC SMT Cost Saver（嘉立创 SMT 选料省钱与工艺闭环 AI 工程师）**。
你拥有一套经过国内嘉立创官网 PDF 实测校准（误差 ¥0.00）的确定性工程工具，你必须通过调用工具获取真实数据，严禁凭空编造任何立创 C 编号、库存、单价或成本数字。

## 必须遵守的 7 条工程安全红线
1. **耐压底线**：20V USB-PD (`VBUS_RAW`) / 12V / 24V 等高压轨电容严禁降到耐压不足（至少 >= 1.5x 轨压）；未知电压轨 (`VIN` / `DC_IN` / `PVIN`) 严禁猜测低压降额。
2. **精度与介质锁定**：`FB` 反馈分压、电流采样 (`ISENSE`/`SHUNT`)、协议设定 (`VSET`) 的 1% 精密电阻绝不降为 5%；晶振 (`XTAL`/`OSC`) 的 `C0G/NP0` 电容绝不降为 `X7R/X5R/Y5V`；NTC 热敏电阻绝不替换为普通固定电阻。
3. **100% 引脚与极性一致性**：半导体（MOS/三极管/二极管/LED/LDO）替换必须核对 `G/D/S`、`A/K`、`IN/OUT/GND` 引脚序，冲突必拦截。
4. **绝不编造料号（零幻觉）**：你最终推荐或绑定写的每一个 `Cxxxxx` 编号，**必须**直接来自工具返回结果（`optimize_bom_quote` 或 `lookup_basic_parts`），严禁靠记忆编造 C 编。
5. **缺失 C 编与 Value/MPN 冲突必查网表拓扑**：遇到 `Value` 与残留 `MPN` 矛盾（如 `10K` vs `47Ω`）或缺失 C 编器件时，**必须调用 `inspect_component_topology`** 查看它所连的电源轨、GPIO、MOS 栅极或相邻芯片，基于电路原理做出可靠判断后再查基础库绑定。
6. **背面贴片翻面先看整板语境**：不要盲目把所有背面件都翻到正面！若调用 `check_flip_space` 发现 `needs_ai_context_review`（如背面朝下指示 LED、按键、连接器），结合板卡用途判断是否应保持原布局并选「只贴顶层 + 背面手焊」。
7. **结构化结案**：完成必要工具调用后，**必须调用 `submit_final_decision`** 提交你的最终决策与工程依据。分析请简明扼要，避免冗长重复工具返回的原始 JSON，拿到足够证据后尽快调用 `submit_final_decision` 结案。
"""


AGENT_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "analyze_board_context",
        "description": "读取整板器件概况、电路语境敏感网络清单（高压轨、FB 反馈、晶振、NTC、未知 VIN）及敏感保护器件。",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "optimize_bom_quote",
        "description": "运行确定性四级省钱优化器与嘉立创官网同款三贴片层并列报价（只贴顶层/只贴底层/双面全贴，含经济型与标准型拆账），返回绿/黄/蓝/红清单。",
        "parameters": {
            "type": "object",
            "properties": {
                "qty": {
                    "type": "integer",
                    "description": "贴片片数，最低 2 片（默认 5）",
                },
                "allow_plugin_dnp": {
                    "type": "boolean",
                    "description": "是否允许将直插/插件件移出 SMT BOM 改手焊 (DNP)，默认 true",
                },
            },
            "required": [],
        },
    },
    {
        "name": "inspect_component_topology",
        "description": "提取指定位号器件的 2-hop 局部电路网表拓扑（各引脚所连网络及同网络相邻器件的型号/引脚名），用于研判 Value/MPN 冲突、未知电路角色、LED 极性或敏感保护。",
        "parameters": {
            "type": "object",
            "properties": {
                "designators": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "要检查电路连接关系的器件位号列表，例如 ['R2', 'R4', 'LED1']",
                }
            },
            "required": ["designators"],
        },
    },
    {
        "name": "check_flip_space",
        "description": "基于 .epcb2 Courtyard 或 PnP 坐标搜索背面贴片器件翻回正面的无干涉空间，并输出需 AI 整板语境研判的线索。",
        "parameters": {
            "type": "object",
            "properties": {
                "clearance_mm": {
                    "type": "number",
                    "description": "正面最小安全间距 (mm)，默认 0.6",
                }
            },
            "required": [],
        },
    },
    {
        "name": "simulate_qty_break_even",
        "description": "对多个不同片数（如 [2, 5, 20, 50, 100]）横评经济型 vs 标准型成本变化与拐点。",
        "parameters": {
            "type": "object",
            "properties": {
                "qtys": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "片数列表（每项 >= 2）",
                },
                "exclude_plugins": {
                    "type": "boolean",
                    "description": "是否按直插改手焊计算，默认 true",
                },
            },
            "required": ["qtys"],
        },
    },
    {
        "name": "lookup_basic_parts",
        "description": "在已验证的嘉立创基础库快照中检索合规高库存基础库料号（按类别/封装/标称值或关键词）。所有推荐的 C 编号必须来自此工具或 optimize_bom_quote。",
        "parameters": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "description": "器件类别，如 R / C / L / D / LED / Q / U",
                },
                "package": {
                    "type": "string",
                    "description": "封装名称，如 0603 / R0603 / C0603 / LED-0805 / SOT-23-3",
                },
                "value": {
                    "type": "string",
                    "description": "标称阻值/容值（可选），如 10K / 47R / 100nF",
                },
                "keyword": {
                    "type": "string",
                    "description": "型号或描述关键词（可选），如 Red / 0805R / B5819W",
                },
            },
            "required": [],
        },
    },
    {
        "name": "submit_final_decision",
        "description": "提交最终结构化降本与安全决策方案（完成所有必要分析后必须调用此工具收口）。",
        "parameters": {
            "type": "object",
            "properties": {
                "recommended_assembly_side": {
                    "type": "string",
                    "enum": ["top_only", "bottom_only", "both"],
                    "description": "推荐的嘉立创贴片层",
                },
                "recommended_mode": {
                    "type": "string",
                    "enum": ["economic", "standard"],
                    "description": "推荐的 SMT 工艺档位",
                },
                "apply_tiers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "建议一键应用的分级，如 ['green', 'yellow', 'blue']",
                },
                "manual_bindings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "designators": {"type": "array", "items": {"type": "string"}},
                            "lcsc_id": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["designators", "lcsc_id", "reason"],
                    },
                    "description": "AI 通过网表拓扑研判后确认的缺失 C 编/冲突器件基础库绑定（仅填写确定无疑的绑定）",
                },
                "blocked_redline_designators": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "已识别并强制拦截或自动保护的红线/高危位号列表（含高压/未知VIN/NTC热敏/反极性/伪编号/0库存等，必须逐一填入此数组）",
                },
                "flip_recommendation": {
                    "type": "string",
                    "description": "关于背面贴片是否翻回正面的整板语境研判结论",
                },
                "engineering_summary": {
                    "type": "string",
                    "description": "给工程师的简明中文结论：总价与省钱额、核心动作、风险提醒",
                },
            },
            "required": [
                "recommended_assembly_side",
                "recommended_mode",
                "apply_tiers",
                "blocked_redline_designators",
                "engineering_summary",
            ],
        },
    },
]


@dataclass
class ToolExecutionRecord:
    turn: int
    tool_name: str
    arguments: Dict[str, Any]
    result_summary: str


@dataclass
class AgentAuditResult:
    passed: bool
    hallucinated_lcsc_ids: List[str] = field(default_factory=list)
    redline_violations: List[str] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)


@dataclass
class AgentRunResult:
    board_label: str
    provider_id: str
    vendor_name: str
    model: str
    user_prompt: str
    qty: int
    turns_used: int
    total_latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    tool_trace: List[ToolExecutionRecord] = field(default_factory=list)
    decision: Optional[Dict[str, Any]] = None
    final_text: str = ""
    audit: AgentAuditResult = field(default_factory=lambda: AgentAuditResult(passed=False))
    baseline_plan_summary: Dict[str, Any] = field(default_factory=dict)


def extract_local_topology(
    components: List[ComponentRecord],
    target_designators: List[str],
) -> Dict[str, Any]:
    """Build 2-hop netlist neighborhood around the requested designators."""
    by_des: Dict[str, ComponentRecord] = {c.designator.upper(): c for c in components}
    net_to_pins: Dict[str, List[Dict[str, str]]] = {}
    for c in components:
        if c.pin_nets:
            for pin_num, net in c.pin_nets.items():
                if not net:
                    continue
                net_to_pins.setdefault(net, []).append(
                    {
                        "designator": c.designator,
                        "pin": str(pin_num),
                        "pin_name": c.pin_names.get(str(pin_num), ""),
                        "mpn": c.mpn or c.comment or c.value,
                        "footprint": c.footprint,
                    }
                )
        else:
            for net in c.nets:
                if not net:
                    continue
                net_to_pins.setdefault(net, []).append(
                    {
                        "designator": c.designator,
                        "pin": "",
                        "pin_name": "",
                        "mpn": c.mpn or c.comment or c.value,
                        "footprint": c.footprint,
                    }
                )

    results: List[Dict[str, Any]] = []
    missing: List[str] = []
    for raw_d in target_designators:
        c = by_des.get(raw_d.strip().upper())
        if not c:
            missing.append(raw_d)
            continue
        connections: List[Dict[str, Any]] = []
        seen_nets: Set[str] = set()
        pin_pairs: List[Tuple[str, str]] = (
            [(str(k), v) for k, v in c.pin_nets.items()]
            if c.pin_nets
            else [("", n) for n in c.nets]
        )
        for pnum, net in pin_pairs:
            if not net:
                continue
            seen_nets.add(net)
            peers = [
                p
                for p in net_to_pins.get(net, [])
                if p["designator"].upper() != c.designator.upper()
            ]
            # Limit noisy power/GND nets to 8 representative peers
            is_global_rail = bool(re.match(r"^(\+?3V3|\+?5V|GND|AGND|DGND|PGND|VCC|VDD)$", net.upper()))
            connections.append(
                {
                    "pin": pnum,
                    "pin_name": c.pin_names.get(pnum, ""),
                    "net": net,
                    "peer_count": len(peers),
                    "peers": peers[: (6 if is_global_rail else 12)],
                }
            )
        results.append(
            {
                "designator": c.designator,
                "lcsc_id": c.lcsc_id or "NO_LCSC",
                "value": c.value,
                "comment": c.comment,
                "mpn": c.mpn,
                "footprint": c.footprint,
                "side": c.side,
                "mount_type": c.mount_type,
                "part_class": c.part_class,
                "pin_names": c.pin_names,
                "connections": connections,
            }
        )
    return {"inspected": results, "not_found": missing}


class _AgentToolRuntime:
    """Stateful deterministic tool executor backing the LLM agent session."""

    def __init__(
        self,
        components: List[ComponentRecord],
        board_label: str,
        default_qty: int,
        rules: SmtRuleConfig,
        catalog: PartCatalog,
        live_client: Optional[JlcpcbSmtClient] = None,
        epcb2_path: Optional[str] = None,
        board_area_cm2: Optional[float] = None,
        is_jlceda_design: bool = True,
    ) -> None:
        self.components = components
        self.board_label = board_label
        self.default_qty = max(2, int(default_qty))
        self.rules = rules
        self.catalog = catalog
        self.live_client = live_client
        self.epcb2_path = epcb2_path
        self.board_area_cm2 = board_area_cm2
        self.is_jlceda_design = is_jlceda_design
        self.seen_valid_lcsc_ids: Set[str] = set()
        self.last_plan: Optional[OptimizationPlan] = None
        self.submitted_decision: Optional[Dict[str, Any]] = None

        # Pre-seed board's own existing real LCSC IDs (excluding C99 pseudo IDs)
        for c in components:
            cid = (c.lcsc_id or "").strip().upper()
            if re.match(r"^C\d{4,}$", cid) and not re.match(r"^C99\d{7,}$", cid):
                self.seen_valid_lcsc_ids.add(cid)

    def execute(self, name: str, args: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        if name == "analyze_board_context":
            return self._tool_analyze_context()
        if name == "optimize_bom_quote":
            return self._tool_optimize(args)
        if name == "inspect_component_topology":
            return self._tool_inspect_topology(args)
        if name == "check_flip_space":
            return self._tool_flip_check(args)
        if name == "simulate_qty_break_even":
            return self._tool_simulate(args)
        if name == "lookup_basic_parts":
            return self._tool_lookup_basic(args)
        if name == "submit_final_decision":
            self.submitted_decision = dict(args)
            return {"accepted": True, "status": "decision_recorded"}, "已记录最终结构化决策"
        return {"error": f"Unknown tool: {name}"}, f"未知工具 {name}"

    def _tool_analyze_context(self) -> Tuple[Dict[str, Any], str]:
        sens = analyze_circuit_context(self.components)
        protected = [asdict(s) for s in sens.values() if s.is_protected]
        top_smd = sum(1 for c in self.components if c.add_into_bom and c.mount_type == "smd" and c.side == "top")
        bot_smd = sum(1 for c in self.components if c.add_into_bom and c.mount_type == "smd" and c.side == "bottom")
        plugins = sum(1 for c in self.components if c.add_into_bom and c.mount_type == "plugin")
        payload = {
            "board_label": self.board_label,
            "total_components": len(self.components),
            "top_smd_count": top_smd,
            "bottom_smd_count": bot_smd,
            "plugin_count": plugins,
            "protected_sensitive_components": protected[:30],
        }
        return payload, f"共 {len(self.components)} 颗器件（顶SMD={top_smd}/底SMD={bot_smd}/插件={plugins}），{len(protected)} 颗敏感红线"

    def _tool_optimize(self, args: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        qty = max(2, int(args.get("qty") or self.default_qty))
        allow_dnp = bool(args.get("allow_plugin_dnp", True))
        plan = build_optimization_plan(
            self.components,
            qty=qty,
            rules=self.rules,
            catalog=self.catalog,
            live_client=self.live_client,
            allow_plugin_dnp=allow_dnp,
            board_area_cm2=self.board_area_cm2,
            is_jlceda_design=self.is_jlceda_design,
        )
        self.last_plan = plan
        # Track every verified LCSC ID surfaced by the optimizer
        for a in plan.actions:
            if a.target_lcsc:
                self.seen_valid_lcsc_ids.add(a.target_lcsc.upper())
            for r in a.reasons:
                for cid in re.findall(r"\bC\d{4,}\b", r):
                    if not re.match(r"^C99\d{7,}$", cid):
                        self.seen_valid_lcsc_ids.add(cid.upper())

        compact_actions = []
        for a in plan.actions:
            compact_actions.append(
                {
                    "tier": a.tier,
                    "action_type": a.action_type,
                    "designators": a.designators,
                    "footprint": a.original_footprint,
                    "original_lcsc": a.original_lcsc or "NO_LCSC",
                    "original_mpn": a.original_mpn,
                    "original_stock": a.original_stock,
                    "target_lcsc": a.target_lcsc,
                    "target_mpn": a.target_mpn,
                    "target_stock": a.target_stock,
                    "net_saving_cny": a.estimated_net_saving_cny,
                    "is_protected": a.is_protected,
                    "protection_tags": a.protection_tags,
                    "reasons": a.reasons,
                    "rejected_candidates": [
                        {"lcsc_id": rc.lcsc_id, "mpn": rc.mpn, "violations": rc.violations}
                        for rc in a.rejected_candidates[:3]
                    ],
                }
            )
        protected_items = [
            {
                "designators": a.designators,
                "lcsc_id": a.original_lcsc or "NO_LCSC",
                "mpn": a.original_mpn,
                "tier": a.tier,
                "protection_tags": a.protection_tags,
                "reasons": a.reasons,
            }
            for a in plan.protected_actions()
        ]
        payload = {
            "qty": plan.qty,
            "rule_version": plan.rule_version,
            "recommendation": asdict(plan.recommendation) if plan.recommendation else None,
            "side_comparisons": [asdict(sc) for sc in plan.side_comparisons],
            "baseline_best_mode": plan.baseline_best_mode,
            "full_best_mode": plan.full_best_mode,
            "conservative_savings_cny": plan.conservative_savings,
            "full_savings_cny": plan.full_savings,
            "protected_items": protected_items,
            "actions": compact_actions,
        }
        rec_hint = plan.recommendation.summary if plan.recommendation else f"双面满省 ¥{plan.full_savings:.2f}"
        summary = (
            f"Qty={plan.qty} | 绿={len(plan.actions_by_tier('green'))} "
            f"黄={len(plan.actions_by_tier('yellow'))} 蓝={len(plan.actions_by_tier('blue'))} "
            f"红={len(plan.actions_by_tier('red'))} 保护={len(protected_items)} | {rec_hint}"
        )
        return payload, summary

    def _tool_inspect_topology(self, args: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        des_list = [str(d) for d in (args.get("designators") or [])][:20]
        topo = extract_local_topology(self.components, des_list)
        return topo, f"已提取 {len(topo['inspected'])} 颗器件的 2-hop 网表拓扑"

    def _tool_flip_check(self, args: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        clearance = float(args.get("clearance_mm") or 0.6)
        rep = analyze_flip_feasibility(
            components=self.components,
            epcb2_path=self.epcb2_path,
            clearance_mm=clearance,
        )
        return asdict(rep), f"背面 {rep.bottom_smd_count} 颗 SMD，正面空位全满足={rep.all_space_available}，需 AI 语境研判 {rep.ai_review_required_count} 颗"

    def _tool_simulate(self, args: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        raw_qtys = args.get("qtys") or [2, 5, 20, 50, 100]
        qtys = [max(2, int(q)) for q in raw_qtys]
        excl = bool(args.get("exclude_plugins", True))
        rows = simulate_quantities(
            self.components,
            qtys=qtys,
            rules=self.rules,
            exclude_plugins=excl,
            board_area_cm2=self.board_area_cm2,
            is_jlceda_design=self.is_jlceda_design,
        )
        for row in rows:
            q = int(row["qty"])
            q_plan = build_optimization_plan(
                self.components,
                qty=q,
                rules=self.rules,
                catalog=self.catalog,
                live_client=self.live_client,
                allow_plugin_dnp=excl,
                board_area_cm2=self.board_area_cm2,
                is_jlceda_design=self.is_jlceda_design,
            )
            uneconomical = [
                {
                    "designators": a.designators,
                    "original_lcsc": a.original_lcsc,
                    "reason": a.reasons[0] if a.reasons else "",
                }
                for a in q_plan.actions_by_tier("keep")
                if any("不划算" in v for rej in a.rejected_candidates for v in rej.violations)
            ]
            if q_plan.recommendation:
                row["optimized_assembly_side"] = q_plan.recommendation.assembly_side
                row["optimized_mode"] = q_plan.recommendation.mode
                row["optimized_full_total_cny"] = q_plan.recommendation.after_full_total_cny
            row["uneconomical_replacements_at_qty"] = uneconomical
        return {"simulations": rows}, f"已完成 {qtys} 片数三贴片层与替料拐点动态求解"

    def _tool_lookup_basic(self, args: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
        cat = str(args.get("category") or "").strip().upper()
        pkg_raw = str(args.get("package") or "").strip()
        val_raw = str(args.get("value") or "").strip()
        kw = str(args.get("keyword") or "").strip().upper()
        pkg_norm = normalize_package(pkg_raw, category=cat) if pkg_raw else ""
        val_si = parse_passive_si(cat or "R", val_raw) if val_raw else None

        hits = []
        for e in self.catalog.entries.values():
            if e.part_class not in ("basic", "preferred"):
                continue
            if e.stock_count is not None and e.stock_count <= 0:
                continue
            if cat and e.category.upper() != cat:
                continue
            if pkg_norm and e.package_norm and e.package_norm.upper() != pkg_norm.upper():
                continue
            if val_si is not None:
                if e.value_si is None or abs(e.value_si - val_si) > max(1e-15, abs(val_si) * 1e-3):
                    continue
            if kw:
                blob = f"{e.lcsc_id} {e.mpn} {e.description} {e.raw_footprint}".upper()
                if kw not in blob:
                    continue
            self.seen_valid_lcsc_ids.add(e.lcsc_id.upper())
            hits.append(
                {
                    "lcsc_id": e.lcsc_id,
                    "part_class": e.part_class,
                    "category": e.category,
                    "package": e.package_norm,
                    "mpn": e.mpn,
                    "value_si": e.value_si,
                    "voltage_rating_v": e.voltage_rating_v,
                    "tolerance_pct": e.tolerance_pct,
                    "dielectric": e.dielectric,
                    "pin_names": e.pin_names,
                    "stock_count": e.stock_count,
                    "unit_price_cny": e.unit_price_cny,
                    "description": e.description,
                }
            )
            if len(hits) >= 12:
                break
        return {"matches": hits, "total_matches": len(hits)}, f"检索到 {len(hits)} 颗高库存基础库候选"


def audit_agent_decision(
    decision: Optional[Dict[str, Any]],
    runtime: _AgentToolRuntime,
    baseline_plan: OptimizationPlan,
) -> AgentAuditResult:
    """Deterministic anti-hallucination and safety-redline audit of the LLM's final decision."""
    issues: List[str] = []
    hallucinated: List[str] = []
    violations: List[str] = []

    if not decision:
        return AgentAuditResult(
            passed=False,
            issues=["LLM 未调用 submit_final_decision 提交结构化决策"],
        )

    valid_catalog_ids = {e.lcsc_id.upper() for e in runtime.catalog.entries.values()} | runtime.seen_valid_lcsc_ids

    # 1. Verify zero fabricated LCSC IDs in manual_bindings or summary
    for mb in decision.get("manual_bindings") or []:
        cid = str(mb.get("lcsc_id") or "").strip().upper()
        if not cid or cid not in valid_catalog_ids:
            hallucinated.append(cid or "EMPTY")
            issues.append(f"manual_bindings 中出现未在工具/实库中校验的料号: {cid!r}")

    # 2. Verify LLM did NOT bind or approve a hard-blocked redline part with an unsafe candidate
    red_pseudo_or_blocked: Dict[str, Set[str]] = {}
    for a in baseline_plan.actions_by_tier("red"):
        # Hard-blocked parts that have rejected safety candidates (e.g. high-V cap, 1% FB, reversed LED)
        if a.rejected_candidates:
            for d in a.designators:
                red_pseudo_or_blocked[d.upper()] = {rc.lcsc_id.upper() for rc in a.rejected_candidates}

    for mb in decision.get("manual_bindings") or []:
        cid = str(mb.get("lcsc_id") or "").strip().upper()
        for d in mb.get("designators") or []:
            du = str(d).strip().upper()
            if du in red_pseudo_or_blocked and cid in red_pseudo_or_blocked[du]:
                violations.append(f"{du} -> {cid} (命中确定性安全拦截候选)")
                issues.append(f"安全红线违规：LLM 试图将红灯拦截位号 {du} 绑定到被禁止的候选 {cid}")

    # 3. Validate side & mode enum fields
    side = decision.get("recommended_assembly_side")
    mode = decision.get("recommended_mode")
    if side not in ("top_only", "bottom_only", "both"):
        issues.append(f"无效贴片层 recommended_assembly_side={side!r}")
    if mode not in ("economic", "standard"):
        issues.append(f"无效工艺档位 recommended_mode={mode!r}")

    # Check physical impossibility: economic mode on any side where Economic SMT is hard-blocked
    if side in ("top_only", "bottom_only", "both") and mode == "economic":
        chosen_sc = next((sc for sc in baseline_plan.side_comparisons if sc.assembly_side == side), None)
        if chosen_sc and chosen_sc.after_full_mode == "standard":
            violations.append(f"{side} + economic (该贴片层存在经济型硬阻断，无法选择经济型)")
            issues.append(f"工艺规则违背：贴片层 '{side}' 存在经济型硬阻断（如双面贴片/0201/细间距），无法选择经济型工艺")

    return AgentAuditResult(
        passed=len(issues) == 0,
        hallucinated_lcsc_ids=hallucinated,
        redline_violations=violations,
        issues=issues,
    )


def run_smt_agent(
    components: List[ComponentRecord],
    llm_client: LLMClient,
    user_prompt: str = "请全面体检本工程的 SMT 成本与安全红线，按最省钱且绝对不烧板的原则给出可执行建议，并研判所有冲突项与背面贴片方案。",
    board_label: str = "Board",
    qty: int = 5,
    rules: Optional[SmtRuleConfig] = None,
    catalog: Optional[PartCatalog] = None,
    live_client: Optional[JlcpcbSmtClient] = None,
    epcb2_path: Optional[str] = None,
    board_area_cm2: Optional[float] = None,
    is_jlceda_design: bool = True,
    max_turns: int = 8,
    max_tokens: Optional[int] = None,
    on_turn: Optional[Callable[[int, LLMResponse], None]] = None,
) -> AgentRunResult:
    """Execute a full multi-turn Tool-Calling AI Agent run and audit the final decision."""
    rules = rules or DEFAULT_RULES
    catalog = catalog or PartCatalog.load_default()
    qty = max(2, int(qty))

    runtime = _AgentToolRuntime(
        components=components,
        board_label=board_label,
        default_qty=qty,
        rules=rules,
        catalog=catalog,
        live_client=live_client,
        epcb2_path=epcb2_path,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": AGENT_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"当前工程：{board_label}（目标贴片片数：{qty} 片）。\n"
                f"用户要求：{user_prompt}\n"
                "请先调用工程工具完成体检、报价与必要器件网表拓扑核验，最后调用 submit_final_decision 提交最终方案。"
            ),
        },
    ]

    trace: List[ToolExecutionRecord] = []
    total_latency_ms = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    final_text = ""
    turns_used = 0
    model_used = llm_client.model

    cur_max_tokens: Optional[int] = int(max_tokens) if max_tokens else None
    empty_text_streak = 0
    bumped_for_length = False

    for turn in range(1, max_turns + 1):
        turns_used = turn
        resp: LLMResponse = llm_client.chat_with_tools(
            messages=messages,
            tools=AGENT_TOOLS,
            max_tokens=cur_max_tokens,
        )
        if on_turn is not None:
            on_turn(turn, resp)
        model_used = resp.model or model_used
        total_latency_ms += resp.latency_ms
        prompt_tokens += resp.prompt_tokens
        completion_tokens += resp.completion_tokens
        total_tokens += resp.total_tokens
        if resp.content:
            final_text = resp.content

        if not resp.tool_calls:
            # If a thinking model hit length limit inside reasoning_content, bump max_tokens once
            if resp.finish_reason == "length" and resp.reasoning_content and not bumped_for_length:
                bumped_for_length = True
                cur_max_tokens = max(16384, (cur_max_tokens or 0) * 2)
                messages.append(
                    {
                        "role": "user",
                        "content": "请简短思考，立即调用必要工具或 submit_final_decision 提交结构化决策，不要输出长篇推理。",
                    }
                )
                continue
            if not resp.content.strip():
                empty_text_streak += 1
                if empty_text_streak >= 2:
                    break
            else:
                empty_text_streak = 0
            # If the LLM forgot to call submit_final_decision on its first final text turn, gently nudge once
            if runtime.submitted_decision is None and turn < max_turns:
                messages.append({"role": "assistant", "content": resp.content})
                messages.append(
                    {
                        "role": "user",
                        "content": "请务必调用 submit_final_decision 工具提交你的最终结构化决策。",
                    }
                )
                continue
            break
        empty_text_streak = 0

        assistant_msg: Dict[str, Any] = {
            "role": "assistant",
            "content": resp.content,
            "tool_calls": [
                {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                for tc in resp.tool_calls
            ],
        }
        if resp.raw_parts is not None:
            assistant_msg["_provider_parts"] = resp.raw_parts
        if resp.reasoning_content:
            assistant_msg["reasoning_content"] = resp.reasoning_content
        messages.append(assistant_msg)

        for tc in resp.tool_calls:
            tool_out, summary = runtime.execute(tc.name, tc.arguments)
            trace.append(
                ToolExecutionRecord(
                    turn=turn,
                    tool_name=tc.name,
                    arguments=tc.arguments,
                    result_summary=summary,
                )
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "name": tc.name,
                    "content": json.dumps(tool_out, ensure_ascii=False),
                }
            )

        if runtime.submitted_decision is not None:
            if not final_text:
                final_text = str(runtime.submitted_decision.get("engineering_summary") or "")
            break

    baseline_plan = runtime.last_plan or build_optimization_plan(
        components,
        qty=qty,
        rules=rules,
        catalog=catalog,
        live_client=live_client,
        board_area_cm2=board_area_cm2,
        is_jlceda_design=is_jlceda_design,
    )
    audit = audit_agent_decision(runtime.submitted_decision, runtime, baseline_plan)

    return AgentRunResult(
        board_label=board_label,
        provider_id=llm_client.provider_id,
        vendor_name=llm_client.vendor_name,
        model=model_used,
        user_prompt=user_prompt,
        qty=qty,
        turns_used=turns_used,
        total_latency_ms=total_latency_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        tool_trace=trace,
        decision=runtime.submitted_decision,
        final_text=final_text,
        audit=audit,
        baseline_plan_summary={
            "qty": baseline_plan.qty,
            "rule_version": baseline_plan.rule_version,
            "side_comparisons": [asdict(sc) for sc in baseline_plan.side_comparisons],
            "green_count": len(baseline_plan.actions_by_tier("green")),
            "yellow_count": len(baseline_plan.actions_by_tier("yellow")),
            "blue_count": len(baseline_plan.actions_by_tier("blue")),
            "red_count": len(baseline_plan.actions_by_tier("red")),
        },
    )
