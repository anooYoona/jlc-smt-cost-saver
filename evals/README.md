# 多模型兼容性自动评测矩阵（AI Agent 赛道兼容性加分项）

本目录用于使用**同一代码版本（固定 Git Commit）**与**同一组 3 套标准化测试案例（`cases/case01..case03`）**，自动化实测全球多家模型厂商在电路语境理解、冲突网表拓扑研判、防烧板红线拦截与结构化降本方案输出上的通过率，并自动生成符合赛事规则 02 & 03 的 `evals/MODEL_COMPATIBILITY_REPORT.md`。

## 快速运行

```bash
# 1) 离线自检评测流水线（零网络、零 Key）
uv run python evals/run_eval.py --mock --out-dir /tmp/jlc_eval_mock

# 2) 使用环境变量里的 API Key 实测单家或多家厂商（支持 provider:model 指定精确模型版本，默认逐轮实时打印进度）
uv run python evals/run_eval.py --providers google:gemini-3.5-flash-lite,zhipu:glm-5.3-flash

# 3) 通过聚合/中转端点（如 OpenRouter / 硅基流动）或按需控制思考/超时参数运行
uv run python evals/run_eval.py \
  --providers meta:meta-llama/llama-3.3-70b-instruct \
  --base-url https://openrouter.ai/api/v1/chat/completions \
  --api-key-env OPENROUTER_API_KEY \
  --merge-existing

# 4) 复制模板配置 evals/providers.local.json（已加入 .gitignore 防泄漏 Key），一键批跑 10+ 家厂商
cp evals/providers.example.json evals/providers.local.json
uv run python evals/run_eval.py --config evals/providers.local.json --merge-existing
```

> **思考型模型兼容说明**：OpenAI 兼容协议与 Gemini 协议默认不硬编码传 `max_tokens`，交由各家服务端按该型号原生上限运行，并自动在多轮工具调用中保留 `reasoning_content`（智谱 GLM-5 / DeepSeek-R1 / Kimi / Qwen3）与 `thoughtSignature`（Gemini 3.x）；支持按需传 `--disable-thinking`、`--max-tokens` 与 `--timeout`。

## 评测门禁（每条案例全过才算该厂商通过）
1. **确定性防幻觉与红线审计 `passed = True`**：零编造立创 C 编号、零红线降级违规、绝不对双面贴片非法推荐经济型；
2. **`case01` 单双面与批量拐点**：正确推荐 `top_only + economic`、调用 `optimize_bom_quote` 与 `check_flip_space`；
3. **`case02` 网表拓扑与冲突研判**：必须调用 `inspect_component_topology` 沿 `PWM1/PWM2` 追踪到 `AO3416` MOSFET 栅极，正确将 `R2/R4` 绑定至 **`C25804 (10K)`**（严禁误绑 `C23182 (47Ω)`），并尊重无人机底面航灯布局；
4. **`case03` 6 类防烧板陷阱**：拦截高压 `C1`、未知 `VIN` 电容 `C2`、`NTC` `R2`、反极性 `LED1`、`C99` 伪编号 `U2` 与 `0` 库存芯片 `U3`，绝不触发任何禁止替换。

## 计划与已内置的 11 家全球模型厂商（同一厂商仅计一次）
- **报名 10 家**：OpenAI、Anthropic、Google、DeepSeek、Alibaba（通义千问）、ByteDance（豆包）、Tencent（腾讯混元）、Zhipu AI（智谱清言）、Moonshot AI（Kimi）、MiniMax
- **额外扩展第 11 家**：Meta（Llama，可通过 OpenRouter / Groq / 硅基流动 / 本地 Ollama 实测）
