<div align="center">

# JLC SMT Cost Saver · 嘉立创 SMT 选料省钱与工艺闭环 AI 助手

**懂电路语境的 AI + EDA 降本工程师 · Context-Aware SMT Cost & Process Optimizer for JLCEDA Pro**

`#嘉立创EDA AI生态热身赛`

[![Track: AI Agent](https://img.shields.io/badge/Track-AI%20Agent%20%2B%20.eext-2ea44f)](docs/PROPOSAL_AND_ACCEPTANCE.md)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B%20(uv%20%2F%20Zero%20Deps)-3776AB)](pyproject.toml)
[![Tests: 44/44 Passing](https://img.shields.io/badge/Tests-44%2F44%20Passing-10b981)](tests/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

*不再因为几颗扩展库阻容、缺失 C 编号或零星背面器件，把免费/¥20 起步的打样板贴成 ¥300–¥500+ 标准型！*<br>
直连 **嘉立创 EDA 专业版 CLI (`LCEDA-Pro`) + `.eprj3` 工程 + `.eext` 扩展面板**：读懂原理图网表语境与 PCB 正反面布局，不改布局即可并列对比嘉立创三贴片层报价与加工费/料费分拆，自动补绑缺失 C 编并拦截参数冲突与烧板风险，原地写回 `.eprj3` 并验证网表等价与 `0 ERC / 0 DRC`。

</div>

---

## 与「嘉立创官方 SMT 选型工具」的本质区别

| 维度 | 嘉立创官方 SMT 选型工具 / 器件管理器 | **JLC SMT Cost Saver（本项目）** |
| :--- | :--- | :--- |
| **工程视野** | 仅看扁平 BOM 表格，不读原理图连接关系 | **深度解析 `.eprj3` 原理图网表 + PCB 正反面布局**，自动识别 20V USB-PD / 高压轨、`FB` 反馈分压、电流采样、晶振负载、NTC 热敏与未知 `VIN` 轨 |
| **安全护栏与缺失补绑** | 机械按封装/关键词推荐，不校验引脚序与耐压语境；缺失 C 编需逐颗手工翻找 | **确定性红线 + AI 语境双保险**：锁死耐压/精度/介质/NTC 不降级，强制校验 `G/D/S`、`A/K`、`IN/OUT/GND` 引脚与极性序；支持**缺失 C 编自动基础库选型补绑**，并拦截 **`Value` 与残留 `MPN` 冲突** |
| **省钱与贴片层求解** | 逐行手工翻找替换，不联动整板工艺门槛与贴片面选择 | **官网同款三贴片层并列报价 + 加工费/料费分拆**：不改布局先对比「只贴顶层 / 只贴底层 / 顶层,底层全贴」，联动多片数（5/20/50/100 片）动态最优解、插件手焊裁剪（DNP）与 **`flip-check` 几何空间 + AI 整板语境研判** |
| **工程闭环** | 网页临时替料不回写本地工程，形成长期“工程债” | **三端联动写回闭环**：原地（或克隆副本）回写 `.eprj3` 原理图 → 同步 PCB → 复验 `format validate` 0 ERROR + 冷重开网表 100% 等价 + `ERC = 0` + `DRC` 零新增回归 → 导出新 BOM / PnP 与 ECO 报告 |

---

## 核心能力全景（与当前代码实现完全同步）

### 1. 嘉立创官网同款「三贴片层并列报价」与加工费 / 料费分拆
- **不改原作者 PCB 布局优先比价**：`optimize`、`export-order` 与 `.eext` 面板均默认按嘉立创官网原生单选逻辑，并列给出 **「只贴顶层」(`top_only`) / 「只贴底层」(`bottom_only`) / 「顶层,底层全贴」(`both`)** 三档完整报价（优化前 vs `绿+蓝` vs `绿+黄+蓝`），并精确标出工艺档位（经济型 / 标准型）、立省金额以及另一面需手焊的贴片颗数与位号清单。
- **官网同款分项拆账与实测校准（`jlc-cn-calibrated-202612`）**：每档方案均按国内 `jlc-smt.com` 实测口径拆分为 **SMT 加工费小计**（工程费 + 钢网费 + 基础/扩展换料费 + 物理焊盘/插件费 + 标准型包装费 `¥3.23`）与 **元器件预估费**；已通过官方 3 份实测报价 PDF（经济型单面 `¥133.50` / 标准型单面 `¥294.73` / 标准型双面 `¥495.53`）验证 **SMT 加工费 ¥0.00 误差**，自动补偿 `SOT-89-3/SOT-223/EP` 物理散热焊盘计数，并支持通过 `--board-area-cm2` 触发官方「**嘉立创 EDA 设计 + 订单面积 > 1㎡**」`¥0.005/焊盘` 半价优惠。
- **打样片数动态反转求解**：支持 `simulate` 多片数（如 `5,20,50,100` 片）横评；当大批量下基础库料价差超过 ¥20 换料费时，优化器自动判定保留扩展库，绝不做“省小钱花大钱”的机械替换。

### 2. 缺失 C 编自动基础库选型补绑与 `Value` / `MPN` 冲突拦截
- **智能自动选型补绑（`bind_basic` · 🟡 黄灯确认）**：当 BOM 器件缺失立创 C 编号（`NO_LCSC`）时，若为常规阻容/电感（`R`/`C`/`L`）且封装、标称值明确并通过轨压/精度/介质红线校验，引擎自动从高库存基础库中选型并生成 `bind_basic` 方案，一键补齐 `Supplier Part` 与 `Manufacturer Part`、省去扩展换料费并直接打通 SMT 下单。
- **`Value` / `MPN` 复制粘贴冲突拦截（🔴 红灯阻断）**：内置厚膜电阻 MPN 阻值编码解析器（如 `0603WAF470JT5E` → `47Ω`、`0603WAF1002T5E` → `10kΩ`），自动交叉比对原理图 `Value` 与残留 `MPN`；一旦发现矛盾（例如 `Value="10K"` 但 `MPN="0603WAF470JT5E"`），立刻触发红灯参数冲突拦截，同时给出按 `Value` 选型的推荐基础库（如 `C25804`），交由 AI 或工程师结合电路核实后再绑定。
- **缺色 LED / 极性告警 / 伪编号 / 0 库存排雷**：自动清洗 EasyEDA 网表模板占位符（`={Value}` / `={Manufacturer Part}`）并清除无 C 编器件残留的 `Basic` 标记，避免不同标称值串组误绑；缺失发光颜色的 `NO_LCSC` LED 会按原封装引脚定义核对极性并在候选极性相反时显式标红告警（防反焊）；EasyEDA 社区伪编号（`C99...`）与 `stock = 0` 断货料号一律红灯拦截。

### 3. 四级安全分级体系（绝不为了省钱烧板）
- **🟢 绿灯（零降级安全自动替）**：同封装被动件替换为高库存基础库，严格保证耐压 ≥ 原料且满足 ≥ `1.5×` 轨压安全下限、精度不降级（1% 不降 5%）、介质不降级（`C0G/NP0` 不降 `X7R/X5R/Y5V`）。
- **🟡 黄灯（电路语境核验推荐，需确认）**：包含三类场景——(a) 已知电压轨上过冗余高耐压电容的安全降额（保持 ≥ `max(2× 轨压, 25V)` 余量）；(b) 引脚定义 100% 核对一致的二极管/MOSFET/三极管等主动件平替；(c) 缺失 C 编的自动基础库选型补绑（`bind_basic`）。
- **🔵 蓝灯（直插/插件改手焊 DNP）**：将直插连接器、排针、旋钮编码器等 `Plugin` 器件从 SMT BOM 移出改手焊（`Add into BOM = no`），不改电路拓扑即可省去 ¥20/种换料费与插件焊点费（并可顺带化解插件 0 库存阻断）。
- **🔴 红灯（硬红线拦截与排雷）**：高压轨降耐压、未知电源轨（`VIN`/`DC_IN`/`PVIN`）严禁猜低压降额、`FB`/采样/协议设定电阻降精度、晶振 `C0G/NP0` 降介质、NTC 热敏电阻防误替为固定电阻、半导体/LED 引脚极性错序、`Value/MPN` 参数冲突、`C99...` 伪编号与 `0` 库存告警。

### 4. `flip-check`：确定性几何空间搜索 + AI 整板语境研判分工
面对双面贴片导致的经济型阻断，`flip-check` 坚持 **“不盲目一刀切硬拦，也不盲目建议改板”** 的人机分工架构：
- **确定性几何引擎（`pcb_flip.py`）**：优先直读 `.epcb2` 器件 Courtyard / Pad 轮廓（无 `.epcb2` 时回退 PnP 坐标 + 封装包络表），以 2D 螺旋网格搜索正面无干涉落位，如实输出 `space_available`、正面建议坐标 `(x, y)` 与平移距离 `shift_distance_mm`，并划分三类状态：
  - **`auto_clear`（高置信可直接提议）**：非敏感普通贴片阻容且正面近邻（平移 ≤ `3.0mm`）有无干涉空位；
  - **`needs_ai_context_review`（正面有空位·交 AI 研判）**：涉及 `LED / SW / J / U / Q / L / THERMISTOR / VARISTOR` 类别、敏感网络（高压轨 / 反馈 / 采样 / 晶振 / ESD / 热敏）或平移距离 > `3.0mm` 时，输出结构化 `context_clues`（类别、敏感标签、连接网络）；
  - **`space_blocked`（正面无空位）**：正面空间不足，直接建议保持原布局并结合三贴片层报价决策。
- **AI Agent 整板语境研判（`SKILL.md` REDLINE 6）**：由 AI 先理解整板功能与正反面分工后再做取舍——例如穿越机机臂底面朝下指示灯应尊重原设计、选「只贴顶层」+ 手焊；而密闭外壳主控板底面零星调试指示灯或普通去耦电容在正面有空位时，则可建议移回正面解锁单面经济型免钢网。

### 5. 多厂商大模型 Tool-Calling AI Agent + 标准 stdio MCP Server（内置 11 家全球模型厂商）
- **标准 stdio MCP Server（`mcp_server.py` · 零三方依赖）**：原生实现 MCP JSON-RPC 2.0 协议，暴露 8 个核心工程工具（`jlc_smt_doctor`、`jlc_smt_analyze_board`、`jlc_smt_optimize_bom`、`jlc_smt_inspect_topology`、`jlc_smt_check_flip_space`、`jlc_smt_simulate_quantities`、`jlc_smt_lookup_basic_parts`、`jlc_smt_apply_writeback`）及 2 项上下文资源（校准费率集与 7 条红线指南），一行配置即可无缝接入 **Google Antigravity、Claude Code、Codex、Trae、Cursor、DSH、QoderWork、WorkBuddy 与嘉立创专用 Agent**。
- **零第三方依赖多协议适配器（`llm_providers.py`）**：原生支持 **OpenAI / Anthropic / Gemini** 三大 Tool-Calling 协议，内置 **11 家全球模型厂商预设**（`OpenAI`、`Anthropic`、`Google`、`DeepSeek`、`Alibaba 通义千问`、`ByteDance 豆包`、`Tencent 腾讯混元`、`Meta Llama`、`Zhipu AI 智谱`、`Moonshot AI Kimi`、`MiniMax`），同时支持通过 `--base-url` 接入 OpenRouter / 硅基流动 / OneAPI / 本机 Ollama；默认省略 `max_tokens` 交给各家服务端原生上限自适应（仅 Anthropic 保留协议必填 `8192`），并完整透传 Gemini 3.x `thoughtSignature` 与国产思考模型 `reasoning_content`，已真机打通 Google Gemini 协议与 OpenAI 兼容协议（智谱 `glm-5.3-flash`、Google `gemini-3.5-flash-lite` 均 3/3 案例、25/25 断言全通过）。
- **7 大工程工具 + 2-hop 网表拓扑研判 + 防幻觉审计（`agent.py`）**：大模型自主调用工程工具——例如自动沿着网表读出冲突电阻接在 MOSFET 栅极下拉而确认绑定 `10K (C25804)` 而非 `47Ω`，并结合整板用途研判背面灯珠是否保留；决策输出后再经确定性防幻觉与红线审计器校验（零编造 C 编、零红线违规），完整记录工具轨迹与 Token/耗时便于多模型横评复现。

---

## 系统架构（AI 负责电路与整板语境，确定性引擎负责算账、空间与安全闭环）

```mermaid
flowchart LR
    A[".eprj3/.eprj2 工程 / BOM / PnP / netlist.json / .epcb2"] --> B["确定性解析层 (parsers.py + specs.py)"]
    B --> C["电路语境与红线校验 (context_analyzer.py)"]
    B --> D["双数据源实库索引 (catalog.py · 108颗离线快照 + 在线API)"]
    C --> E["四级优化 + 缺失补绑/冲突拦截 + 三贴片层报价 (optimizer.py + cost_engine.py)"]
    D --> E
    B --> F["背面翻面 2D Courtyard 空间搜索 (pcb_flip.py)"]
    E --> G["AI Agent 整板语境研判 (SKILL.md)"]
    F --> G
    G --> H["LCEDA-Pro CLI / .eext 扩展面板原地写回 & 官网对账包导出"]
    H --> I["format validate + 冷重开网表等价 + ERC=0 + DRC零回归闭环"]
```

---

## 快速开始（Python 3.11+ · 推荐 `uv` · 零第三方依赖）

仓库内置 `.python-version`（`3.11`）且**零第三方 Python 依赖**，支持 `uv` 一键运行或原生 `python3`（3.11+）直接执行。

### 1. 运行自动化单元测试（当前基线：`44/44` 全绿）
```bash
# 使用 uv（推荐，自动对齐 Python 3.11 基线）
uv run python -m unittest discover -s tests -v

# 或使用本机 Python 3.11+
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
测试套件覆盖 8 个核心模块：解析与成本/红线基线（`test_smoke_engine.py`）、四级优化/缺失 C 编补绑/Value-MPN 冲突/防烧板红线（`test_optimizer_and_specs.py`）、三贴片层报价矩阵与翻面分工/网表差分门禁（`test_m2_flip_and_diff.py`）、官网对账包导出（`test_exporter.py`）、`.eext` 打包完整性校验（`test_m4_eext_package.py`）、11 家模型协议适配/Tool-Calling Agent/防幻觉审计（`test_agent_and_providers.py`）、stdio MCP Server 全链路测试（`test_mcp_server.py`）以及 `cases/` 3 套标准考卷与 `evals/run_eval.py` 自动化横评回归（`test_cases_and_evals.py`）。

### 2. 一键接入主流 AI Agent 宿主（MCP Server）
运行 `uv run jlc-smt-saver mcp --print-config` 生成本机绝对路径配置，粘贴到 **Google Antigravity / Claude Code / Codex / Trae / QoderWork / WorkBuddy / ZCode / Kimi CLI / Cursor / DSH** 的 MCP 配置中即可直接调用 8 个 SMT 工程工具：
```json
{
  "mcpServers": {
    "jlc-smt-cost-saver": {
      "command": "uv",
      "args": ["--directory", "/path/to/jlc-smt-cost-saver", "run", "jlc-smt-saver", "mcp"]
    }
  }
}
```

### 3. CLI 核心命令实战
```bash
# 1) 本机嘉立创 EDA 专业版 CLI 环境自检、查看计价规则基线 & 11 家大模型厂商配置状态
uv run jlc-smt-saver doctor
uv run jlc-smt-saver rules-info
uv run jlc-smt-saver providers

# 2) 运行多厂商 Tool-Calling AI Agent（读懂网表拓扑、研判参数冲突与翻面语境并自动防幻觉审计）
uv run jlc-smt-saver agent \
  --provider deepseek \
  --project /path/to/MyBoard.eprj3 \
  --qty 5 \
  --prompt "按5片打样省到最便宜，插件我自己焊，绝不动高压轨与精密反馈，帮我研判冲突电阻和背面件" \
  --save-trace ./agent_trace.json

# 3) 一键输出四级优化账单 + 嘉立创三贴片层并列报价 + 缺失 C 编补绑/冲突拦截
# 方式 A：直接传入 .eprj2 / .eprj3 工程（支持 --board-index 指定多板工程中的某块板，--online 联网刷新实时库存）
uv run jlc-smt-saver optimize --project /path/to/MyBoard.eprj3 --qty 5

# 方式 B：传入已导出的 BOM + PnP + Netlist
uv run jlc-smt-saver optimize \
  --bom /path/to/BOM.csv \
  --pnp /path/to/PnP.csv \
  --netlist /path/to/netlist.json \
  --qty 5 \
  --export-plan ./plan.json

# 3) 基础体检与电路语境敏感红线扫描 / 多片数（5/20/50/100片）动态最优工艺档位模拟（支持 --board-area-cm2 触发 EDA >1㎡ 半价焊点优惠）
uv run jlc-smt-saver analyze --project /path/to/MyBoard.eprj3 --qty 5
uv run jlc-smt-saver simulate --project /path/to/MyBoard.eprj3 --qtys 5,20,50,150 --board-area-cm2 100 --exclude-plugins

# 4) 一键导出「优化前 before/ vs 优化后 after/」嘉立创官网实测对账包（含 CHECKOUT_VERIFY.md 三贴片层报价与回填表）
uv run jlc-smt-saver export-order \
  --bom /path/to/BOM.csv \
  --pnp /path/to/PnP.csv \
  --netlist /path/to/netlist.json \
  --gerber /path/to/Gerber.zip \
  --tiers green,yellow,blue \
  --out ./jlc_checkout_verify \
  --qty 5

# 5) 评估背面贴片翻回正面的几何空间（.epcb2 Courtyard 或 PnP）并输出 AI 整板语境研判线索
uv run jlc-smt-saver flip-check --project /path/to/MyBoard.eprj3 --clearance 0.6
# 或直接指定 .epcb2 文件
uv run jlc-smt-saver flip-check --epcb2 /path/to/Board.epcb2 --bom /path/to/BOM.csv --netlist /path/to/netlist.json

# 6) 克隆副本（或原地）写回 .eprj3 原理图与 PCB，并自动跑完 format validate + 冷重开网表等价 + ERC=0 + DRC 零回归闭环
uv run jlc-smt-saver apply \
  --project /path/to/MyBoard.eprj3 \
  --out-project ./MyBoard_optimized \
  --tiers green,yellow,blue \
  --qty 5
```

> 以上所有核心命令均支持 `--json` 输出结构化 JSON；其中 `analyze`、`optimize`、`export-order`、`simulate`、`apply` 均支持通过 `--rules <custom_rules.json>`、`--snapshot <custom_snapshot.json>` 与 `--online` 加载自定义校准规则、器件库快照或联网刷新实时库存（`rules-info` 亦支持 `--rules`）。
>
> **嘉立创 EDA 运行模式说明**：`LCEDA-Pro` CLI 无头打开本地 `.eprj3/.eprj2`、克隆安全副本回写与 `format validate` 文件校验适用于 **半离线（`HALF_OFFLINE`，推荐：本地工程 + 联网立创器件库）** 与 **纯离线（`OFFLINE`）** 模式；**在线模式（`ONLINE`）** 下工程托管在云端，请直接使用下方 **`.eext` 扩展面板** 在画布内一键优化写回（或导出本地 `.eprj3` 后再运行 CLI；CLI 亦预留 `session_id` 只读提取已打开会话的能力）。

### 4. 嘉立创 EDA 专业版 `.eext` 交互式扩展面板（在线 / 半离线 / 纯离线全模式支持）
扩展包完全零前端外部依赖、零 Node.js 构建依赖，在编辑器内原生运行，**支持在线（`ONLINE`）、半离线（`HALF_OFFLINE`）与纯离线（`OFFLINE`）全部三种运行模式**，打包即内嵌离线引擎与实库数据：
- **三层混合实时查库架构（实时主通道 + 离线快照兜底）**：
  - 在线与半离线模式下，扫描时自动调用编辑器原生 `eda.lib_Device.getByLcscIds`，实时识别整板任意立创料号的 `Basic/Extended` 分类、耐压、精度与封装；
  - 顶部内置 **「🌐 联网实时查库」** 按钮（勾选「允许外部交互」即可联网拉取实时库存、单价并按需搜索全量立创基础库）；
  - 同时内联 **108 颗离线实库快照**（含 **61 颗高频基础库**与 0805 红/黄/绿/白基础库 LED + **47 颗扩展库对照**），纯离线或断网环境也能 0 延迟完成比价、排雷与画布回写（AI 研判可连本机 Ollama 或使用「复制 AI 诊断包」）；全面兼容原理图页签与 PCB 页签（自动融合 `FootprintName` + `PnP` 直插/贴片属性）。
- **嘉立创 EDA 原生工业风 UI + 清晰视觉层级**：采用贴合嘉立创 EDA 专业版的浅灰白工程画布、立创蓝（`#1976d2`）与 `2px` 锐利直角控件；顶部「贴片层切换托盘（可点击）」与下方「经济型/标准型只读报价拆解面板 + 独立强化结论卡（突出最优实付总价并配醒目省钱绿标）」视觉严格区隔，一眼拍板。
- **清爽分层交互 + 排雷就地选型 + 任意片数动态求解（≥ 2 片）**：插件内统一命名为 **「SMT 省钱助手」**，支持**最低 2 片起贴的自由输入与常用片数快选**（自动拦截 `< 2` 片输入，批量变化时动态重算扩展料换料费与料价差平衡点）；表格默认「可应用方案」仅展示 100% 可勾选的 `安全替 / 待确认 / 改手焊`；**`下单排雷`** 页签收归真正卡单/防错焊风险（0 库存、伪编号、`Value/MPN` 冲突、缺 C 编），并对有明确基础库候选的冲突电阻/缺色 LED 提供**默认「暂不修改」的就地选型下拉框**（选定后立即重算并可一键批量写回），高压/高精度/不划算等“已自动保护跳过项”默认折叠收纳在表格底部不打扰；支持一键导出 `BOM_optimized.csv` 与写回当前原理图/PCB，平时零干扰，仅检测到新版时静默提示更新。

- **内置「AI 电路研判」入口（11 家全球模型预设 + 免 Key 复制诊断包）**：面板顶栏新增 **「AI 电路研判」**，默认 0 配置秒出确定性账单；遇到参数冲突、缺 C 编或背面翻面抉择时，可直接调用按「国内直连 / 海外主流 / 聚合本地」三段分组的 **11 家全球模型厂商**（DeepSeek / 通义千问 Qwen / 智谱 GLM / Kimi / 豆包 / 腾讯混元 / MiniMax / OpenAI GPT / Anthropic Claude / Google Gemini / Meta Llama，或 OpenRouter/硅基流动/本机 Ollama）结合局部网表拓扑研判，推荐料号经**实库候选白名单审计**后支持**一键采纳**；不填 Key 时亦可一键复制结构化网表诊断包给任意外部 AI。

#### 打包与安装步骤
1. 重新打包（或直接使用预构建产物 `extension/build/dist/jlc-smt-cost-saver_v0.2.0.eext`）：
   ```bash
   python3 extension/build_eext.py
   ```
2. 在嘉立创 EDA 专业版中点击 **高级 → 扩展管理器 → 导入**（V2 版为 **设置 → 扩展 → 扩展管理器**），选中 `.eext` 安装包并启用；
3. 打开任意原理图或 PCB，点击顶部菜单 **SMT 省钱助手 → 一键体检与省钱面板...** 即可开始体检、切换三贴片层比价、勾选并一键写回。
4. **免装编辑器预览**：也可直接用浏览器打开 `extension/iframe/panel.html`，点击 **🧪 加载演示板数据** 立即体验完整交互面板。

---

## 项目结构与关键文档

```text
jlc-smt-cost-saver/
├── README.md                                  # 项目总览、核心能力与复现指南（含参赛话题）
├── SKILL.md                                   # AI Agent Skill 规范与 7 条不可逾越安全红线
├── docs/
│   ├── DEV_PLAN.md                            # 项目规划、里程碑进度与冲刺看板
│   ├── PROPOSAL_AND_ACCEPTANCE.md             # 官方报名立项材料与加权目标验收表（G1–G7）
│   └── JLC_SMT_RULES_SPEC.md                  # 国内嘉立创 SMT 经济型/标准型/换料费规则与校准规范
├── src/jlc_smt_saver/                         # 确定性核心引擎 + 11 厂商 AI Agent + MCP Server（Python 3.11+ 零第三方依赖）
│   ├── cli.py                                 # 11 个 CLI 子命令入口（mcp/agent/providers/analyze/optimize/export-order/simulate/flip-check/apply/rules-info/doctor）
│   ├── mcp_server.py                          # 标准 JSON-RPC 2.0 stdio MCP Server（8 个工程工具 + 2 项上下文资源）
│   ├── llm_providers.py                       # 11 家全球大模型厂商适配器（原生支持 OpenAI / Anthropic / Gemini Tool-Calling）
│   ├── agent.py                               # 多轮 Tool-Calling AI Agent、2-hop 网表拓扑提取器与防幻觉/红线审计器
│   ├── parsers.py                             # EasyEDA Pro BOM / PnP / netlist.json 合并解析器
│   ├── specs.py                               # 容阻感 SI 归一化、封装归一化与电阻 MPN 阻值解码
│   ├── catalog.py                             # 108 颗离线快照 + JLCPCB 实时 API 客户端 + LCEDA-Pro 自检
│   ├── context_analyzer.py                    # 电路网表语境提取与耐压/精度/介质/NTC/引脚序红线校验
│   ├── cost_engine.py                         # 经济型/标准型/私有库成本求解 + 三贴片层并列报价矩阵
│   ├── optimizer.py                           # 绿/黄/蓝/红四级优化器（含缺失 C 编补绑与 Value/MPN 冲突拦截）
│   ├── pcb_flip.py                            # .epcb2 Courtyard / PnP 2D 翻面空间搜索与 AI 研判线索输出
│   ├── exporter.py                            # 官网对账下单包（before/ + after/ + CHECKOUT_VERIFY.md）导出器
│   ├── eda_extract.py & eda_writeback.py      # LCEDA-Pro 无头提取、.eprj3 三端写回与冷重开闭环门禁
│   ├── data/basic_parts_snapshot.json         # 108 颗实库校验快照（含 61 颗基础库 + 47 颗扩展库对照）
│   └── data/rules_cn_calibrated.json          # 国内嘉立创 SMT 官网实测校准规则集（三档加工费 ¥0.00 误差）
├── extension/                                 # 嘉立创 EDA 专业版 .eext 扩展面板与零依赖打包器
│   ├── extension.json                         # 扩展清单与菜单注册
│   ├── dist/index.js                          # 扩展入口脚本（官方 EasyEDA Pro IIFE 全局导出格式 `edaEsbuildExportName`）
│   ├── iframe/panel.html                      # 交互式省钱面板（三贴片层切换 + 四级勾选 + 一键写回）
│   ├── iframe/catalog_data.js                 # 内嵌 108 颗离线实库快照 JS
│   └── build_eext.py                          # 纯 Python .eext 打包与校验脚本
├── scripts/build_snapshot.py                  # 实库快照刷新与构建脚本
├── cases/                                     # 3 套仓库自包含标准化测试案例（单双面拐点 / 网表冲突 / 6 类防烧板陷阱）
├── evals/                                     # 多模型兼容性自动评测脚本（run_eval.py + providers.example.json）
└── tests/                                     # 自动化单元测试套件（44/44 全绿）
```

---

## 开源协议与声明

本项目代码采用 [MIT License](LICENSE) 开源。当前内置计价规则已基于国内嘉立创 SMT 官方报价 PDF 实测校准（`jlc-cn-calibrated-202612`，并固化为 [rules_cn_calibrated.json](src/jlc_smt_saver/data/rules_cn_calibrated.json)，支持通过 `--rules` 覆盖）；因元器件单价与平台活动会随市场动态波动，所有估算结果仅供设计期降本参考，最终价格与贴片可行性以嘉立创 SMT 官方下单计价页实时结果为准。
