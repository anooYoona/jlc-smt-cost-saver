<div align="center">

# JLC SMT Cost Saver · 嘉立创 SMT 选料省钱与工艺闭环 AI 助手

**懂电路语境的 AI + EDA 降本工程师 · Context-Aware SMT Cost & Process Optimizer for JLCEDA Pro**

`#嘉立创EDA AI生态热身赛`

[![Track: AI Agent](https://img.shields.io/badge/Track-AI%20Agent%20%2B%20.eext-2ea44f)](docs/PROPOSAL_AND_ACCEPTANCE.md)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B%20(uv%20%2F%20Zero%20Deps)-3776AB)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

*不再因为几颗扩展库阻容或 2 颗背面器件，把 ¥2 打样板贴成 ¥350 标准型！*<br>
直连 **嘉立创 EDA 专业版 CLI (`LCEDA-Pro`) + `.eprj3` 工程 + `.eext` 扩展面板**：读懂原理图网络语境与 PCB 布局，全局求解最省钱的贴片组合，红线拦截烧板风险，原地写回 `.eprj3` 并验证网表等价与 `0 ERC / 0 DRC`。

</div>

---

## 与「嘉立创官方 SMT 选型工具」的本质区别

| 维度 | 嘉立创官方 SMT 选型工具 / 器件管理器 | **JLC SMT Cost Saver（本项目）** |
| :--- | :--- | :--- |
| **工程视野** | 仅看扁平 BOM 表格，不读原理图连接关系 | **深度解析 `.eprj3` 原理图网表 + PCB 正反面布局**，自动识别 20V 高压轨、`FB` 反馈分压、电流采样、晶振负载等敏感网络 |
| **安全护栏** | 机械按封装/关键词推荐，不校验引脚序与耐压语境 | **确定性红线 + AI 语境双保险**：锁死耐压/精度/介质不降级，强制校验 `G/D/S`、`A/K`、`IN/OUT/GND` 引脚序，防烧板 |
| **省钱算法** | 逐行手工翻找替换，不联动整板工艺门槛 | **整板全局成本求解器**：同时求解经济型 vs 标准型门槛、背面零星件翻面空间检查、打样片数（5 片 vs 50 片）动态最优解与插件手焊裁剪（DNP） |
| **工程闭环** | 网页临时替料不回写本地工程，形成长期“工程债” | **三端联动写回闭环**：原地回写 `.eprj3` 原理图 → 同步 PCB → 复验网表 100% 等价 + `0 ERC / 0 DRC` → 导出新 BOM / PnP |

---

## 系统架构（AI 负责电路语境，确定性引擎负责算账与安全）

```mermaid
flowchart LR
    A[".eprj3 工程 / BOM / PnP / netlist.json"] --> B["确定性解析层 (parsers.py)"]
    B --> C["电路语境提取器 (context_analyzer.py)"]
    B --> D["双数据源基础库与库存索引 (catalog.py)"]
    C --> E["四级安全优化与成本求解器 (optimizer.py + cost_engine.py)"]
    D --> E
    E --> F["AI Agent 语境决策层 (SKILL.md + 多模型 Runner)"]
    F --> G["LCEDA-Pro CLI / .eext 面板原地写回"]
    G --> H["网表等价 + format validate + ERC=0 + DRC=0 闭环导出"]
```

---

## 快速开始（Python 3.11+ · 推荐 `uv` · 零第三方依赖）

仓库内置 `.python-version`（`3.11`）且不依赖任何第三方 Python 包，支持 `uv` 一键运行或原生 `python3`（3.11–3.15+）直接运行。

### 1. 运行自动化单元测试
```bash
# 使用 uv（推荐，自动对齐 Python 3.11 基线）
uv run python -m unittest discover -s tests -v

# 或使用本机 Python 3.11+
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

### 2. 一键分析、优化并导出「嘉立创官网对账下单包」
```bash
# 方式 A：直接传入嘉立创 EDA 工程文件（.eprj2 / .eprj3，自动驱动本机 LCEDA-Pro 提取）
uv run jlc-smt-saver optimize --project /path/to/MyBoard.eprj3 --qty 5

# 方式 B：传入已导出的 BOM + PnP + Netlist
uv run jlc-smt-saver optimize \
  --bom /path/to/BOM.csv \
  --pnp /path/to/PnP.csv \
  --netlist /path/to/netlist.json \
  --qty 5

# 一键生成「优化前 before/ vs 优化后 after/」可直接上传嘉立创 SMT 官网计价核验的 BOM + PnP 文件包
uv run jlc-smt-saver export-order \
  --bom /path/to/BOM.csv \
  --pnp /path/to/PnP.csv \
  --netlist /path/to/netlist.json \
  --gerber /path/to/Gerber.zip \
  --out ./jlc_checkout_verify \
  --qty 5

# 评估双面贴片背面零星器件翻回正面的无干涉落位坐标（解锁经济型免钢网）
uv run jlc-smt-saver flip-check --project /path/to/MyBoard.eprj3

# 原地（或克隆副本）安全写回 `.eprj3` 原理图与 PCB，并自动跑完 format validate + 冷重开网表等价 + ERC/DRC 零回归闭环
uv run jlc-smt-saver apply \
  --project /path/to/MyBoard.eprj3 \
  --out-project ./MyBoard_optimized \
  --tiers green,yellow,blue \
  --qty 5
```

### 3. 安装嘉立创 EDA 专业版 `.eext` 交互式扩展面板
1. 重新打包（或直接取 `extension/build/dist/jlc-smt-cost-saver_v0.1.0.eext`）：
   ```bash
   python3 extension/build_eext.py
   ```
2. 在嘉立创 EDA 专业版中点击 **高级 → 扩展管理器 → 导入**，选中 `.eext` 安装包启用；
3. 打开任意原理图或 PCB，点击顶部菜单 **SMT 省钱助手 → 一键体检与省钱面板...** 即可可视化扫描、勾选并一键写回。

---

## 项目结构与关键文档

```text
jlc-smt-cost-saver/
├── README.md                         # 使用说明与复现指南（含参赛话题）
├── SKILL.md                          # AI Agent Skill 规范（兼容主流 Agent 宿主）
├── docs/
│   ├── PROPOSAL_AND_ACCEPTANCE.md    # 官方报名立项材料与加权目标验收表（G1–G7）
│   └── JLC_SMT_RULES_SPEC.md         # 国内嘉立创 SMT 经济型/标准型/换料费规则规范
├── src/jlc_smt_saver/                # 确定性核心引擎（Python 3.11+ 零依赖）
├── cases/                            # ≥ 3 个自有版权端到端测试案例 + 异常陷阱回归集
├── evals/                            # 多模型兼容性自动评测框架与实测报告
├── extension/                        # 嘉立创 EDA 专业版 .eext 扩展面板工程
└── tests/                            # 自动化单元测试套件
```

---

## 开源协议与声明

本项目代码采用 [MIT License](LICENSE) 开源。SMT 费用估算模型仅供设计期降本参考，最终价格与贴片可行性以嘉立创 SMT 官方下单计价页实时结果为准。
