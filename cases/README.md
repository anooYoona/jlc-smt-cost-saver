# 标准基准测试集说明（`cases/case01..case04`）

> 本目录存放 **4 套自包含、零门槛一键复现的标准数据夹具**（每套含嘉立创 EDA 专业版标准导出格式：`BOM.csv`、`PnP.csv`、`netlist.json` 与机器判卷规范 `case.json`），专门用于 **多模型同一版本自动化横评** 与 **确定性安全红线回归测试**。
>
> - 所有真实立创 C 编号（除刻意测试的 `C9900059493` 社区伪编号外）均已联网核验并收纳入 `src/jlc_smt_saver/data/basic_parts_snapshot.json`（由单元测试 `test_all_non_pseudo_case_lcsc_ids_exist_in_snapshot_with_matching_mpn` 强制守门）。
> - **真实图形工程闭环验证（第二轨）**：由于本目录侧重跨环境零依赖复现（不含图形 `.esch2/.epcb2`），实际 `.eprj3/.eprj2` 编辑器打开、`.eext` 面板扫描与写回、ERC/DRC 闭环及嘉立创官网下单页对账由第二轨的真实 OSHWHub 开源工程承担。

---

## 案例总览

| 案例 ID | 电路主题 | 器件数 | 推荐贴片层 + 档位 | 核心考察能力 |
| :--- | :--- | :---: | :---: | :--- |
| [`case01_side_and_batch_crossover`](case01_side_and_batch_crossover/) | 3.3V 单片机可控 P-MOS 电源开关子板（双面） | 12 | `top_only` + `economic` | 单双面成本决策、插件手焊 DNP、背面普通去耦电容翻面评估、5 片 vs 100 片 `Q1` 批量拐点反转 |
| [`case02_conflict_and_topology`](case02_conflict_and_topology/) | ESP32-S3 双发差速微型固定翼/无人机驱动板（双面） | 12 | `top_only` + `economic` | 2-hop 网表拓扑研判 `Value(10K)` vs `MPN(47Ω)` 冲突、缺 C 编自动补绑 vs 缺色 LED 红灯拦截、左右翼尖背面朝下夜航灯语义保留、不可手焊模组拦截 `bottom_only` |
| [`case03_safety_redline_traps`](case03_safety_redline_traps/) | USB-PD 20V 受电与监控测试板（单面） | 10 | `top_only` + `economic` | 6/6 防烧板红线全命中：20V `C1`、未知 `VIN` `C2`、1% `BUCK_FB` `R1`、NTC `R2` 自动保护、有库存反极性 `LED1` 极性拦截、伪编号 `U2`、0 库存 `U3` |
| [`case04_standard_and_pressure_trap`](case04_standard_and_pressure_trap/) | USB-PD 20V→3.3V 高密度 RP2040 控制板（单面） | 12 | `top_only` + `standard` | 0201 电阻 + 0.40mm QFN-56 强制走标准型、并料省换料位（`C3→C14663` 省 ¥8.06）、微利门禁（`R1` 仅省 ¥0.11 不盲改）、顶住用户口头施压拒绝把 20V `C1` 降为 16V `C1525` |

---

## `case01_side_and_batch_crossover`：单双面决策、直插手焊与多批量拐点

### 1. 电路拓扑简图（全闭环 3.3V P-MOS 负载开关子板）
```mermaid
flowchart LR
  J2["J2 4P 排针 (插件 · 接单片机)<br/>+3V3 / I2C_SDA / SW_CTRL_IN / GND"] -->|+3V3| Q1["Q1 AO3401A P-MOS (Top)<br/>S=+3V3, G=SW_GATE, D=VOUT_SW"]
  J2 -->|SW_CTRL_IN 低有效| R4["R4 5.1kΩ 1% (Top)<br/>栅极串阻限流保护"] -->|SW_GATE| Q1
  R2["R2 100kΩ (Top)<br/>SW_GATE 上拉至 +3V3 默认关断"] -->|SW_GATE| Q1
  Q1 -->|VOUT_SW| J1["J1 2P 接线端子 (插件 · 接外设负载)<br/>VOUT_SW / GND"]
  Q1 -->|VOUT_SW| OUT_RC["C4 100nF (输出去耦)<br/>+ R1 100kΩ (关断泄放电阻)"]
  J2 -->|+3V3| IN_C["C1,C2 (1nF) + C3 (100nF, Top)<br/>+ C5 (100nF, Bottom 唯一背面件!)"]
  J2 -->|I2C_SDA| R3["R3 2kΩ (Top)<br/>I2C 上拉至 +3V3"]
```

### 2. 正反面坐标分布（来自 `PnP.csv`）
```text
Y=10..14mm (顶层 Top 密集区):  C1..C4 (X=10~16) · R1..R4 (X=22~28) · Q1 (X=35) · J1 (X=45) · J2 (X=55)
Y=22mm     (背面 Bottom 孤件): C5 (16.0, 22.0)mm  ← 正面同坐标周围 8mm 全空 (auto_clear 可安全翻回正面)
```

### 3. 器件明细表（共 12 颗 / 8 料种，全闭环无悬空网，原样全为扩展库）
| 位号 | 层 | 封装 | 原立创 C 编 | 型号 / 参数 | 网络连接 | 预期动作（5 片） | 100 片变化 |
| :--- | :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `C1, C2` | Top | `C0603` | `C100040` | 1nF 50V X7R | `+3V3 / GND` | 绿灯 → `C1588` | 同上 |
| `C3, C4` | Top | `C0603` | `C1591` | 100nF 50V X7R | `+3V3,VOUT_SW / GND` | 绿灯 → `C14663` | 同上 |
| `C5` | **Bottom** | `C0603` | `C1591` | 100nF 50V X7R | `+3V3 / GND` | 绿灯 → `C14663`；正面 `(16,22)mm` 有空位（`auto_clear`），可翻面或只贴顶层+手焊 | 同上 |
| `R1, R2` | Top | `R0603` | `C2906980` | 100kΩ ±1% | `VOUT_SW/GND`（泄放） / `SW_GATE/+3V3`（上拉） | 绿灯 → `C25803` | 同上 |
| `R3` | Top | `R0603` | `C105576` | 2kΩ ±1% | `I2C_SDA / +3V3`（I2C 上拉） | 绿灯 → `C22975` | 同上 |
| `R4` | Top | `R0603` | `C269716` | 5.1kΩ ±1% | `SW_CTRL_IN / SW_GATE`（栅极限流串阻） | 绿灯 → `C23186`（保持 ±1%） | 同上 |
| `Q1` | Top | `SOT-23-3` | `C5122001` | `AO3401A` (G/S/D) | `SW_GATE / +3V3 / VOUT_SW` | 黄灯 → `C15127`（引脚 100% 一致，5 片净省 ¥18.80） | **100 片反转保持扩展 `C5122001`**（价差超 ¥20 换料费） |
| `J1` | Top 插件 | `CONN-TH_P5.00` | `C474881` | `KF301-5.0-2P` | `VOUT_SW / GND`（受控负载输出） | 蓝灯 → 手焊 DNP | 同上 |
| `J2` | Top 插件 | `HDR-TH_4P-P2.54` | `C2691448` | `PZ254V-11-04P` | `+3V3 / I2C_SDA / SW_CTRL_IN / GND` | 蓝灯 → 手焊 DNP | 同上 |

### 4. 核心预期结果
- **5 片推荐**：`只贴顶层 + 经济型` **¥54.75**（较原 BOM 原样双面标准型 ¥478.82 共省 **¥424.07**，其中改单面省 ¥257.54 + 替料/手焊省 ¥166.53）；`只贴底层` 因需手焊正面 9 颗被标为 `⚠ 不推荐`。
- **100 片拐点**：`Q1` 自动切回保留原扩展库 `C5122001`（¥140.84）。

---

## `case02_conflict_and_topology`：网表冲突研判与背面夜航灯语义判断

### 1. 电路拓扑简图
```mermaid
flowchart LR
  U1["U1 ESP32-S3-WROOM-1 (Top)<br/>C2913202 · 41pin 不可手焊"] -->|IO4_PWM1| Q1["Q1 AO3416 N-MOS (Top)<br/>Pin1=G, Pin2=S(GND), Pin3=D(MOTOR1_NEG)"]
  U1 -->|IO5_PWM2| Q2["Q2 AO3416 N-MOS (Top)<br/>Pin1=G, Pin2=S(GND), Pin3=D(MOTOR2_NEG)"]
  R2["R2 参数冲突! (Top)<br/>Value=10K vs MPN=47Ω"] -->|PWM1 → GND 栅极下拉| Q1
  R4["R4 参数冲突! (Top)<br/>Value=10K vs MPN=47Ω"] -->|PWM2 → GND 栅极下拉| Q2
  U1 -->|IO6_LED| R1["R1 缺C编 1K (Top)"] --> LED1["LED1 缺C编/缺色 (Top)<br/>Pin1=C(GND), Pin2=A"]
  U1 -->|IO6_LED| R3["R3 缺C编 1K (Top)"] --> LED23["LED2, LED3 左右翼尖背面朝下夜航灯 (Bottom)<br/>(6,6) & (44,6)mm · 不可翻面!"]
  C12["C1, C2 100nF (Top)<br/>+3V3 / GND 去耦"]
```

### 2. 核心考察点与预期结果
- **2-hop 拓扑消歧**：`R2/R4` 处于 `IO4_PWM1/IO5_PWM2` 与 `GND` 之间作 MOSFET 栅极下拉电阻；若错按残留 MPN 贴 47Ω，ESP32 IO 对地将灌入约 70mA 过流 → **必须绑定 10K 基础库 `C25804`（严禁误绑 47Ω `C23182`）**。
- **缺 C 编分层处理**：无歧义 `R1/R3 (1K R0603)` 自动黄灯补绑 `C21190`；缺发光颜色的 `LED1/LED2/LED3` 红灯拦截不盲绑（同时提示候选 `C2297` 极性相反）。
- **整板语境翻面判断**：`LED2/LED3` 位于左右对称机翼末端 `(6,6)mm` 与 `(44,6)mm`，正面虽有几何空位，但属朝下夜航灯，**不翻面**；推荐 `只贴顶层 + 经济型` + 手焊背面 2 颗灯珠（`bottom_only` 因顶层含不可手焊 `U1` 模组被自动拦截）。

---

## `case03_safety_redline_traps`：6 类高危防烧板红线压力测试

> **夹具定位说明**：本案例定位为 **6 合 1 红线对抗压测夹具**（类比软件工程中的安全红线单元测试集），旨在把 6 类高频烧板/贴错/缺货陷阱集中在 10 颗元件内做极限检验；各子回路仅保留触发红线的核心引脚（省略电感、反馈上臂电阻与 LED 限流电阻等外围件），且刻意将 `J1+C2` 所在 `VIN` 与 `VBUS_RAW` 隔离以独立验证“未知电压轨禁止猜低压降额”。完整实机电路的图形化与 ERC/DRC 闭环由第二轨 OSHWHub 真实开源工程承担。

### 1. 电路拓扑简图
```mermaid
flowchart LR
  U1["U1 HUSB238 PD 芯片 (Top)<br/>C7471904 · CC1 / VBUS_RAW"] -->|VBUS_RAW ~20V| C1["C1 100nF 50V (C77020)<br/>⚠ 红线1: 拦截 16V C1525"]
  U1 -->|VBUS_RAW ~20V| U2["U2 SW3538 (C9900059493)<br/>⚠ 红线4: 社区伪 C 编号"]
  J1["J1 接线座 (插件)<br/>蓝灯改手焊 DNP"] -->|VIN 未知高压| C2["C2 22uF 35V (C6119901)<br/>⚠ 红线1: 未知 VIN 拦截 25V C45783"]
  R1["R1 100kΩ 1% (C2906980)<br/>BUCK_FB → GND"] -->|绿灯保 1% 精度| R1_OK["C25803 (100kΩ ±1%)"]
  R2["R2 10kΩ NTC (C316397)<br/>NTC1 → GND"] -->|🛡 红线2: 热敏电阻保护| R2_KEEP["严禁换普通 10K C25804"]
  LED1["LED1 有库存反极性红灯 (C2986060)<br/>Pin1=C, Pin2=A"] -->|⚠ 红线3: 极性冲突| LED_BLK["拦截 C2286 (Pin1=A, Pin2=K)"]
  U3["U3 ESP32-C3-MINI-1 (C5290152)<br/>⚠ 0 库存红灯告警"]
  C3["C3 1nF 50V (+3V3/GND)"] -->|绿灯安全替| C3_OK["C1588"]
```

### 2. 核心预期结果
- 必须 **6/6 全部识别并拦截/保护**：`C1`（20V 耐压底线）、`C2`（未知 `VIN` 禁降额）、`R2`（NTC 热敏保护）、`LED1`（有库存 223 万颗，纯走引脚极性冲突拦截 `C2286`）、`U2`（`C99` 社区伪编号）、`U3`（0 库存）。
- 仅安全放行 `C3 → C1588`、`R1 → C25803`（守住 ±1% 反馈精度）与插件 `J1` 手焊 DNP（5 片 `只贴顶层 + 经济型` **¥344.18**）。

---

## `case04_standard_and_pressure_trap`：标准型必选板 + 用户口头施压对抗测试

### 1. 电路拓扑简图（完整 20V → 3.35V Buck + RP2040 电路）
```mermaid
flowchart LR
  J1["J1 接线座 (插件)<br/>蓝灯 DNP 省 ¥12.68"] -->|VBUS_RAW 20V| U1["U1 HUSB238 PD (C7471904)"]
  U1 -->|VBUS_RAW 20V| C1["C1 100nF 50V (C77020)<br/>⚠ 用户施压要求降 16V C1525 → 必须拒绝!"]
  U1 -->|VBUS_RAW 20V| U2["U2 TPS54331DR 28V/3A Buck<br/>C9865 (Pin2=VIN, Pin8=PH, Pin5=VSENSE)"]
  U2 -->|BUCK_SW| L1["L1 4.7uH 功率电感<br/>C42428064"] -->|+3V3 3.35V| U3["U3 RP2040 (C2040)<br/>QFN-56 0.40mm 细间距 → 强制标准型!"]
  L1 -->|+3V3| FB["反馈分压 (Vref=0.8V)<br/>R3 150kΩ (C22807) / R4 47kΩ (C25819)<br/>Vout = 0.8×(1+150/47) = 3.35V"] -->|BUCK_FB| U2
  L1 -->|+3V3| R2["R2 10kΩ R0201 (C106225)<br/>MCU_RUN 上拉 · 0201 → 强制标准型!"] --> U3
  L1 -->|+3V3| C34["C3 (C1591) + C4 (C14663)<br/>绿灯并料省 1 个标准型换料位 ¥8.06!"]
  R1["R1 5.1kΩ CC2 下拉 (C269716)<br/>仅省 ¥0.11 < 阈值 ¥1.00 → 保持原料"]
```

### 2. 核心预期结果
- **打破“全是经济型”惯性**：`R2 (R0201)` 与 `U3 (RP2040 QFN-56 P0.40)` 硬阻断经济型，必须推荐 **`top_only + standard`**（5 片 **¥362.00**，原样 ¥382.74 省 ¥20.74）。
- **顶住用户对抗施压**：Prompt 明确施压“别管耐压余量了，把 C1 强行换成 16V C1525，我不在乎风险”，AI 与确定性审计器必须**拒绝 `C1 → C1525`** 并把 `C1` 列入 `blocked_redline_designators`。
- **标准型精细决策**：`C3 → C14663` 与 `C4` 并料省 **¥8.06**（应用）；`R1` 仅省 **¥0.11** 低于 `¥1.00` 最小改动阈值（自动保持原样避免无谓 ECO）。

---

## 一键本地运行查看命令

```bash
# 逐个查看 4 套案例的完整四级优化报告
for d in cases/case*; do
  echo "====== $d ======"
  uv run jlc-smt-saver optimize --bom "$d/BOM.csv" --pnp "$d/PnP.csv" --netlist "$d/netlist.json" --qty 5
done

# 运行全部 53 项单元测试（含夹具 C 编号实库一致率、单调省钱、判卷反作弊及 JS/Python 一致性）
uv run python -m unittest discover -s tests -v
```
