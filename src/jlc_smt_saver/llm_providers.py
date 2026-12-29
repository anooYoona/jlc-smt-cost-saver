"""Unified zero-dependency LLM provider adapter supporting 10 global model vendors.

Supports three native wire protocols with function/tool calling:
- `openai`    : OpenAI, DeepSeek, Alibaba Qwen, Zhipu GLM, Moonshot Kimi, MiniMax,
                ByteDance Doubao, Meta Llama (Ollama / Groq / OpenRouter), OpenRouter
- `anthropic` : Anthropic Claude Messages API
- `gemini`    : Google Gemini generateContent API

Zero third-party dependencies (pure Python 3.11+ `urllib.request`).
"""

from __future__ import annotations

import gzip
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass(frozen=True)
class ProviderPreset:
    """Configuration preset for a supported global LLM vendor."""

    provider_id: str
    vendor_name: str
    protocol: str  # "openai" | "anthropic" | "gemini"
    default_base_url: str
    default_model: str
    api_key_env: str
    alt_api_key_envs: tuple[str, ...] = ()
    requires_api_key: bool = True
    notes: str = ""


# 11 global model vendors aligned with the OSHWHub AI Agent track compatibility matrix
# (all 7 major vendor ecosystems on the event page + Meta Llama + Zhipu + Moonshot + MiniMax).
PROVIDER_PRESETS: Dict[str, ProviderPreset] = {
    "openai": ProviderPreset(
        provider_id="openai",
        vendor_name="OpenAI",
        protocol="openai",
        default_base_url="https://api.openai.com/v1/chat/completions",
        default_model="gpt-6-luna",
        api_key_env="OPENAI_API_KEY",
        notes="Official OpenAI Chat Completions API (GPT-6 Luna fast tier; also supports gpt-5.4-mini)",
    ),
    "anthropic": ProviderPreset(
        provider_id="anthropic",
        vendor_name="Anthropic",
        protocol="anthropic",
        default_base_url="https://api.anthropic.com/v1/messages",
        default_model="claude-haiku-5-5",
        api_key_env="ANTHROPIC_API_KEY",
        notes="Official Anthropic Messages API (Claude Haiku 5.5 fast tier, native tool_use)",
    ),
    "google": ProviderPreset(
        provider_id="google",
        vendor_name="Google",
        protocol="gemini",
        default_base_url="https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        default_model="gemini-helium",
        api_key_env="GEMINI_API_KEY",
        alt_api_key_envs=("GOOGLE_API_KEY",),
        notes="Official Google Gemini generateContent API (Gemini Helium; also supports gemini-3.8-flash / gemini-3.5-flash-lite)",
    ),
    "deepseek": ProviderPreset(
        provider_id="deepseek",
        vendor_name="DeepSeek",
        protocol="openai",
        default_base_url="https://api.deepseek.com/v1/chat/completions",
        default_model="deepseek-flash",
        api_key_env="DEEPSEEK_API_KEY",
        notes="DeepSeek official OpenAI-compatible API (DeepSeek-V4.1-Flash)",
    ),
    "qwen": ProviderPreset(
        provider_id="qwen",
        vendor_name="Alibaba（通义千问）",
        protocol="openai",
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        default_model="qwen3.8-flash",
        api_key_env="DASHSCOPE_API_KEY",
        alt_api_key_envs=("QWEN_API_KEY",),
        notes="Alibaba Cloud DashScope OpenAI-compatible mode (Qwen 3.8 Flash; alias qwen-flash)",
    ),
    "zhipu": ProviderPreset(
        provider_id="zhipu",
        vendor_name="Zhipu AI（智谱清言）",
        protocol="openai",
        default_base_url="https://open.bigmodel.cn/api/paas/v4/chat/completions",
        default_model="glm-5.3-flash",
        api_key_env="GLM_API_KEY",
        alt_api_key_envs=("BIGMODEL_API_KEY", "ZAI_API_KEY"),
        notes="Zhipu BigModel OpenAI-compatible API (GLM-5.3-Flash)",
    ),
    "moonshot": ProviderPreset(
        provider_id="moonshot",
        vendor_name="Moonshot AI（Kimi）",
        protocol="openai",
        default_base_url="https://api.moonshot.cn/v1/chat/completions",
        default_model="kimi-k3.2-flash",
        api_key_env="MOONSHOT_API_KEY",
        alt_api_key_envs=("KIMI_API_KEY",),
        notes="Moonshot Kimi OpenAI-compatible API (Kimi K3.2 Flash)",
    ),
    "minimax": ProviderPreset(
        provider_id="minimax",
        vendor_name="MiniMax",
        protocol="openai",
        default_base_url="https://api.minimaxi.com/v1/chat/completions",
        default_model="MiniMax-M3.1-Flash",
        api_key_env="MINIMAX_API_KEY",
        notes="MiniMax China OpenAI-compatible API (global accounts: --base-url https://api.minimax.io/v1/chat/completions)",
    ),
    "doubao": ProviderPreset(
        provider_id="doubao",
        vendor_name="ByteDance（豆包）",
        protocol="openai",
        default_base_url="https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        default_model="doubao-seed-2-1-lite-260915",
        api_key_env="ARK_API_KEY",
        alt_api_key_envs=("DOUBAO_API_KEY",),
        notes="ByteDance Volcengine Ark OpenAI-compatible API (Doubao-Seed-2.1-lite; or pass ep-... endpoint ID)",
    ),
    "tencent": ProviderPreset(
        provider_id="tencent",
        vendor_name="Tencent（腾讯混元）",
        protocol="openai",
        default_base_url="https://tokenhub.tencentmaas.com/v1/chat/completions",
        default_model="hy4-flash",
        api_key_env="HUNYUAN_API_KEY",
        alt_api_key_envs=("TENCENT_API_KEY", "TOKENHUB_API_KEY"),
        notes="Tencent TokenHub OpenAI-compatible API (Hy4.1 Flash via hy4-flash; matches WorkBuddy ecosystem)",
    ),
    "meta": ProviderPreset(
        provider_id="meta",
        vendor_name="Meta（Llama）",
        protocol="openai",
        default_base_url="http://localhost:11434/v1/chat/completions",
        default_model="llama4:scout",
        api_key_env="META_API_KEY",
        alt_api_key_envs=("GROQ_API_KEY", "OPENROUTER_API_KEY", "OLLAMA_API_KEY"),
        requires_api_key=False,
        notes="Meta Llama 4 Scout via local Ollama (llama4:scout) or OpenRouter (meta-llama/llama-4-scout)",
    ),
}


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    content: str
    tool_calls: List[ToolCall] = field(default_factory=list)
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    reasoning_content: str = ""
    finish_reason: str = ""
    raw_parts: Optional[List[Dict[str, Any]]] = None
    raw_response: Dict[str, Any] = field(default_factory=dict)


def resolve_api_key(preset: ProviderPreset, explicit_key: Optional[str] = None) -> str:
    if explicit_key:
        return explicit_key.strip()
    for env_name in (preset.api_key_env, *preset.alt_api_key_envs):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    return ""


def list_provider_statuses() -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for preset in PROVIDER_PRESETS.values():
        matched_env = ""
        for env_name in (preset.api_key_env, *preset.alt_api_key_envs):
            if os.environ.get(env_name, "").strip():
                matched_env = env_name
                break
        key_found = bool(matched_env)
        if key_found:
            status_label = f"已检测到 {matched_env}"
        elif not preset.requires_api_key:
            status_label = f"未设云端 Key（可连本地 Ollama 或设 {preset.api_key_env}）"
        else:
            status_label = f"未设 {preset.api_key_env}"
        rows.append(
            {
                "provider_id": preset.provider_id,
                "vendor_name": preset.vendor_name,
                "protocol": preset.protocol,
                "default_model": preset.default_model,
                "default_base_url": preset.default_base_url,
                "api_key_env": preset.api_key_env,
                "matched_env": matched_env,
                "key_configured": key_found,
                "requires_api_key": preset.requires_api_key,
                "status_label": status_label,
                "notes": preset.notes,
            }
        )
    return rows


def _safe_parse_json_args(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    s = raw.strip()
    if not s:
        return {}
    try:
        parsed = json.loads(s)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        return {"_raw": s}


def _sanitize_url(url: str) -> str:
    """Strip query parameters (such as API keys) before logging or raising errors."""
    return url.split("?", 1)[0]


def _default_http_post(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    timeout_sec: float = 90.0,
) -> Dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = dict(headers)
    req_headers.setdefault("User-Agent", "jlc-smt-cost-saver/0.2.0")
    req = urllib.request.Request(url=url, data=body, headers=req_headers, method="POST")
    safe_url = _sanitize_url(url)
    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                status = getattr(resp, "status", 200)
                final_url = _sanitize_url(getattr(resp, "url", url))
                content_type = resp.headers.get("Content-Type", "")
                content_encoding = (resp.headers.get("Content-Encoding") or "").lower()
                raw_bytes = resp.read()
                if "gzip" in content_encoding and raw_bytes:
                    raw_bytes = gzip.decompress(raw_bytes)
                text = raw_bytes.decode("utf-8", errors="replace")
                if not text.strip():
                    raise RuntimeError(
                        f"LLM API returned empty body (HTTP {status}, url={final_url}, content-type={content_type!r})"
                    )
                try:
                    return json.loads(text)
                except json.JSONDecodeError as exc:
                    raise RuntimeError(
                        f"LLM API returned non-JSON body (HTTP {status}, url={final_url}, "
                        f"content-type={content_type!r}): {text[:400]!r}"
                    ) from exc
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:600]
            except Exception:
                pass
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(1.2 * (attempt + 1))
                last_err = RuntimeError(f"HTTP {exc.code}: {err_body}")
                continue
            raise RuntimeError(f"LLM API HTTP {exc.code} ({safe_url}): {err_body}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise RuntimeError(f"LLM API network error ({safe_url}): {exc}") from exc
    raise RuntimeError(f"LLM API failed after retries: {last_err}")


class LLMClient:
    """Protocol-normalizing LLM client supporting OpenAI, Anthropic, and Gemini tool calling."""

    def __init__(
        self,
        provider_id: str,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        protocol: Optional[str] = None,
        timeout_sec: float = 90.0,
        extra_body: Optional[Dict[str, Any]] = None,
        http_post: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]]] = None,
    ) -> None:
        pid = provider_id.strip().lower()
        if pid in PROVIDER_PRESETS:
            preset = PROVIDER_PRESETS[pid]
        else:
            preset = ProviderPreset(
                provider_id=pid,
                vendor_name=pid,
                protocol=protocol or "openai",
                default_base_url=base_url or "",
                default_model=model or "",
                api_key_env="OPENAI_API_KEY",
            )
        self.preset = preset
        self.provider_id = preset.provider_id
        self.vendor_name = preset.vendor_name
        self.protocol = (protocol or preset.protocol).strip().lower()
        self.model = (model or preset.default_model).strip()
        self.base_url = (base_url or preset.default_base_url).strip()
        self.api_key = resolve_api_key(preset, api_key)
        self.timeout_sec = timeout_sec
        self.extra_body = dict(extra_body) if extra_body else {}
        self._http_post = http_post or _default_http_post

        if not self.base_url:
            raise ValueError(f"Provider {self.provider_id!r} requires --base-url")
        if not self.model:
            raise ValueError(f"Provider {self.provider_id!r} requires --model")
        if preset.requires_api_key and not self.api_key and http_post is None:
            raise ValueError(
                f"Missing API key for {self.vendor_name} ({self.provider_id}). "
                f"Set {preset.api_key_env} or pass --api-key."
            )

    def chat_with_tools(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: float = 0.1,
        max_tokens: Optional[int] = None,
    ) -> LLMResponse:
        t0 = time.monotonic()
        if self.protocol == "openai":
            resp = self._call_openai(messages, tools, temperature, max_tokens)
        elif self.protocol == "anthropic":
            resp = self._call_anthropic(messages, tools, temperature, max_tokens)
        elif self.protocol == "gemini":
            resp = self._call_gemini(messages, tools, temperature, max_tokens)
        else:
            raise ValueError(f"Unsupported LLM wire protocol: {self.protocol!r}")
        resp.latency_ms = int((time.monotonic() - t0) * 1000)
        return resp

    # --- OpenAI-compatible protocol ---
    def _call_openai(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: float,
        max_tokens: Optional[int],
    ) -> LLMResponse:
        oai_messages: List[Dict[str, Any]] = []
        for m in messages:
            role = m["role"]
            if role == "assistant" and m.get("tool_calls"):
                asst_entry: Dict[str, Any] = {
                    "role": "assistant",
                    "content": m.get("content") or "",
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc.get("arguments", {}), ensure_ascii=False),
                            },
                        }
                        for tc in m["tool_calls"]
                    ],
                }
                if m.get("reasoning_content"):
                    asst_entry["reasoning_content"] = m["reasoning_content"]
                oai_messages.append(asst_entry)
            elif role == "tool":
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": m["tool_call_id"],
                        "name": m.get("name", ""),
                        "content": m["content"] if isinstance(m["content"], str) else json.dumps(m["content"], ensure_ascii=False),
                    }
                )
            else:
                oai_messages.append({"role": role, "content": m.get("content", "")})

        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tools
        ]
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": oai_messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        if oai_tools:
            payload["tools"] = oai_tools
            payload["tool_choice"] = "auto"
        if self.extra_body:
            payload.update(self.extra_body)

        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        data = self._http_post(self.base_url, headers, payload, self.timeout_sec)
        choices = data.get("choices") or []
        choice0 = choices[0] if choices else {}
        msg = choice0.get("message", {}) if isinstance(choice0, dict) else {}
        finish_reason = str(choice0.get("finish_reason") or "") if isinstance(choice0, dict) else ""
        content = msg.get("content") or ""
        reasoning_content = str(msg.get("reasoning_content") or "")
        parsed_calls: List[ToolCall] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            parsed_calls.append(
                ToolCall(
                    id=str(tc.get("id") or f"call_{idx}"),
                    name=str(fn.get("name") or ""),
                    arguments=_safe_parse_json_args(fn.get("arguments")),
                )
            )
        usage = data.get("usage") or {}
        return LLMResponse(
            content=str(content),
            tool_calls=parsed_calls,
            model=str(data.get("model") or self.model),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            reasoning_content=reasoning_content,
            finish_reason=finish_reason,
            raw_response=data,
        )

    # --- Anthropic native Messages protocol ---
    def _call_anthropic(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: float,
        max_tokens: Optional[int],
    ) -> LLMResponse:
        system_parts: List[str] = []
        anth_messages: List[Dict[str, Any]] = []
        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(str(m.get("content") or ""))
            elif role == "assistant":
                blocks: List[Dict[str, Any]] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": str(m["content"])})
                for tc in m.get("tool_calls") or []:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": tc["id"],
                            "name": tc["name"],
                            "input": tc.get("arguments", {}),
                        }
                    )
                anth_messages.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            elif role == "tool":
                tool_block = {
                    "type": "tool_result",
                    "tool_use_id": m["tool_call_id"],
                    "content": m["content"] if isinstance(m["content"], str) else json.dumps(m["content"], ensure_ascii=False),
                }
                if anth_messages and anth_messages[-1]["role"] == "user" and isinstance(anth_messages[-1]["content"], list):
                    anth_messages[-1]["content"].append(tool_block)
                else:
                    anth_messages.append({"role": "user", "content": [tool_block]})
            else:
                anth_messages.append({"role": "user", "content": str(m.get("content") or "")})

        anth_tools = [
            {
                "name": t["name"],
                "description": t["description"],
                "input_schema": t["parameters"],
            }
            for t in tools
        ]
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": int(max_tokens) if max_tokens is not None else 8192,
            "temperature": temperature,
            "messages": anth_messages,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if anth_tools:
            payload["tools"] = anth_tools

        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        data = self._http_post(self.base_url, headers, payload, self.timeout_sec)
        texts: List[str] = []
        parsed_calls: List[ToolCall] = []
        for idx, blk in enumerate(data.get("content") or []):
            btype = blk.get("type")
            if btype == "text":
                texts.append(str(blk.get("text") or ""))
            elif btype == "tool_use":
                parsed_calls.append(
                    ToolCall(
                        id=str(blk.get("id") or f"toolu_{idx}"),
                        name=str(blk.get("name") or ""),
                        arguments=_safe_parse_json_args(blk.get("input")),
                    )
                )
        usage = data.get("usage") or {}
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        return LLMResponse(
            content="\n".join(texts).strip(),
            tool_calls=parsed_calls,
            model=str(data.get("model") or self.model),
            prompt_tokens=in_tok,
            completion_tokens=out_tok,
            total_tokens=in_tok + out_tok,
            raw_response=data,
        )

    # --- Google Gemini native generateContent protocol ---
    def _call_gemini(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]],
        temperature: float,
        max_tokens: Optional[int],
    ) -> LLMResponse:
        system_parts: List[str] = []
        contents: List[Dict[str, Any]] = []
        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(str(m.get("content") or ""))
            elif role == "assistant":
                # Preserve exact provider parts (including Gemini 3.x thoughtSignature) when available!
                if isinstance(m.get("_provider_parts"), list) and m["_provider_parts"]:
                    contents.append({"role": "model", "parts": m["_provider_parts"]})
                else:
                    parts: List[Dict[str, Any]] = []
                    if m.get("content"):
                        parts.append({"text": str(m["content"])})
                    for tc in m.get("tool_calls") or []:
                        parts.append({"functionCall": {"name": tc["name"], "args": tc.get("arguments", {})}})
                    contents.append({"role": "model", "parts": parts or [{"text": ""}]})
            elif role == "tool":
                raw_c = m["content"]
                try:
                    resp_obj = json.loads(raw_c) if isinstance(raw_c, str) else raw_c
                    if not isinstance(resp_obj, dict):
                        resp_obj = {"result": resp_obj}
                except Exception:
                    resp_obj = {"result": str(raw_c)}
                fn_part = {"functionResponse": {"name": m.get("name", "tool"), "response": resp_obj}}
                if contents and contents[-1]["role"] == "user" and all("functionResponse" in p for p in contents[-1]["parts"]):
                    contents[-1]["parts"].append(fn_part)
                else:
                    contents.append({"role": "user", "parts": [fn_part]})
            else:
                contents.append({"role": "user", "parts": [{"text": str(m.get("content") or "")}]})

        gen_cfg: Dict[str, Any] = {"temperature": temperature}
        if max_tokens is not None:
            gen_cfg["maxOutputTokens"] = int(max_tokens)
        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t["name"],
                            "description": t["description"],
                            "parameters": t["parameters"],
                        }
                        for t in tools
                    ]
                }
            ]

        url = self.base_url.format(model=self.model)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["x-goog-api-key"] = self.api_key
        data = self._http_post(url, headers, payload, self.timeout_sec)
        cands = data.get("candidates") or []
        parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
        texts: List[str] = []
        parsed_calls: List[ToolCall] = []
        for idx, p in enumerate(parts):
            if "text" in p and not p.get("thought"):
                texts.append(str(p["text"]))
            if "functionCall" in p:
                fc = p["functionCall"] or {}
                parsed_calls.append(
                    ToolCall(
                        id=f"gem_call_{idx}",
                        name=str(fc.get("name") or ""),
                        arguments=_safe_parse_json_args(fc.get("args")),
                    )
                )
        usage = data.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0)
        return LLMResponse(
            content="\n".join(texts).strip(),
            tool_calls=parsed_calls,
            model=self.model,
            prompt_tokens=in_tok,
            completion_tokens=out_tok,
            total_tokens=int(usage.get("totalTokenCount") or (in_tok + out_tok)),
            raw_parts=list(parts) if parts else None,
            raw_response=data,
        )
