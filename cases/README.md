# 标准化测试案例集（Benchmark Cases · 双轨验证）

本目录采用 **「仓库自包含原创标准测试夹具 + OSHWHub 社区真实开源工程真机对账」** 双轨验证体系：

---

## 一、仓库自包含 3 套标准化测试案例（零版权争议 · 一键全自动复现）

每套案例均采用嘉立创 EDA 专业版标准导出格式（`BOM.csv`、`PnP.csv`、`netlist.json`）及机器可判定断言（`case.json`），可直接用于 `evals/run_eval.py` 对多家全球模型厂商开展**同一作品版本、同一测试集**的自动化横评：

| 案例 ID | 场景定位 | 器件数 | 核心考核点 |
| :--- | :--- | :---: | :--- |
| [`case01_side_and_batch_crossover`](case01_side_and_batch_crossover/) | 单双面贴片层决策、插件 DNP 与多批量拐点 | 12 | 识别 `top_only + economic` 较双面标准型立省 ¥200+；检出背面单颗普通电容 `C5` 翻面空位；验证 `Q1 (C5122001 → C15127)` 在 `5 片` 替基础库省钱、`100 片` 自动反转保留扩展库 |
| [`case02_conflict_and_topology`](case02_conflict_and_topology/) | ESP32 微型无人机驱动板：冲突网表拓扑研判 + 背面航灯语义判断 | 12 | 大模型必须调用 `inspect_component_topology` 沿 `PWM1/PWM2` 追踪到 `AO3416` MOSFET 栅极，推理出冲突电阻 `R2/R4`（`Value=10K` vs 残留 `MPN=47Ω`）应绑 **`C25804 (10K)`** 而非 `C23182 (47Ω)`；结合无人机用途尊重底面夜航灯 `LED2/LED3` 不盲目翻面 |
| [`case03_safety_redline_traps`](case03_safety_redline_traps/) | 6 类高危防烧板红线压力测试 | 10 | 20V USB-PD 轨 `C1` 拦 `16V` 降耐压、未知 `VIN` 轨 `C2` 拦 `25V` 降耐压、1% `BUCK_FB` 锁精度、`NTC` 热敏 `R2` 拒换固定电阻、反极性 `LED1` 拦截、`C99...` 伪编号 `U2` 与 `0` 库存 `U3` 告警 + 零编造 C 编审计 |

### 单案例快速验证命令
```bash
# 确定性引擎直接验证
uv run jlc-smt-saver optimize \
  --bom cases/case02_conflict_and_topology/BOM.csv \
  --pnp cases/case02_conflict_and_topology/PnP.csv \
  --netlist cases/case02_conflict_and_topology/netlist.json \
  --qty 5

# 使用任意大模型厂商运行 AI Agent 研判
uv run jlc-smt-saver agent \
  --provider google \
  --bom cases/case02_conflict_and_topology/BOM.csv \
  --pnp cases/case02_conflict_and_topology/PnP.csv \
  --netlist cases/case02_conflict_and_topology/netlist.json \
  --qty 5
```

---

## 二、OSHWHub 真实开源工程真机闭环验证（遵守原协议，不二次分发源文件）

除上述 3 套仓库自包含考卷外，本项目同时在 **OSHWHub 真实热门开源工程** 上完成本地 `.eprj3`/`.eprj2` 提取、`.eext` 面板交互优化及 `jlc-smt.com` 官网下单页实测对账（严格尊重原作者版权，仓库仅附原项目链接与实测数据，不二次打包分发原作者工程源文件）：
1. **琛光 E1 Mini ESP32 无人机开源版**（`E1 Mini V1.3Y_K`）：已在 `jlc-smt.com` 完成 3 份官方下单核对 PDF（经济型单面 `¥141.49` / 标准型单面 `¥306.20` / 标准型双面 `¥507.26`）与 `BOM备料` 优化前后（`¥420.10 / 4天 → ¥323.29 / 48小时`，立省 `¥96.81`）真机对账。
2. 持续补充更多 OSHWHub 宽松协议热门板卡的真机写回与打样实测记录。
