<div align="center">

# JLC SMT Cost Saver · 嘉立创 SMT 选料省钱与工艺闭环 AI 助手

**懂电路语境的 AI + EDA 降本工程师 · Context-Aware SMT Cost & Process Optimizer for JLCEDA Pro**

`#嘉立创EDA AI生态热身赛`

[![Track: AI Agent](https://img.shields.io/badge/Track-AI%20Agent%20%2B%20.eext-2ea44f)](docs/PROPOSAL_AND_ACCEPTANCE.md)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B%20(Zero%20Deps)-3776AB)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

*不再因为几颗扩展库阻容或 2 颗背面器件，把 ¥2 打样板贴成 ¥350 标准型！*<br>
直连 **嘉立创 EDA 专业版 CLI (`LCEDA-Pro`) + `.eprj3` 工程 + `.eext` 扩展面板**：读懂原理图网络语境与 PCB 布局，全局求解最省钱的贴片组合，红线拦截烧板风险，原地写回 `.eprj3` 并验证网表等价与 `0 ERC / 0 DRC`。

</div>

---

## 为什么做这个工具？与官方 SMT 选型工具有何本质区别？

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
    B --> D["国内嘉立创 SMT 成本与工艺引擎 (cost_engine.py)"]
    C --> E["AI Agent 决策层 (SKILL.md + 多模型 Runner)"]
    D --> E
    E --> F["四级安全方案: 绿灯自动替 / 黄灯确认 / 蓝灯手焊 / 红灯拦截"]
    F --> G["LCEDA-Pro CLI / .eext 面板原地写回"]
    G --> H["网表等价 + format validate + ERC=0 + DRC=0 闭环导出"]
```

---

## 快速开始（Python 3.9+ 纯标准库，零外部依赖）

### 1. 运行离线单元测试
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

### 2. 分析任意 EasyEDA Pro 导出的工程资产（BOM + PnP + Netlist）
```bash
# 按默认 5 片打样分析 SMT 费用、扩展库明细与敏感网络保护红线
PYTHONPATH=src python3 -m jlc_smt_saver analyze \
  --bom /path/to/BOM.csv \
  --pnp /path/to/PnP.csv \
  --netlist /path/to/netlist.json \
  --qty 5

# 对比不同打样片数（5 片 vs 50 片）与裁剪假设下的经济型/标准型动态最优解
PYTHONPATH=src python3 -m jlc_smt_saver simulate \
  --bom /path/to/BOM.csv \
  --pnp /path/to/PnP.csv \
  --netlist /path/to/netlist.json \
  --qtys 5,20,50,100
```

---

## 项目目录结构

```text
jlc-smt-cost-saver/
├── README.md                         # 项目总览与复现说明（含参赛话题）
├── SKILL.md                          # AI Agent Skill 规范（兼容主流 Agent 宿主）
├── docs/
│   ├── PROPOSAL_AND_ACCEPTANCE.md    # 官方报名立项材料与加权目标验收表（G1–G7）
│   └── JLC_SMT_RULES_SPEC.md         # 国内嘉立创 SMT 经济型/标准型/换料费规则规范
├── src/jlc_smt_saver/                # 确定性核心引擎（Python 3.9+ 零依赖）
│   ├── models.py                     # 器件、网表语境、成本拆解、红线告警数据结构
│   ├── rules.py                      # 国内嘉立创 SMT 计价与工艺阈值配置
│   ├── parsers.py                    # EasyEDA Pro UTF-16 LE BOM/PnP 与 netlist.json 解析
│   ├── context_analyzer.py           # 高压轨/FB分压/采样/晶振/ESD 敏感网络提取
│   ├── cost_engine.py                # 经济型 vs 标准型门槛诊断与全局成本求解器
│   └── cli.py                        # CLI 入口（analyze / simulate / rules-info）
├── cases/                            # ≥ 3 个自有版权端到端测试案例 + 异常陷阱回归集
├── evals/                            # 多模型兼容性自动评测框架与实测报告
├── extension/                        # 嘉立创 EDA 专业版 .eext 扩展面板工程
└── tests/                            # 自动化单元测试套件
```

---

## 核心交付与路线图

- [x] **M0 立项与基础引擎**：完成官方立项验收表、国内规则规范、EasyEDA Pro UTF-16/Netlist 解析器、电路语境红线提取器与经济型/标准型成本求解器 v0.1。
- [ ] **M1 国内嘉立创 SMT 口径实测校准**：对齐国内下单页真实计价误差与离线基础库索引快照。
- [ ] **M2 绿/黄/蓝/红替换引擎 + `.eprj3` 三端写回闭环**：接入 `LCEDA-Pro` CLI 与 `.epcb2` 背面翻面空间评估，闭环验证网表等价 + `0 ERC / 0 DRC`。
- [ ] **M3 3+ 端到端测试案例与多模型横评**：完成 6–10+ 家大模型厂商自动化横评与可复现日志归档。
- [ ] **M4 `.eext` 扩展面板 UI**：开发并打包嘉立创 EDA 专业版侧边栏扩展包，提交扩展广场审核。
- [ ] **M5 一镜到底演示视频与社区验证**：完整录制优化前后嘉立创 SMT 官网真机报价对比与异常拦截演示。

---

## 开源协议与声明

本项目代码采用 [MIT License](LICENSE) 开源。SMT 费用估算模型仅供设计期降本参考，最终价格与贴片可行性以嘉立创 SMT 官方下单计价页实时结果为准。
