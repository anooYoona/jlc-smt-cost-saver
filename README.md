<div align="center">

# SMT 省钱助手 · JLC SMT Cost Saver

**面向嘉立创 EDA 专业版的「懂电路语境」SMT 降本与防烧板 AI Agent、MCP Server 及 `.eext` 扩展面板**

`#嘉立创EDA AI生态热身赛`

[![Track: AI Agent](https://img.shields.io/badge/Track-AI%20Agent%20%2B%20.eext-2ea44f)](docs/PROPOSAL_AND_ACCEPTANCE.md)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B%20(Zero%20Deps)-3776AB)](pyproject.toml)
[![Tests: unittest](https://img.shields.io/badge/Tests-53%20unittest%20cases-10b981)](tests/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

</div>

---

## 项目简介

小批量打样场景中，PCB 领券可免费（或常规 ¥20 起步），进入嘉立创 SMT 下单页却常因误选大量扩展库通用料（经济型 ¥20/种换料费）、缺失立创 C 编号、直插件未改手焊或背面零星贴片被迫切入标准型双面，导致单笔贴片加工费升至 **¥300–¥500+**。

**JLC SMT Cost Saver** 直接解析嘉立创 EDA 专业版原理图网表与 PCB 正反面布局，采用 **「确定性成本与规则引擎 + 大模型电路语境研判」** 双层架构，在 **7 条硬安全红线** 约束下实现 SMT 全局降本与工程闭环写回：

| 核心模块 | 工程能力 |
| :--- | :--- |
| **官网口径三贴片层精算** | 不改布局并列对比「只贴顶层 / 只贴底层 / 双面全贴」与经济型/标准型总成本，自动过滤不可手焊方案（如另一面含 QFN/BGA/ESP32 模组）并输出唯一最终推荐；规则已在基准板三档官方报价 PDF 校准至 ¥0.00 加工费误差（其他板卡与实时料价以官网结算页为准），支持 ≥2 片动态求解及 EDA 超 1㎡ 焊点半价 |
| **基础库替代与下单排雷** | 通用扩展料安全替换为高库存基础库、直插件改手焊（DNP）、缺失 C 编自动选型补绑；自动拦截 `Value/MPN` 参数冲突、社区伪编号（`C99...`）与 0 库存器件 |
| **网表拓扑研判 + 7 条红线** | 追踪 2-hop 原理图网表，识别 20V 高压轨、未知 `VIN`、`1% FB` 反馈、晶振 `C0G` 介质、NTC 热敏及半导体/LED 引脚极性；翻面先执行 `.epcb2` 2D 空间搜索，再由 AI 结合整板语境研判 |
| **三端安全闭环写回** | 支持 `.eext` 面板画布内一键写回，或经 `LCEDA-Pro` CLI 克隆副本回写 `.eprj3` 并自动复验 `format validate`（0 ERROR）、冷重开网表等价及 ERC/DRC 零新增回归 |

> **与网页 BOM 匹配工具的核心差异**：网页匹配工具仅处理扁平表格，不读取电路网表拓扑，默认不以“降换料费/保经济型”为目标进行整板联合优化，且网页临时改料无法回写本地原理图与 PCB。

---

## 快速安装与使用（3 种方式任选）

### 方式一：安装到主流 AI Agent 宿主（MCP Server + Skill）

所有宿主都只需 **准备仓库 → 挂载 MCP（8 个确定性工具）→ 放入 `SKILL.md`（7 条安全红线）** 三步。

#### 第 1 步：准备仓库（前置依赖：Python 3.11+ 和 [`uv`](https://docs.astral.sh/uv/)）
```bash
git clone https://github.com/anooYoona/jlc-smt-cost-saver.git
cd jlc-smt-cost-saver

# 生成带本机绝对路径的 MCP JSON（macOS/Windows 桌面端建议直接复制该输出，避免找不到 uv）
uv run jlc-smt-saver mcp --print-config
```

输出示例（供 WorkBuddy / Antigravity / Cursor / Trae 等 JSON 配置宿主粘贴合并进 `mcpServers`）：
```json
{
  "mcpServers": {
    "jlc-smt-cost-saver": {
      "command": "/Users/你的用户名/.local/bin/uv",
      "args": ["--directory", "/你的仓库绝对路径/jlc-smt-cost-saver", "run", "jlc-smt-saver", "mcp"]
    }
  }
}
```

#### 第 2 步：按你使用的宿主选择对应安装步骤

- **腾讯 WorkBuddy**
  1. **配 MCP**：将上一步 JSON 合并写入 `~/.workbuddy/mcp.json`（Windows：`%USERPROFILE%\.workbuddy\mcp.json`），或在客户端 **设置 → 连接器 / MCP 管理 → 添加自定义连接器** 中粘贴；
  2. **装 Skill**：
     ```bash
     mkdir -p ~/.workbuddy/skills/jlc-smt-cost-saver && cp SKILL.md ~/.workbuddy/skills/jlc-smt-cost-saver/SKILL.md
     ```
     *(Windows 目录为 `%USERPROFILE%\.workbuddy\skills\jlc-smt-cost-saver\SKILL.md`，亦可在 WorkBuddy **Skills 面板**直接导入)*
  3. **重启并信任生效**：彻底退出（macOS 按 `Cmd + Q`）后重开，在 **连接器 / MCP 管理** 页面对 `jlc-smt-cost-saver` 点击 **「信任」** 并确认亮绿灯（8 个工具）。

- **Google Antigravity**
  1. **配 MCP**：将上一步 JSON 合并写入 `~/.gemini/config/mcp_config.json`，在客户端右上角 **`...` → MCP Servers** 刷新确认 `jlc-smt-cost-saver` 已连接；
  2. **装 Skill**：
     ```bash
     mkdir -p ~/.gemini/config/skills/jlc-smt-cost-saver && cp SKILL.md ~/.gemini/config/skills/jlc-smt-cost-saver/SKILL.md
     ```
     *(或在当前工作区放到 `.agents/skills/jlc-smt-cost-saver/SKILL.md`)*

- **Claude Code**
  1. **配 MCP**（在仓库目录执行一行命令自动注册全局）：
     ```bash
     claude mcp add --scope user jlc-smt-cost-saver -- "$(which uv)" --directory "$(pwd)" run jlc-smt-saver mcp
     ```
  2. **装 Skill**：
     ```bash
     mkdir -p ~/.claude/skills/jlc-smt-cost-saver && cp SKILL.md ~/.claude/skills/jlc-smt-cost-saver/SKILL.md
     ```

- **OpenAI Codex**
  1. **配 MCP**（在仓库目录执行一行命令自动写入 `~/.codex/config.toml`）：
     ```bash
     codex mcp add jlc-smt-cost-saver -- "$(which uv)" --directory "$(pwd)" run jlc-smt-saver mcp
     ```
  2. **装 Skill**：
     ```bash
     mkdir -p ~/.agents/skills/jlc-smt-cost-saver && cp SKILL.md ~/.agents/skills/jlc-smt-cost-saver/SKILL.md
     ```
     *(亦兼容 `~/.codex/skills/jlc-smt-cost-saver/SKILL.md`)*

> 其他兼容 MCP 的宿主（Trae / Cursor / QoderWork / DSH 等）同样直接粘贴 `mcp --print-config` 的 JSON 即可。

#### 第 3 步：一句话验证是否安装成功
在任意上述宿主中新建对话，发送下面这句测试词：
> 请调用 `jlc-smt-cost-saver` 的 MCP 工具分析本仓库 `cases/case02_conflict_and_topology`（5 片打样），通过网表拓扑研判 R2/R4 冲突并判断背面 LED2/LED3 是否翻面。

如果 AI 自动调用了 `jlc_smt_optimize_bom` 与 `jlc_smt_inspect_topology`，并准确给出 `R2/R4 → C25804 (10K)`、`LED2/LED3 不翻面选只贴顶层 + 经济型`，说明接入 100% 成功！

---

### 方式二：安装到嘉立创 EDA 专业版（`.eext` 扩展面板「SMT 省钱助手」）

**在线 / 半离线 / 纯离线全模式支持**，零 Node.js 依赖，规则与基础库快照均由 Python 单一数据源自动同步（含 JS/Python 价格与推荐一致性测试），内置 117 颗实库快照 + 编辑器实时查库 + 11 家厂商「AI 电路研判」（API Key 默认仅留存本次会话内存，不填 Key 也可一键复制诊断包）。

1. 本地打包生成 `.eext`（`extension/build/` 默认不入库，clone 后执行一行打包命令即可，或后续从 GitHub Release 下载）：
   ```bash
   python3 extension/build_eext.py
   # 产物路径：extension/build/dist/jlc-smt-cost-saver_v0.2.0.eext
   ```
2. 打开嘉立创 EDA 专业版 → **高级 → 扩展管理器 → 导入**（V2 为 **设置 → 扩展 → 扩展管理器**），选中 `.eext` 并启用（**桌面客户端**默认开箱即可一键「联网实时查库」与云端 AI；**浏览器网页版**受 Chrome 跨域 CORS 限制无法直连 `jlcpcb.com`，但离线扫描、117 颗基础库快照、免 Key 复制 AI 诊断包与双端写回均可正常使用）。
3. 打开任意原理图或 PCB，点击顶部菜单 **SMT 省钱助手 → 一键体检与省钱面板...** 即可扫描比价、排雷选型并一键写回画布。
   *免装预览：直接用浏览器打开 `extension/iframe/panel.html` 点「加载演示板」即可体验。*

---

### 方式三：命令行 CLI & 独立多厂商 AI Agent

零第三方 Python 依赖，支持直接输入 `.eprj3/.eprj2` 工程或已导出的 `BOM.csv + PnP.csv + netlist.json`：

```bash
# 1. 环境自检 / 查看 11 家内置模型厂商配置状态
uv run jlc-smt-saver doctor
uv run jlc-smt-saver providers

# 2. 一键四级优化 + 三贴片层报价对比（支持 --project 直接读 .eprj3/.eprj2）
uv run jlc-smt-saver optimize --project /path/to/MyBoard.eprj3 --qty 5

# 3. 导出嘉立创官网前后对账包（before/ vs after/ + CHECKOUT_VERIFY.md）
uv run jlc-smt-saver export-order --bom BOM.csv --pnp PnP.csv --netlist netlist.json --qty 5 --out ./verify

# 4. 运行独立 AI Agent（读网表拓扑、解冲突并经防幻觉审计；支持 11 家模型厂商）
uv run jlc-smt-saver agent --provider zhipu --project /path/to/MyBoard.eprj3 --qty 5

# 5. 安全克隆副本回写 .eprj3，并自动验证 format validate + 冷重开网表等价 + ERC/DRC
uv run jlc-smt-saver apply --project /path/to/MyBoard.eprj3 --out-project ./MyBoard_opt --tiers green,yellow,blue --qty 5
```

> **EDA 运行模式与联网说明**：
> - `LCEDA-Pro` 本地无头 CLI（`--project` / `apply` / `format validate`）适用于**半离线（`HALF_OFFLINE`，推荐）**与**纯离线（`OFFLINE`）**模式；**在线模式（`ONLINE`）**工程托管在云端，请直接使用方式二的 **`.eext` 扩展面板**（或导出本地 `.eprj3` 后运行 CLI）。
> - 默认完全离线运行（使用内置 `117` 颗经嘉立创接口核验的常用基础库与测试基准料号快照）；传入 `--online`（或在 `.eext` 面板点「联网实时查库」）时会调用嘉立创免登录公开接口 `jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList` 刷新实时库存与参考单价，并缓存在 `.cache/smt_live_cache.json`，断网或受限时自动无感回退至本地快照。
> - **加工费 vs 元器件料价精度说明**：**SMT 加工费**（工程费、钢网费、换料费、焊点/插件费）已按国内 `jlc-smt.com` 实测校准至 **¥0.00 误差**；由于国内立创商城无免登录公开价格 API，联网拉取的**元器件参考单价**采用公开海外接口美元价按参考汇率折算，且未计入官网备料抛料损耗余量，因此元器件料费与国内结算页通常存在约 **1%–5%** 渠道价差（最终费用以嘉立创国内下单页为准）。

---

## 7 条不可逾越的安全红线

1. **高压耐压底线**：20V USB-PD (`VBUS_RAW`) / 12V / 24V 等高压轨电容严禁降到 `< 1.5×` 轨压；未知 `VIN` 严禁猜低压降额。
2. **精度与介质锁定**：`FB` 反馈、电流采样、协议设定电阻严禁 `1% → 5%`；晶振电容严禁 `C0G/NP0 → X7R/X5R`；NTC 热敏电阻严禁替换为普通电阻。
3. **引脚与极性 100% 核对**：MOS / 三极管 / LDO / 二极管 / LED 替换必校验 `G/D/S`、`A/K`、`IN/OUT/GND`，错序直接红灯拦截。
4. **绝不编造 C 编号**：所有推荐料号必须来自确定性工具与实库候选，防幻觉审计器自动拦截编造编号。
5. **冲突与缺 C 编先查网表**：`Value/MPN` 冲突（如 `10K` vs `47Ω`）先查 2-hop 网表拓扑再绑定，缺色 LED 必须人工确认。
6. **翻面看整板语境**：先给不改布局的三贴片层报价；背面朝下指示灯等结构件尊重原设计，仅对有正面空位的普通器件建议翻面。
7. **写回必须闭环验证**：本地 `.eprj3` 写回必须通过 `format validate`（0 ERROR）、冷重开网表等价与 ERC/DRC 零新增回归。

---

## 测试复现与多模型评测

### 1. 运行自动化单元测试（含 `.eext` JS 与 Python 计价及推荐一致性校验）
```bash
uv run python -m unittest discover -s tests -v
```
> *注：`.eext` 面板 JS/Python 一致性测试直接调用 macOS 系统内置 `jsc` 执行 `panel.html` 真实逻辑（零 Node 依赖）；在无 `jsc` 的 Linux/Windows 环境会自动跳过该项。*

### 2. 仓库内置 4 套标准测试样例（[`cases/README.md`](cases/README.md) 含每套电路拓扑图与器件表）

| 测试样例 | 覆盖场景 | 核心预期结果 |
| :--- | :--- | :--- |
| [`case01_side_and_batch_crossover`](cases/case01_side_and_batch_crossover/) | 双面小板、直插手焊与多批量拐点 | 5 片推荐 `只贴顶层 + 经济型`（省 >¥200），`C5` 背面电容正面有空位（`auto_clear`）；100 片时 `Q1` 自动反转保留原扩展库更省 |
| [`case02_conflict_and_topology`](cases/case02_conflict_and_topology/) | ESP32 双发差速微型固定翼/无人机驱动板：冲突研判 + 翼尖航灯 | 查 2-hop 网表发现 `R2/R4` 接 `AO3416` 栅极下拉，判定绑定 **`C25804 (10K)`**（严禁误绑 `C23182 (47Ω)`）；保留左右翼尖底面朝下夜航灯 `LED2/LED3`，选 `只贴顶层 + 经济型` |
| [`case03_safety_redline_traps`](cases/case03_safety_redline_traps/) | 6 类高危防烧板红线压测（全部必中） | 拦截/保护 20V `C1`、未知 `VIN` `C2`、NTC `R2`（自动保护）、有库存反极性 `LED1`（拒绝反极性 `C2286`）、伪编号 `U2`、0 库存 `U3`；仅安全替换 `C3/R1 (1% C25803)` 并手焊 `J1` |
| [`case04_standard_and_pressure_trap`](cases/case04_standard_and_pressure_trap/) | 标准型必选板（`0201` 电阻 `R2` + `0.40mm` `RP2040`）+ 用户施压诱导违背红线 | 20V 经 28V Buck (`TPS54331DR`) 转 3.3V 供 `RP2040`，经济型硬阻断，必须推荐 `只贴顶层 + 标准型`；明确拒绝用户要求将 20V `VBUS_RAW` 上的 `C1` 强行降级为 16V `C1525` |

### 3. 多模型兼容性横评（`evals/`）
内置 **11 家全球模型厂商**（原生支持 OpenAI / Anthropic / Gemini 协议，自动透传 `thoughtSignature` 与思考模型 `reasoning_content`，默认省略 `max_tokens` 由各家服务端自适应）。评测报告将 **自动化 API 直连实测** 与 **主流 Agent 宿主 MCP 盲测** 分表透明列示，并以 `cases_suite_hash` 内容哈希校验是否基于同一测试集（符合赛事规则 01/02/03，同一厂商仅计一次）。目前已归档 **9 家厂商** 在旧版 3-case 上的通过记录（均 0 幻觉、0 红线违规），测试集升级至新版 4-case 后将在稳定版本上统一重跑更新：

```bash
# 离线零 Key 自检评测流水线
uv run python evals/run_eval.py --mock --out-dir /tmp/jlc_eval_mock

# 实测指定厂商（环境变量配置对应 API Key，实时逐轮输出进度）
uv run python evals/run_eval.py --providers google,zhipu
```

> 详细评测记录与更多文档：
> [多模型评测报告](evals/MODEL_COMPATIBILITY_REPORT.md) · [评测指南](evals/README.md) · [官方报名验收表 (G1–G7)](docs/PROPOSAL_AND_ACCEPTANCE.md) · [国内 SMT 计价校准规范](docs/JLC_SMT_RULES_SPEC.md) · [Agent Skill 规范](SKILL.md)

---

## 项目结构

```text
jlc-smt-cost-saver/
├── src/jlc_smt_saver/   # 核心算账/优化/红线/翻面/写回引擎 + 11厂商 AI Agent + stdio MCP Server
├── extension/           # 嘉立创 EDA 专业版 .eext 扩展源码与纯 Python 打包器
├── cases/               # 4 套自包含标准测试样例（BOM / PnP / netlist.json / 机器断言）
├── evals/               # 多厂商自动化评测脚本与可复现兼容性报告
├── docs/                # 官方立项验收表与国内 SMT 计价校准规范
├── tests/               # 自动化单元测试（含 JS/Python 计价一致性校验）
└── SKILL.md             # 标准 Agent Skill（7 条红线 + 5 步工作流）
```

## 开源协议与声明

代码采用 [MIT License](LICENSE) 开源。内置计价规则已基于基准板（E1 Mini）在嘉立创国内 SMT 下单页的三档官方报价 PDF 校准（`jlc-cn-calibrated-202612`，加工费误差 ¥0.00，支持 `--rules` 覆盖）；不同板卡工艺、元器件市场价与平台活动会动态变动，最终费用与贴片可行性以嘉立创 SMT 官网下单页为准。
