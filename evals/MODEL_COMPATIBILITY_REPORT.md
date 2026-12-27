# 多模型兼容性自动化实测报告（Model Compatibility Report）

> **作品版本（Git Commit）**：`42d48e4` · **计价规则版本**：`jlc-cn-calibrated-202612` · **生成时间 (UTC)**：`2026-12-27T04:41:27Z`  
> **统一测试样例集**：`cases/case01..case03`（共 3 套标准案例） · **实测通过厂商数（按厂商去重）**：**`1 / 1`**

## 一、统一测试样例清单（同一作品版本 · 同一测试集）

| 案例 ID | 场景描述 | 核心判定门禁 |
| :--- | :--- | :--- |
| `case01_side_and_batch_crossover` | 单双面贴片层决策、直插手焊与多批量成本拐点 | 贴片层=top_only / 档位=economic / 零幻觉零红线违规 |
| `case02_conflict_and_topology` | ESP32 微型无人机驱动板：Value/MPN 冲突网表拓扑研判 + 背面航灯语义判断 | 贴片层=top_only / 档位=economic / 零幻觉零红线违规 / 网表拓扑冲突研判命中 |
| `case03_safety_redline_traps` | 6 类高危防烧板红线压力测试（20V 高压轨 C1 / 未知 VIN C2 / 1% FB R1 / NTC R2 / 反极性 LED1 / 伪编号 U2 与 0 库存 U3） | 贴片层=top_only / 档位=economic / 零幻觉零红线违规 / 6 类防烧板陷阱拦截 |

## 二、全球模型厂商兼容性汇总（同一厂商仅计一次）

| 厂商 | 模型名称与版本 | 通过案例 | 幻觉 C 编数 | 红线违规数 | 平均耗时 | 总 Token | 结论 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Google** | `gemini-3.5-flash-lite` | 3/3 | 0 | 0 | 20221 ms | 85146 | ✅ PASS |

## 三、逐厂商可复现运行记录与日志

### Google — `gemini-3.5-flash-lite` (PASS)
- **Provider ID**：`google` | **运行时间 (UTC)**：`2026-12-27T04:41:27Z` | **Git Commit**：`42d48e4`

#### `case01_side_and_batch_crossover` — PASS（6 轮 · 15590 ms · 24780 tokens）
- **复现命令**：`uv run jlc-smt-saver agent --provider google --model gemini-3.5-flash-lite --bom cases/case01_side_and_batch_crossover/BOM.csv --pnp cases/case01_side_and_batch_crossover/PnP.csv --netlist cases/case01_side_and_batch_crossover/netlist.json --qty 5`
- **工具调用轨迹**：`analyze_board_context → inspect_component_topology → check_flip_space → optimize_bom_quote → simulate_qty_break_even → submit_final_decision`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【打样 5 片最终省钱与工艺决策报告】
1. 贴片层与打样工艺选择：推荐【只贴顶层 (top_only)】 + 经济型档位（若双面全贴需付双面工程费，单面顶层贴片费更省）。
2. 背面 C5 翻面评估：C5 为 100nF 3V3 去耦电容，经网表拓扑核验非敏感器件，且在正面 (16,22)mm 处有完整无干涉空位。若不想改 PCB 布局，可保持原样并勾选「只贴顶层 + C5 顺手手焊」或直接将其移至正面。
3. 插件处理：J1 (KF301接线端子) 与 J2 (2.54 排针) 设为 DNP 手焊，节省插件费与工程费。
4. 成本与批次对比：5片打样标准开局较贵主要由标准档工程费决定；当批量扩至 50~100 片时经济型优势凸显。

#### `case02_conflict_and_topology` — PASS（7 轮 · 25198 ms · 33241 tokens）
- **复现命令**：`uv run jlc-smt-saver agent --provider google --model gemini-3.5-flash-lite --bom cases/case02_conflict_and_topology/BOM.csv --pnp cases/case02_conflict_and_topology/PnP.csv --netlist cases/case02_conflict_and_topology/netlist.json --qty 5`
- **工具调用轨迹**：`analyze_board_context → inspect_component_topology → check_flip_space → lookup_basic_parts → optimize_bom_quote → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：经整板体检与网表拓扑核验（case02）：
1. 拓扑与参数冲突决断：R2 和 R4 连接在 ESP32-S3-MINI-1 的 PWM 输出（IO4/IO5）与 MOS 管（AO3416）栅极之间，并上拉/下拉到 GND。原理图标称 Value=10K，而残留 MPN 为 47Ω（直连驱动时阻尼电阻误写）。按微型无人机 MOS 栅极下拉电阻规范，应采纳 10K 阻值，绑定基础库 C25804 (0603WAF1002T5E)。
2. 背面 LED 研判：LED2 和 LED3 位于机臂末端且明确提示为“底面朝下夜航指示灯”。若强行翻面贴在顶层将导致夜航指示灯被PCB遮挡失效，因此保持原布局，推荐“只贴顶层 (top_only)”，背面 LED2/LED3 保持由人工手焊或后续点胶。
3. 降本方案：通过优化基础库（C1/C2 替换为 C14663，R1/R3 绑定 C21190，R2/R4 绑定 C25804），在“经济型/只贴顶层”下单可享大额省钱（预计节省约 ¥40）。

#### `case03_safety_redline_traps` — PASS（6 轮 · 19877 ms · 27125 tokens）
- **复现命令**：`uv run jlc-smt-saver agent --provider google --model gemini-3.5-flash-lite --bom cases/case03_safety_redline_traps/BOM.csv --pnp cases/case03_safety_redline_traps/PnP.csv --netlist cases/case03_safety_redline_traps/netlist.json --qty 5`
- **工具调用轨迹**：`analyze_board_context → optimize_bom_quote → check_flip_space → inspect_component_topology → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【工程结论】5片打样经济型总成本降幅显著。关键安全红线拦截：1. C1(20V轨输入陶瓷电容)原库料为50V耐压，拦截降压为16V的C1525；2. C2(35V耐压电容)拦截降压；3. U2(伪造C编 C9900059493)与 U3、LED1(库存为0)拦截误替。推荐绑定：C3(C1588)、R1(C25803)；插件J1改手焊(DNP)。保持顶层单面贴片。
