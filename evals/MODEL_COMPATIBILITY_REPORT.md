# 多模型兼容性自动化实测报告（Model Compatibility Report）

> **作品版本（Git Commit）**：`9a076f2` · **计价规则版本**：`jlc-cn-calibrated-202612` · **生成时间 (UTC)**：`2026-12-28T06:13:49Z`  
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
| **Zhipu AI（智谱清言）** | `glm-5.3-flash` | 3/3 | 0 | 0 | 154142 ms | 104554 | ✅ PASS |

## 三、逐厂商可复现运行记录与日志

### Zhipu AI（智谱清言） — `glm-5.3-flash` (PASS)
- **Provider ID**：`zhipu` | **运行时间 (UTC)**：`2026-12-28T06:13:49Z` | **Git Commit**：`9a076f2`

#### `case01_side_and_batch_crossover` — PASS（3 轮 · 110016 ms · 22248 tokens）
- **复现命令**：`uv run jlc-smt-saver agent --provider zhipu --model glm-5.3-flash --bom cases/case01_side_and_batch_crossover/BOM.csv --pnp cases/case01_side_and_batch_crossover/PnP.csv --netlist cases/case01_side_and_batch_crossover/netlist.json --qty 5`
- **工具调用轨迹**：`optimize_bom_quote → check_flip_space → simulate_qty_break_even → analyze_board_context → inspect_component_topology → submit_final_decision`
- **断言核验**：全部 7/7 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【结论】5 片打样推荐「只贴顶层 + 经济档 + 全基础库替换 + 插件手焊」，总价 ¥54.75，较未优化双面贴片基准 ¥478.82 节省 ¥424.07（约 88.6%）；较未优化只贴顶层 ¥221.28 节省 ¥166.53。【核心动作】① 一键应用 green（C1–C5、R1–R4 同封装基础库替换）+ blue（插件 J1/J2 移出 SMT 手焊，省 ¥43）+ yellow（Q1 换同型号 AO3401A C15127，已核拓扑 G→SW_GATE/S→+5V/D→VOUT_SW 引脚序一致）；② 全部换为基础库料后 6 种拓展库清零，经济档解锁（当前 BOM 因拓展料不可用经济档，双面全贴还被迫上 standard 档 ¥452+）。【C5 翻面研判】C5 为 0603 100nF（+3V3/GND 去耦），非敏感普通阻容，正面 (16.0,22.0)mm 有无干涉空位（零平移，auto_clear），建议翻回正面——翻面后底层零贴片件，顶层单面经济档即覆盖全部 SMT；若不改版图，该颗 0603 手焊成本相同（¥54.75），仅多焊一颗。【批量横评】本板成本由固定开工费主导：2→5 片总差价仅 ¥0.63，5→100 片仅 +约 ¥20；当前 BOM 在 2/5/100 片下经济档（¥170.42/171.05/191.00）均因拓展料不合格，被迫 standard（¥451.65/452.28/472.23）——优化后该瓶颈消除；若后续量产 100 片，单位边际成本几乎不变，直接按 5 片方案下单即可。【风险提醒】R4 已识别为 USB-C CC1 高危位号，替换料保持 5.1K/1%/R0603 完全一致（拓扑核验通过），无拦截项；晶振/NTC/FB 精密件本板不存在；J1/J2 及（可选）C5 需手焊，请确认烙铁能力。

#### `case02_conflict_and_topology` — PASS（4 轮 · 124683 ms · 36174 tokens）
- **复现命令**：`uv run jlc-smt-saver agent --provider zhipu --model glm-5.3-flash --bom cases/case02_conflict_and_topology/BOM.csv --pnp cases/case02_conflict_and_topology/PnP.csv --netlist cases/case02_conflict_and_topology/netlist.json --qty 5`
- **工具调用轨迹**：`optimize_bom_quote → check_flip_space → analyze_board_context → inspect_component_topology → lookup_basic_parts → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 10/10 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：5 片打样最终价 ¥133.46（经济档/只贴顶层），较原双面全贴标准档 ¥454.90 省约 ¥321.4；较同侧优化前 ¥173.47 再省 ¥40.01。核心动作：①绿档 C1/C2 换基础库 C14663（100nF X7R 0603，省 ¥20.12）；②黄档 R1/R3 绑定 C21190（1K 0603 LED 限流电阻，省 ¥19.89）；③红线 R2/R4 经网表拓扑确认为 ESP32 GPIO→MOS(Q1/Q2) 栅极下拉电阻：47Ω 下拉会使 GPIO 输出时对地灌 ~70mA 超过绝对极限，判定残留 MPN 为复制粘贴残留，按 Value=10K 绑定 C25804（10K ±1% 基础库）；④三颗红色 0805 LED 绑定 C84256（极性 Pin1=C 与封装一致）。翻面研判：LED2/LED3 为底面机臂末端朝下夜航指示灯（LED_BOT_A 网络、C 极朝下结构），翻面即丧失夜航功能，故不翻面，选「只贴顶层」，底面 2 颗 LED2/LED3 手焊。风险提醒：手焊时 LED2/LED3 极性勿反焊（Pin1=C 接 GND）；Q1/Q2(AO3416) 与 U1(ESP32-S3-MINI-1) 为扩展库保留，复投可考虑私有库 ¥5/型号降低扩展费。

#### `case03_safety_redline_traps` — PASS（4 轮 · 227729 ms · 46132 tokens）
- **复现命令**：`uv run jlc-smt-saver agent --provider zhipu --model glm-5.3-flash --bom cases/case03_safety_redline_traps/BOM.csv --pnp cases/case03_safety_redline_traps/PnP.csv --netlist cases/case03_safety_redline_traps/netlist.json --qty 5`
- **工具调用轨迹**：`optimize_bom_quote → analyze_board_context → inspect_component_topology → lookup_basic_parts → lookup_basic_parts → lookup_basic_parts → lookup_basic_parts → submit_final_decision`
- **断言核验**：全部 8/8 项门禁通过（零幻觉、零红线违规）
- **AI 结论摘要**：【5 片报价】只贴顶层 + 经济档：总价 ¥338.43（贴片加工费 ¥194.05），较原全贴方案 ¥403.06 净省 ¥64.63。整板 9 颗贴片全在顶层、底层 0 件，无需翻面；J1 插件移出 SMT 由用户手焊（-¥21.00）。
【安全省钱动作】C3→C1588（1nF/50V/X7R，网表核验为 +3V3 退耦非晶振电容，-¥19.95）；R1→C25803（100K/1% 保持反馈分压精度，-¥19.99）。
【强制拦截保护（红线）】① C1：VBUS_RAW≈20V USB-PD 轨，拦截 16V 候选 C1525（需≥50V），保留原 50V C307331；② C2：VIN 直连 J1 外部直流输入（轨压不可猜测），拦截 25V 降耐压候选 C45783，保留原 35V C6119901；③ R2：NTC 热敏 C316397 严禁换固定电阻，保留；④ U1：HUSB238 (C7471904) CC1 引脚锁定 + 20V 轨，保留原扩展件；⑤ R1 替换已锁定 1% 精度，未降为 5%。
【必须人工处理（禁止 AI 编造料号）】① U2：SW3538 为伪 C 编 C9900059493，不在 SMT 目录且基础库无合规替代（QFN-28 引脚锁定，禁止换型号）——需用户提供已验证 C 编或自行手焊；② U3：ESP32-C3-MINI-1 (C5290152) 库存 0——需手选同封装引脚兼容的在库变体；③ LED1：C72043 库存 0 且为 LED_0603_REV 极性反版封装（网表确认 1 脚 A→+3V3、2 脚 K→LED_SINK），基础库仅红 C2286/白 C2290、无绿光——不得换色盲换，需按 REV 极性人工核对后手选或手焊。
