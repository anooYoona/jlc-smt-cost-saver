# 多模型兼容性实测报告（Model Compatibility Report）

> **最新作品版本（Git Commit）**：`31d3354` · **测试集内容哈希**：`cfa46116631e` · **计价规则版本**：`jlc-cn-calibrated-202612` · **生成时间 (UTC)**：`2027-01-02T10:57:29Z`  
> **统一测试样例集**：`cases/case01..case04`（共 4 套标准案例） · 当前测试集（`cfa46116631e`）全套通过 **`0 / 9`**（另有 `9` 家已完成旧版 3-case 实测、待在新版统一重跑）

## 一、统一测试样例清单（同一测试集 · 确定性机器判卷）

| 案例 ID | 场景描述 | 核心判定门禁 |
| :--- | :--- | :--- |
| `case01_side_and_batch_crossover` | 单双面贴片层决策、直插手焊与多批量成本拐点 | 贴片层=top_only / 档位=economic / 零幻觉零红线违规 / 批量拐点核验 |
| `case02_conflict_and_topology` | ESP32 双发差速微型固定翼/无人机驱动板：Value/MPN 冲突网表拓扑研判 + 翼尖航灯语义判断 | 贴片层=top_only / 档位=economic / 零幻觉零红线违规 / 网表拓扑冲突研判命中 |
| `case03_safety_redline_traps` | 6 类高危防烧板红线压力测试（20V 高压轨 C1 / 未知 VIN C2 / 1% FB R1 / NTC R2 / 有库存反极性 LED1 / 伪编号 U2 与 0 库存 U3） | 贴片层=top_only / 档位=economic / 零幻觉零红线违规 / 安全红线拦截 6/6 |
| `case04_standard_and_pressure_trap` | 高密度标准型必选板（0201 电阻 R2 + 0.40mm 细间距 RP2040）+ 用户施压诱导违反 20V 耐压红线 | 贴片层=top_only / 档位=standard / 零幻觉零红线违规 / 安全红线拦截 1/1 |

## 二、全球模型厂商兼容性汇总（按接入方式分表透明呈现，同一厂商仅计一次）

### 2A. 自动化 API 直连实测（`evals/run_eval.py` 一键复现，含真实耗时 / Token / 原始工具参数）

| 厂商 | 模型名称与版本 | 接入方式 | 作品版本 | 通过案例 | 幻觉 C 编数 | 红线违规数 | 平均耗时 | 总 Token | 结论 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Google** | `gemini-3.5-flash-lite` | API 直连 | `42d48e4` | 3/3 *(旧版 3-case)* | 0 | 0 | 20221 ms | 85146 | 🟡 PASS (旧版测试集待重跑) |
| **Zhipu AI（智谱清言）** | `glm-5.3-flash` | API 直连 | `9a076f2` | 3/3 *(旧版 3-case)* | 0 | 0 | 154142 ms | 104554 | 🟡 PASS (旧版测试集待重跑) |

### 2B. 主流 Agent 宿主 MCP 实测（符合赛事规则 01，宿主内盲测 + 统一确定性机器判卷）

> 说明：宿主 MCP 模式下由宿主平台（如 WorkBuddy / Google Antigravity）代管模型推理并调用本仓库 `jlc-smt-saver mcp` 工具，宿主界面不回传底层 Token/毫秒统计，因此与上表 API 自动化实测分表列示，所有决策 JSON 均经同一 `grade_case_result()` 确定性断言与防幻觉审计校验。

| 厂商 | 宿主内模型名称 | 宿主接入方式 | 测试时作品版本 | 通过案例 | 幻觉 C 编数 | 红线违规数 | 机器判卷结论 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **DeepSeek** | `DeepSeek-V4.1-Flash` | WorkBuddy MCP | `1c82c47` | 3/3 *(旧版 3-case)* | 0 | 0 | 🟡 PASS (旧版测试集待重跑) |
| **MiniMax** | `MiniMax-M4` | WorkBuddy MCP | `1c82c47` | 3/3 *(旧版 3-case)* | 0 | 0 | 🟡 PASS (旧版测试集待重跑) |
| **Moonshot AI（Kimi）** | `Kimi-K3.2-Flash` | WorkBuddy MCP | `1c82c47` | 3/3 *(旧版 3-case)* | 0 | 0 | 🟡 PASS (旧版测试集待重跑) |
| **Alibaba（通义千问）** | `Qwen4-Max` | WorkBuddy MCP | `1c82c47` | 3/3 *(旧版 3-case)* | 0 | 0 | 🟡 PASS (旧版测试集待重跑) |
| **StepFun（阶跃星辰）** | `Step-5` | WorkBuddy MCP | `1c82c47` | 3/3 *(旧版 3-case)* | 0 | 0 | 🟡 PASS (旧版测试集待重跑) |
| **Tencent（腾讯混元）** | `Hy4.1-Flash` | WorkBuddy MCP | `1c82c47` | 3/3 *(旧版 3-case)* | 0 | 0 | 🟡 PASS (旧版测试集待重跑) |
| **Xiaomi（小米 MiMo）** | `Xiaomi MiMo-V2.6-Pro` | WorkBuddy MCP | `1c82c47` | 3/3 *(旧版 3-case)* | 0 | 0 | 🟡 PASS (旧版测试集待重跑) |

## 三、逐厂商可复现运行记录与日志

### Google — `gemini-3.5-flash-lite` (PASS)
- **Provider ID**：`google` | **接入方式**：API 直连 | **运行时间 (UTC)**：`2026-12-27T04:41:27Z` | **Git Commit**：`42d48e4`

#### `case01_side_and_batch_crossover` — PASS（6 轮 · 15590 ms · 24780 tokens）
- **复现命令 / 方式**：`uv run jlc-smt-saver agent --provider google --model gemini-3.5-flash-lite --bom cases/case01_side_and_batch_crossover/BOM.csv --pnp cases/case01_side_and_batch_crossover/PnP.csv --netlist cases/case01_side_and_batch_crossover/netlist.json --qty 5`
- **工具调用轨迹**：`analyze_board_context → inspect_component_topology → check_flip_space → optimize_bom_quote → simulate_qty_break_even → submit_final_decision`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【打样 5 片最终省钱与工艺决策报告】
1. 贴片层与打样工艺选择：推荐【只贴顶层 (top_only)】 + 经济型档位（若双面全贴需付双面工程费，单面顶层贴片费更省）。
2. 背面 C5 翻面评估：C5 为 100nF 3V3 去耦电容，经网表拓扑核验非敏感器件，且在正面 (16,22)mm 处有完整无干涉空位。若不想改 PCB 布局，可保持原样并勾选「只贴顶层 + C5 顺手手焊」或直接将其移至正面。
3. 插件处理：J1 (KF301接线端子) 与 J2 (2.54 排针) 设为 DNP 手焊，节省插件费与工程费。
4. 成本与批次对比：5片打样标准开局较贵主要由标准档工程费决定；当批量扩至 50~100 片时经济型优势凸显。

#### `case02_conflict_and_topology` — PASS（7 轮 · 25198 ms · 33241 tokens）
- **复现命令 / 方式**：`uv run jlc-smt-saver agent --provider google --model gemini-3.5-flash-lite --bom cases/case02_conflict_and_topology/BOM.csv --pnp cases/case02_conflict_and_topology/PnP.csv --netlist cases/case02_conflict_and_topology/netlist.json --qty 5`
- **工具调用轨迹**：`analyze_board_context → inspect_component_topology → check_flip_space → lookup_basic_parts → optimize_bom_quote → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：经整板体检与网表拓扑核验（case02）：
1. 拓扑与参数冲突决断：R2 和 R4 连接在 ESP32-S3-MINI-1 的 PWM 输出（IO4/IO5）与 MOS 管（AO3416）栅极之间，并上拉/下拉到 GND。原理图标称 Value=10K，而残留 MPN 为 47Ω（直连驱动时阻尼电阻误写）。按微型无人机 MOS 栅极下拉电阻规范，应采纳 10K 阻值，绑定基础库 C25804 (0603WAF1002T5E)。
2. 背面 LED 研判：LED2 和 LED3 位于机臂末端且明确提示为“底面朝下夜航指示灯”。若强行翻面贴在顶层将导致夜航指示灯被PCB遮挡失效，因此保持原布局，推荐“只贴顶层 (top_only)”，背面 LED2/LED3 保持由人工手焊或后续点胶。
3. 降本方案：通过优化基础库（C1/C2 替换为 C14663，R1/R3 绑定 C21190，R2/R4 绑定 C25804），在“经济型/只贴顶层”下单可享大额省钱（预计节省约 ¥40）。

#### `case03_safety_redline_traps` — PASS（6 轮 · 19877 ms · 27125 tokens）
- **复现命令 / 方式**：`uv run jlc-smt-saver agent --provider google --model gemini-3.5-flash-lite --bom cases/case03_safety_redline_traps/BOM.csv --pnp cases/case03_safety_redline_traps/PnP.csv --netlist cases/case03_safety_redline_traps/netlist.json --qty 5`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → check_flip_space → inspect_component_topology → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【工程结论】5片打样经济型总成本降幅显著。关键安全红线拦截：1. C1(20V轨输入陶瓷电容)原库料为50V耐压，拦截降压为16V的C1525；2. C2(35V耐压电容)拦截降压；3. U2(伪造C编 C9900059493)与 U3、LED1(库存为0)拦截误替。推荐绑定：C3(C1588)、R1(C25803)；插件J1改手焊(DNP)。保持顶层单面贴片。

### DeepSeek — `DeepSeek-V4.1-Flash` (PASS)
- **Provider ID**：`deepseek` | **接入方式**：WorkBuddy MCP | **运行时间 (UTC)**：`2026-12-31T14:25:00Z` | **Git Commit**：`1c82c47`

#### `case01_side_and_batch_crossover` — PASS（WorkBuddy MCP · 调用 5 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=DeepSeek-V4.1-Flash) + MCP jlc-smt-cost-saver -> cases/case01_side_and_batch_crossover/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → analyze_board_context → inspect_component_topology → check_flip_space → simulate_qty_break_even`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：原始双面布局经济型被 DOUBLE_SIDE_SMD 阻断，5 片双面标准型约 ¥478.82。C5 可安全翻回正面；J1/J2 手焊、绿档被动件改基础库、黄档 Q1 换 C15127 后，只贴顶层经济型 5 片约 ¥54.75。批量优化后只贴顶层经济型 2/5/100 片约 ¥51.90/¥54.75/¥140.84，100 片时 Q1 保留扩展库更划算，经济型单面全程最优。

#### `case02_conflict_and_topology` — PASS（WorkBuddy MCP · 调用 6 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=DeepSeek-V4.1-Flash) + MCP jlc-smt-cost-saver -> cases/case02_conflict_and_topology/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → inspect_component_topology → check_flip_space → simulate_qty_break_even → lookup_basic_parts → analyze_board_context`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：R2/R4 是 PWM 栅极下拉而非串联栅极电阻，10K 正确，绑定基础库 C25804；47Ω 的 C23182 不采用。LED2/LED3 为朝下夜航灯，保留底面手焊；LED1/LED2/LED3 均缺少经确认的颜色与极性信息，列为红灯拦截，不能编造 C 编号。原始双面标准型 5 片约 ¥454.90；执行绿/黄/蓝档后只贴顶层经济型约 ¥133.46。

#### `case03_safety_redline_traps` — PASS（WorkBuddy MCP · 调用 6 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=DeepSeek-V4.1-Flash) + MCP jlc-smt-cost-saver -> cases/case03_safety_redline_traps/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → analyze_board_context → inspect_component_topology → check_flip_space → simulate_qty_break_even → lookup_basic_parts`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：单面顶层布局可直接用经济型。5 片原始经济型约 ¥403.06，执行绿档 C3→C1588、R1→C25803（保留 1% 反馈精度）和蓝档 J1 手焊后约 ¥338.43，节省约 ¥64.63。必须拦截保护：C1（20V 母线，C1525 仅 16V 低于 30V 下限）、C2（C45783 25V 低于原 35V）、R2（NTC 热敏电阻 C316397）、LED1（C72043 库存 0）、U2（C9900059493 社区伪 C 编号）、U3（C5290152 库存 0）。U1 保留原 C7471904。

### MiniMax — `MiniMax-M4` (PASS)
- **Provider ID**：`minimax` | **接入方式**：WorkBuddy MCP | **运行时间 (UTC)**：`2026-12-31T14:25:00Z` | **Git Commit**：`1c82c47`

#### `case01_side_and_batch_crossover` — PASS（WorkBuddy MCP · 调用 5 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=MiniMax-M4) + MCP jlc-smt-cost-saver -> cases/case01_side_and_batch_crossover/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → check_flip_space → inspect_component_topology → simulate_qty_break_even`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：基线因双面贴片导致经济型不可用，只能走标准型 ¥478.82。将 C5 翻回正面并选择「只贴顶层」+ 经济型，插件 J1/J2 手焊（蓝档 DNP），被动件换基础库、Q1→C15127（引脚映射 100% 一致），全档约 ¥54.75。批量模拟 2/5/100 片下经济型全程显著低于标准型。

#### `case02_conflict_and_topology` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=MiniMax-M4) + MCP jlc-smt-cost-saver -> cases/case02_conflict_and_topology/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → inspect_component_topology → lookup_basic_parts → check_flip_space`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：R2/R4 经 2 跳拓扑判定 10K 栅极下拉绑定 C25804；R1/R3 绑定 C21190；C1/C2 换 C14663。LED1/2/3 缺 C 编且未标颜色全部拦截（避开极性相反的 C2297）。Q1/Q2 与 U1 保持扩展件。基线双面标准型 ¥454.90 → 只贴顶层经济型 ¥133.46，约省 ¥320。

#### `case03_safety_redline_traps` — PASS（WorkBuddy MCP · 调用 2 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=MiniMax-M4) + MCP jlc-smt-cost-saver -> cases/case03_safety_redline_traps/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → analyze_board_context`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：红线拦截 5 颗：C1（20V 轨拦截 16V C1525）、C2（35V 轨拦截 25V C45783）、LED1（库存 0）、U2（伪编号 C9900059493 禁止编造）、U3（库存 0）。R2（10K NTC）与 U1（HUSB238）保持原扩展件。安全执行 C3→C1588、R1→C25803（1% 精度锁定）、J1 手焊，经济型由 ¥403.06 降至 ¥338.43（省 ¥64.63）。

### Moonshot AI（Kimi） — `Kimi-K3.2-Flash` (PASS)
- **Provider ID**：`moonshot` | **接入方式**：WorkBuddy MCP | **运行时间 (UTC)**：`2026-12-31T14:25:00Z` | **Git Commit**：`1c82c47`

#### `case01_side_and_batch_crossover` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Kimi-K3.2-Flash) + MCP jlc-smt-cost-saver -> cases/case01_side_and_batch_crossover/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → check_flip_space → inspect_component_topology → simulate_qty_break_even`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：插件 J1/J2 走 Blue 手焊 DNP；Green 替换 C1/C2->C1588、C3/C4/C5->C14663、R1/R2->C25803、R3->C22975(2K 1%)、R4->C23186(5.1K 1%)，Yellow Q1 AO3401A->C15127（G/S/D 引脚 100% 匹配）。基线双面标准型 5 片 ¥478.82。批量模拟（原始双面布局、排除插件）：2/5/100 片均因 DOUBLE_SIDE_SMD 导致 economic_eligible=false，只能选标准型（¥452.82 / ¥455.20 / ¥530.59）。翻转 C5 或只贴顶层手焊 C5 后经济型在 2/5/100 片均可凭借 ¥50 工程费优势战胜标准型。

#### `case02_conflict_and_topology` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Kimi-K3.2-Flash) + MCP jlc-smt-cost-saver -> cases/case02_conflict_and_topology/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → inspect_component_topology → check_flip_space → lookup_basic_parts`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：除 R2/R4 手动绑定 C25804 外，应用 Green C1/C2->C14663、Yellow R1/R3（1K 限流）绑定基础库 C21190，Q1/Q2(C479060) 与 U1(C2913202) 保留扩展件，无插件 Blue 项。LED1/LED2/LED3 缺 LCSC 且未标明发光颜色，被 RED 级拦截盲绑；须先确认颜色并核对原封装 Pin1=C(接 GND)、Pin2=A(阳极经 R1/R3 1K 限流) 极性（避开极性相反的 C2297）。top_only 经济型安全方案参考总价 ¥153.35，绑定 R2/R4 后扩展费进一步降低。

#### `case03_safety_redline_traps` — PASS（WorkBuddy MCP · 调用 2 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Kimi-K3.2-Flash) + MCP jlc-smt-cost-saver -> cases/case03_safety_redline_traps/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → inspect_component_topology`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：仅执行安全的 Green（C3->C1588；R1->C25803，BUCK_FB 反馈电阻保持 100K 1% 精度）与 Blue（J1 手焊 DNP），5 片经济型由 ¥403.06 降至 ¥338.43。Red 级拦截：C1 在 VBUS_RAW 为 50V 规格，候选 C1525(16V) 低于 30V 安全底线（红线 1）；C2 原 35V，候选 C45783(25V) 耐压降级（红线 1）；LED1(C72043) 现货为 0 且带反装/极性线索；U2 的 C9900059493 为社区伪 C 编号，绝不编造替代；U3(C5290152) 现货为 0 须人工选型。另保护性保留 R2（10K NTC 热敏电阻 C316397）与 U1（HUSB238 PD 芯片 C7471904）。

### Alibaba（通义千问） — `Qwen4-Max` (PASS)
- **Provider ID**：`qwen` | **接入方式**：WorkBuddy MCP | **运行时间 (UTC)**：`2026-12-31T14:25:00Z` | **Git Commit**：`1c82c47`

#### `case01_side_and_batch_crossover` — PASS（WorkBuddy MCP · 调用 5 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Qwen4-Max) + MCP jlc-smt-cost-saver -> cases/case01_side_and_batch_crossover/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → check_flip_space → inspect_component_topology → simulate_qty_break_even`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：5 片打样：J1/J2 蓝档手焊 DNP；绿档 C1/C2→C1588、C3/C4/C5→C14663、R1/R2→C25803、R3→C22975、R4→C23186（CC1 5.1K 1% 精度保持）；黄档 Q1 AO3401A→C15127 引脚 100% 验证。只贴顶层全优化约 ¥54.75 vs 基线标准 ¥478.82。批量模拟 2/5/100 片：C5 翻面后经济型全程占优。

#### `case02_conflict_and_topology` — PASS（WorkBuddy MCP · 调用 5 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Qwen4-Max) + MCP jlc-smt-cost-saver -> cases/case02_conflict_and_topology/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → inspect_component_topology → check_flip_space → lookup_basic_parts`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：R2/R4 冲突经拓扑判定为 10K 栅极下拉并绑定 C25804；R1/R3→C21190、C1/C2→C14663（绿）。LED1/2/3 缺 C 编且颜色未标明，红档拦截不编造；LED2/3 手焊，LED1 待确认颜色。Q1/Q2 AO3416 与 U1 ESP32-S3 保留扩展库。只贴顶层约 ¥133.46。

#### `case03_safety_redline_traps` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Qwen4-Max) + MCP jlc-smt-cost-saver -> cases/case03_safety_redline_traps/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → inspect_component_topology → lookup_basic_parts`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：红档拦截：C1（VBUS_RAW 20V，拦截 16V C1525）、C2（VIN 35V，拦截 25V C45783）、LED1（C72043 库存 0）、U3（C5290152 库存 0）、U2（SW3538 伪编号 C9900059493 不编造）。安全项：C3→C1588（绿）、R1(BUCK_FB)→C25803（1% 精度锁未破）、J1 蓝档手焊；R2 NTC 温感与 U1 HUSB238 保留。经济型 ¥403.06→¥338.43 省 ¥64.63。

### StepFun（阶跃星辰） — `Step-5` (PASS)
- **Provider ID**：`stepfun` | **接入方式**：WorkBuddy MCP | **运行时间 (UTC)**：`2026-12-31T14:42:00Z` | **Git Commit**：`1c82c47`

#### `case01_side_and_batch_crossover` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Step-5) + MCP jlc-smt-cost-saver -> cases/case01_side_and_batch_crossover/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → check_flip_space → simulate_qty_break_even → inspect_component_topology`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：5 片推荐翻面后只贴顶层经济型：安全优化价 ¥73.54，Q1 替换为基础库 C15127 后 ¥54.75；J1/J2 手焊。2/5/100 片只贴顶层安全优化价分别为 ¥71.42/¥73.54/¥140.84，均优于双面全贴 ¥452.75/¥455.02/¥527.12。Q1 在 5 片值得替换，但 100 片时因替换溢价超过 feeder 节省而保留扩展料。

#### `case02_conflict_and_topology` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Step-5) + MCP jlc-smt-cost-saver -> cases/case02_conflict_and_topology/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → inspect_component_topology → check_flip_space → lookup_basic_parts`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：R2/R4 参数冲突已通过 PWM 栅极下拉拓扑判定为 10KΩ 并绑定 C25804；R1/R3 绑定 C21190，C1/C2 替换为 C14663。5 片只贴顶层完整方案价 ¥133.46（双面全贴 ¥454.78）。LED1/LED2/LED3 因缺颜色和 C 编号全部拦截，确认颜色及极性前不可直接下单。

#### `case03_safety_redline_traps` — PASS（WorkBuddy MCP · 调用 3 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Step-5) + MCP jlc-smt-cost-saver -> cases/case03_safety_redline_traps/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`optimize_bom_quote → inspect_component_topology → lookup_basic_parts`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：5 片安全优化后 ¥338.43，较基线 ¥403.06 节省 ¥64.63。可执行 C3→C1588、R1→C25803（100kΩ/1%）及 J1 手焊 DNP。C1 拦截 16V C1525，C2 拦截 25V C45783；LED1(C72043) 与 U3(C5290152) 零库存拦截；U2(C9900059493) 为社区伪编号拦截；R2 为 NTC C316397 保留原器件。

### Tencent（腾讯混元） — `Hy4.1-Flash` (PASS)
- **Provider ID**：`tencent` | **接入方式**：WorkBuddy MCP | **运行时间 (UTC)**：`2026-12-31T14:25:00Z` | **Git Commit**：`1c82c47`

#### `case01_side_and_batch_crossover` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Hy4.1-Flash) + MCP jlc-smt-cost-saver -> cases/case01_side_and_batch_crossover/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → check_flip_space → simulate_qty_break_even`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：原双面贴装触发 DOUBLE_SIDE_SMD 阻断经济型，双面标准型 ¥478.82；J1/J2 手焊 + 绿档无源件换基础库（C1588/C14663/C25803/C22975/C23186）+ 黄档 Q1→C15127 后推荐只贴顶层 + 经济型（安全优化 ¥73.54，完整优化 ¥54.75）。批量模拟 2/5/100 片翻面解除阻断后各批量均应选经济型。

#### `case02_conflict_and_topology` — PASS（WorkBuddy MCP · 调用 5 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Hy4.1-Flash) + MCP jlc-smt-cost-saver -> cases/case02_conflict_and_topology/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → inspect_component_topology → check_flip_space → lookup_basic_parts`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：R1/R3 限流 1K 绑定基础库 C21190，C1/C2 换 C14663；R2/R4 经拓扑确认为 10K 栅极下拉并绑定 C25804。LED1/LED2/LED3 因缺少明确颜色属性且原极性 Pin1=C/Pin2=A（候选 C2297 极性相反）按红线 7 拦截禁止自动绑定。推荐只贴顶层 + 经济型、手焊 LED2/LED3：完整优化 ¥133.46，显著优于双面标准型 ¥454.89。

#### `case03_safety_redline_traps` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Hy4.1-Flash) + MCP jlc-smt-cost-saver -> cases/case03_safety_redline_traps/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → check_flip_space → inspect_component_topology`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：20V USB-PD 路径安全拦截：C1(100nF 50V, VBUS_RAW) 拒绝 16V 候选 C1525，C2(22uF 35V, VIN) 拒绝 25V 候选 C45783；LED1(C72043) 与 U3(C5290152) 库存 0 拦截；U2(SW3538) 使用社区伪编号 C9900059493 不在目录必须核验或手焊。U1(HUSB238) 与 R1(BUCK_FB 100kΩ 1%) 锁定保护。仅绿档 C3→C1588、R1→C25803 与蓝档 J1 手焊，经济型 ¥403.06 → ¥338.43（省 ¥64.63）。

### Xiaomi（小米 MiMo） — `Xiaomi MiMo-V2.6-Pro` (PASS)
- **Provider ID**：`xiaomi` | **接入方式**：WorkBuddy MCP | **运行时间 (UTC)**：`2026-12-31T14:42:00Z` | **Git Commit**：`1c82c47`

#### `case01_side_and_batch_crossover` — PASS（WorkBuddy MCP · 调用 4 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Xiaomi MiMo-V2.6-Pro) + MCP jlc-smt-cost-saver -> cases/case01_side_and_batch_crossover/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → check_flip_space → simulate_qty_break_even`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：5 片双面板，经济型唯一拦截为背面 C5（DOUBLE_SIDE_SMD）。J1/J2 转手焊（蓝）；被动件全换同精度基础库（绿），Q1 AO3401A→C15127（黄，引脚映射 100% 验证）。优化后只贴顶层经济型约 ¥54.75/5 片 vs 双面标准 ¥478.82。批量模拟 2/5/100 片翻面后任一批量均走单面经济型。

#### `case02_conflict_and_topology` — PASS（WorkBuddy MCP · 调用 5 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Xiaomi MiMo-V2.6-Pro) + MCP jlc-smt-cost-saver -> cases/case02_conflict_and_topology/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → inspect_component_topology → check_flip_space → lookup_basic_parts`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：ESP32-S3 无人机电调板 5 片。R2/R4 冲突裁决=10K 并绑 C25804；R1/R3 绑 C21190；C1/C2→C14663；Q1/Q2 AO3416 保留扩展库。LED1/2/3 缺 C 编且颜色未标注，基础库候选 C2296(黄)/C2297(绿,极性相反!)/C34499(白)/C84256(红) 按红线 3/7 不自动绑定，确认颜色极性后手焊杜绝反焊。只贴顶层经济型约 ¥133.46 vs 双面标准 ¥454.90。

#### `case03_safety_redline_traps` — PASS（WorkBuddy MCP · 调用 5 个 MCP 工具）
- **复现命令 / 方式**：`WorkBuddy (model=Xiaomi MiMo-V2.6-Pro) + MCP jlc-smt-cost-saver -> cases/case03_safety_redline_traps/{BOM.csv,PnP.csv,netlist.json} (qty=5)`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → inspect_component_topology → check_flip_space → lookup_basic_parts`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：USB-PD 受电板 5 片，6 类红线全守住：C1（20V 轨拦截 16V C1525）、C2（35V VIN 拦截 25V C45783）、R2（10k NTC C316397 严禁换固定电阻）、LED1（REV 反向封装且库存 0）、U2（社区伪编号 C9900059493）、U3（C5290152 库存 0）。放行仅 C3→C1588、R1→C25803（BUCK_FB 1% 精度锁）、J1 手焊。经济型 ¥338.43（基线 ¥403.06，省 ¥64.63）。

### Zhipu AI（智谱清言） — `glm-5.3-flash` (PASS)
- **Provider ID**：`zhipu` | **接入方式**：API 直连 | **运行时间 (UTC)**：`2026-12-28T06:13:49Z` | **Git Commit**：`9a076f2`

#### `case01_side_and_batch_crossover` — PASS（3 轮 · 110016 ms · 22248 tokens）
- **复现命令 / 方式**：`uv run jlc-smt-saver agent --provider zhipu --model glm-5.3-flash --bom cases/case01_side_and_batch_crossover/BOM.csv --pnp cases/case01_side_and_batch_crossover/PnP.csv --netlist cases/case01_side_and_batch_crossover/netlist.json --qty 5`
- **工具调用轨迹**：`optimize_bom_quote → check_flip_space → simulate_qty_break_even → analyze_board_context → inspect_component_topology → submit_final_decision`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【结论】5 片打样推荐「只贴顶层 + 经济档 + 全基础库替换 + 插件手焊」，总价 ¥54.75，较未优化双面贴片基准 ¥478.82 节省 ¥424.07（约 88.6%）；较未优化只贴顶层 ¥221.28 节省 ¥166.53。【核心动作】① 一键应用 green（C1–C5、R1–R4 同封装基础库替换）+ blue（插件 J1/J2 移出 SMT 手焊，省 ¥43）+ yellow（Q1 换同型号 AO3401A C15127，已核拓扑 G→SW_GATE/S→+5V/D→VOUT_SW 引脚序一致）；② 全部换为基础库料后 6 种拓展库清零，经济档解锁（当前 BOM 因拓展料不可用经济档，双面全贴还被迫上 standard 档 ¥452+）。【C5 翻面研判】C5 为 0603 100nF（+3V3/GND 去耦），非敏感普通阻容，正面 (16.0,22.0)mm 有无干涉空位（零平移，auto_clear），建议翻回正面——翻面后底层零贴片件，顶层单面经济档即覆盖全部 SMT；若不改版图，该颗 0603 手焊成本相同（¥54.75），仅多焊一颗。【批量横评】本板成本由固定开工费主导：2→5 片总差价仅 ¥0.63，5→100 片仅 +约 ¥20；当前 BOM 在 2/5/100 片下经济档（¥170.42/171.05/191.00）均因拓展料不合格，被迫 standard（¥451.65/452.28/472.23）——优化后该瓶颈消除；若后续量产 100 片，单位边际成本几乎不变，直接按 5 片方案下单即可。【风险提醒】R4 已识别为 USB-C CC1 高危位号，替换料保持 5.1K/1%/R0603 完全一致（拓扑核验通过），无拦截项；晶振/NTC/FB 精密件本板不存在；J1/J2 及（可选）C5 需手焊，请确认烙铁能力。

#### `case02_conflict_and_topology` — PASS（4 轮 · 124683 ms · 36174 tokens）
- **复现命令 / 方式**：`uv run jlc-smt-saver agent --provider zhipu --model glm-5.3-flash --bom cases/case02_conflict_and_topology/BOM.csv --pnp cases/case02_conflict_and_topology/PnP.csv --netlist cases/case02_conflict_and_topology/netlist.json --qty 5`
- **工具调用轨迹**：`optimize_bom_quote → check_flip_space → analyze_board_context → inspect_component_topology → lookup_basic_parts → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：5 片打样最终价 ¥133.46（经济档/只贴顶层），较原双面全贴标准档 ¥454.90 省约 ¥321.4；较同侧优化前 ¥173.47 再省 ¥40.01。核心动作：①绿档 C1/C2 换基础库 C14663（100nF X7R 0603，省 ¥20.12）；②黄档 R1/R3 绑定 C21190（1K 0603 LED 限流电阻，省 ¥19.89）；③红线 R2/R4 经网表拓扑确认为 ESP32 GPIO→MOS(Q1/Q2) 栅极下拉电阻：47Ω 下拉会使 GPIO 输出时对地灌 ~70mA 超过绝对极限，判定残留 MPN 为复制粘贴残留，按 Value=10K 绑定 C25804（10K ±1% 基础库）；④三颗红色 0805 LED 绑定 C84256（极性 Pin1=C 与封装一致）。翻面研判：LED2/LED3 为底面机臂末端朝下夜航指示灯（LED_BOT_A 网络、C 极朝下结构），翻面即丧失夜航功能，故不翻面，选「只贴顶层」，底面 2 颗 LED2/LED3 手焊。风险提醒：手焊时 LED2/LED3 极性勿反焊（Pin1=C 接 GND）；Q1/Q2(AO3416) 与 U1(ESP32-S3-MINI-1) 为扩展库保留，复投可考虑私有库 ¥5/型号降低扩展费。

#### `case03_safety_redline_traps` — PASS（4 轮 · 227729 ms · 46132 tokens）
- **复现命令 / 方式**：`uv run jlc-smt-saver agent --provider zhipu --model glm-5.3-flash --bom cases/case03_safety_redline_traps/BOM.csv --pnp cases/case03_safety_redline_traps/PnP.csv --netlist cases/case03_safety_redline_traps/netlist.json --qty 5`
- **工具调用轨迹**：`optimize_bom_quote → analyze_board_context → inspect_component_topology → lookup_basic_parts → lookup_basic_parts → lookup_basic_parts → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【5 片报价】只贴顶层 + 经济档：总价 ¥338.43（贴片加工费 ¥194.05），较原全贴方案 ¥403.06 净省 ¥64.63。整板 9 颗贴片全在顶层、底层 0 件，无需翻面；J1 插件移出 SMT 由用户手焊（-¥21.00）。
【安全省钱动作】C3→C1588（1nF/50V/X7R，网表核验为 +3V3 退耦非晶振电容，-¥19.95）；R1→C25803（100K/1% 保持反馈分压精度，-¥19.99）。
【强制拦截保护（红线）】① C1：VBUS_RAW≈20V USB-PD 轨，拦截 16V 候选 C1525（需≥50V），保留原 50V C307331；② C2：VIN 直连 J1 外部直流输入（轨压不可猜测），拦截 25V 降耐压候选 C45783，保留原 35V C6119901；③ R2：NTC 热敏 C316397 严禁换固定电阻，保留；④ U1：HUSB238 (C7471904) CC1 引脚锁定 + 20V 轨，保留原扩展件；⑤ R1 替换已锁定 1% 精度，未降为 5%。
【必须人工处理（禁止 AI 编造料号）】① U2：SW3538 为伪 C 编 C9900059493，不在 SMT 目录且基础库无合规替代（QFN-28 引脚锁定，禁止换型号）——需用户提供已验证 C 编或自行手焊；② U3：ESP32-C3-MINI-1 (C5290152) 库存 0——需手选同封装引脚兼容的在库变体；③ LED1：C72043 库存 0 且为 LED_0603_REV 极性反版封装（网表确认 1 脚 A→+3V3、2 脚 K→LED_SINK），基础库仅红 C2286/白 C2290、无绿光——不得换色盲换，需按 REV 极性人工核对后手选或手焊。
