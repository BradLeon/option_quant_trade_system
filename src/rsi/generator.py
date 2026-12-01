"""RSI 角色 1（出主意的大脑）与角色 4（错题本蒸馏管理员）实现。

支持双模式驱动（与设计文档决策 3 完全一致）：
1. Agent 交互模式（默认零 API Key）：导出含《错题本》、体检单、白名单网格的结构化 Context / Prompt，
   接收外部 Agent 或研究员提交的 JSON 候选列表并校验解析；
2. 自动运行模式：
   - 可插拔 `OpenAICompatibleBrainAdapter`（通过环境变量接 Gemini/OpenAI/Claude 兼容接口）；
   - 内置离线 `DiagnosticGuidedBrainAdapter`（根据体检单中 `worst_macro_regimes` 痛点与历史去重，
     自动提出符合标准网格的经济学候选假设，便于离线测试与零成本启动）。

并包含 `PlaybookCurator`（每轮实验后自动对比成败案例，提炼规律写入 `data/rsi/playbook.md`）
以及 `EvolutionOrchestrator`（串联 4 个角色跑完一轮研发期进化，严守不碰保险柜与实盘配置）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from src.rsi.evaluator import DiagnosticEvaluator
from src.rsi.gatekeeper import AntiOverfitGatekeeper
from src.rsi.memory import ExperimentMemory
from src.rsi.models import (
    ALLOWED_ADD_COOLDOWN_DAYS,
    ALLOWED_CAPS,
    ALLOWED_ERP_FLOORS,
    ALLOWED_HIGH_PERCENTILES,
    ALLOWED_LOOKBACK_DAYS,
    ALLOWED_LOW_PERCENTILES,
    ALLOWED_MAX_MOMENTUM_SCORES,
    ALLOWED_PCT_WINDOWS,
    ALLOWED_RATE_BPS,
    ALLOWED_RATE_LEVELS,
    ALLOWED_REBALANCE_THRESHOLDS,
    ALLOWED_SIGNAL_COUNTS,
    ALLOWED_SMA_DAYS,
    DiagnosticReport,
    EVOLUTION_END_DATE,
    EVOLUTION_START_DATE,
    GateReport,
    HypothesisSpec,
)

logger = logging.getLogger(__name__)


# ============================================================
# 1. 可插拔大脑适配器协议
# ============================================================


@runtime_checkable
class BrainAdapter(Protocol):
    """大脑适配器接口：支持 LLM API、Agent 交互或诊断驱动启发式。"""

    def propose_candidates(
        self,
        prompt: str,
        context: dict[str, Any],
        max_candidates: int = 3,
    ) -> list[dict[str, Any]]: ...

    def reflect_round(
        self,
        prompt: str,
        round_payload: dict[str, Any],
    ) -> str: ...


GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_GEMINI_MODEL = "gemini-4-carbon"
DEFAULT_GEMINI_THINKING_LEVEL = "medium"


def _build_proxy_openers() -> list[urllib.request.OpenerDirector]:
    """构造网络 opener 列表：优先使用环境变量代理，未配置时自动兜底本机常见代理端口（10080 / 7897）。"""
    has_env_proxy = bool(
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
    )
    if has_env_proxy:
        return [urllib.request.build_opener()]
    custom_proxy = (os.environ.get("RSI_LLM_PROXY") or "").strip()
    proxy_urls = [p for p in [custom_proxy, "http://127.0.0.1:10080", "http://127.0.0.1:7897"] if p]
    openers = [
        urllib.request.build_opener(urllib.request.ProxyHandler({"http": pu, "https": pu}))
        for pu in dict.fromkeys(proxy_urls)
    ]
    openers.append(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    return openers


def _load_dotenv_if_present(dotenv_path: Path | None = None) -> None:
    """温和加载项目根目录 .env（不覆盖已存在的环境变量）。"""
    path = dotenv_path or (Path.cwd() / ".env")
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=path, override=False)
        return
    except Exception:
        pass
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception as exc:
        logger.debug(f"Failed to parse .env: {exc}")


def _is_valid_api_key(val: str | None) -> bool:
    if not val:
        return False
    cleaned = val.strip()
    if not cleaned:
        return False
    low = cleaned.lower()
    if low.startswith("your-") or low.startswith("your_") or low in ("changeme", "placeholder", "xxx"):
        return False
    return True


def _strip_json_fences(raw: str) -> str:
    txt = raw.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", txt, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else txt


class OpenAICompatibleBrainAdapter:
    """标准 OpenAI 兼容协议 LLM 客户端（零额外依赖，支持 Gemini/OpenAI/DeepSeek 等）。"""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        _load_dotenv_if_present()
        if api_key:
            self._api_key = api_key
            self._base_url = (base_url or os.environ.get("RSI_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
            self._model = model or os.environ.get("RSI_LLM_MODEL", "gpt-4o-mini")
        elif _is_valid_api_key(os.environ.get("RSI_LLM_API_KEY")):
            self._api_key = os.environ["RSI_LLM_API_KEY"].strip()
            self._base_url = (base_url or os.environ.get("RSI_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
            self._model = model or os.environ.get("RSI_LLM_MODEL", "gpt-4o-mini")
        elif _is_valid_api_key(os.environ.get("GEMINI_API_KEY")):
            self._api_key = os.environ["GEMINI_API_KEY"].strip()
            self._base_url = (
                base_url
                or os.environ.get("GEMINI_BASE_URL")
                or os.environ.get("RSI_LLM_BASE_URL")
                or GEMINI_OPENAI_BASE_URL
            ).rstrip("/")
            self._model = (
                model
                or os.environ.get("GEMINI_MODEL")
                or os.environ.get("RSI_LLM_MODEL")
                or DEFAULT_GEMINI_MODEL
            )
        else:
            self._api_key = ""
            self._base_url = (base_url or os.environ.get("RSI_LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
            self._model = model or os.environ.get("RSI_LLM_MODEL", "gpt-4o-mini")
        if timeout is None:
            try:
                timeout = float(os.environ.get("RSI_LLM_TIMEOUT", "120"))
            except ValueError:
                timeout = 120.0
        self._timeout = timeout
        # 对 Gemini 等默认深度思考模型，默认使用 reasoning_effort="low" 避免思考超长导致超时（可通过 RSI_LLM_REASONING_EFFORT 调整）
        env_effort = os.environ.get("RSI_LLM_REASONING_EFFORT")
        if env_effort is not None:
            self._reasoning_effort: str | None = env_effort.strip() or None
        elif "gemini-" in self._model.lower():
            self._reasoning_effort = "low"
        else:
            self._reasoning_effort = None
        self.last_source: str = "llm"
        self.last_error: str = ""

    def _build_openers(self) -> list[urllib.request.OpenerDirector]:
        return _build_proxy_openers()

    @staticmethod
    def _read_stream_or_json(resp: Any) -> str:
        """兼容 SSE 流式响应（data: {...}）与普通一次性 JSON 响应。"""
        content_type = str(resp.headers.get("Content-Type", "") or "").lower()
        if "text/event-stream" not in content_type:
            raw_bytes = resp.read()
            raw_text = raw_bytes.decode("utf-8", errors="ignore").strip()
            if raw_text.startswith("{"):
                data = json.loads(raw_text)
                return str(data["choices"][0]["message"]["content"])
            # 某些代理可能未透传 text/event-stream header，但正文仍是 SSE
            lines = raw_text.splitlines()
        else:
            lines = [raw_line.decode("utf-8", errors="ignore") for raw_line in resp]

        chunks: list[str] = []
        for raw_line in lines:
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            obj = json.loads(payload)
            choices = obj.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or choices[0].get("message") or {}
            piece = delta.get("content")
            if piece:
                chunks.append(str(piece))
        return "".join(chunks)

    def _chat(self, system_prompt: str, user_prompt: str, json_mode: bool = False) -> str:
        if not self._api_key:
            raise RuntimeError("Missing RSI_LLM_API_KEY or GEMINI_API_KEY for OpenAICompatibleBrainAdapter")

        def _send_once(use_effort: bool) -> str:
            body: dict[str, Any] = {
                "model": self._model,
                "temperature": 0.3,
                "stream": True,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            if use_effort and self._reasoning_effort:
                body["reasoning_effort"] = self._reasoning_effort

            req = urllib.request.Request(
                f"{self._base_url}/chat/completions",
                data=json.dumps(body).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._api_key}",
                },
                method="POST",
            )
            last_net_err: Exception | None = None
            for opener in self._build_openers():
                try:
                    with opener.open(req, timeout=self._timeout) as resp:
                        return self._read_stream_or_json(resp)
                except urllib.error.HTTPError as exc:
                    # 服务端已明确响应 HTTP 状态码（如 400/401/429），无需换代理重试
                    err_body = ""
                    try:
                        err_body = exc.read().decode("utf-8", errors="ignore")[:500]
                    except Exception:
                        pass
                    if use_effort and exc.code == 400 and "reasoning_effort" in err_body.lower():
                        return _send_once(use_effort=False)
                    raise RuntimeError(f"HTTP {exc.code} ({self._model}): {err_body or exc.reason}") from exc
                except Exception as exc:
                    last_net_err = exc
                    continue
            raise RuntimeError(f"Network/proxy error ({self._model}): {last_net_err}") from last_net_err

        return _send_once(use_effort=True)

    def propose_candidates(
        self,
        prompt: str,
        context: dict[str, Any],
        max_candidates: int = 3,
    ) -> list[dict[str, Any]]:
        self.last_source = "llm"
        self.last_error = ""
        try:
            raw = self._chat(
                system_prompt=(
                    "你是资深量化投资研究员，负责提出结构化、抗过拟合、符合标准离散参数网格的策略改进假设。"
                    "必须严格返回 JSON 对象: {\"candidates\": [...]}。"
                ),
                user_prompt=prompt,
                json_mode=True,
            )
            parsed = json.loads(_strip_json_fences(raw))
            items = parsed.get("candidates", parsed if isinstance(parsed, list) else [])
            if items:
                return list(items)[:max_candidates]
            self.last_error = "LLM 返回空候选列表"
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning(f"LLM API propose failed ({exc}); falling back to DiagnosticGuidedBrainAdapter.")
        self.last_source = "fallback"
        return DiagnosticGuidedBrainAdapter().propose_candidates(prompt, context, max_candidates=max_candidates)

    def reflect_round(self, prompt: str, round_payload: dict[str, Any]) -> str:
        try:
            return self._chat(
                system_prompt="你是量化研究错题本管理员，请用简洁大白话总结本轮成败规律与下轮建议（Markdown 列表）。",
                user_prompt=prompt,
                json_mode=False,
            )
        except Exception as exc:
            logger.warning(f"LLM API reflect failed ({exc}); falling back to deterministic reflection.")
            return PlaybookCurator.format_deterministic_reflection(round_payload)


class GeminiInteractionsBrainAdapter:
    """Google Gemini 官方 Interactions API 客户端（严格按 gemini-4-carbon 官方文档实现）。

    规范要点（https://aistudio.google.com/docs/whats-new-gemini-4-carbon）：
    - Endpoint : POST https://generativelanguage.googleapis.com/v1beta/interactions
    - Auth     : Header `x-goog-api-key: $GEMINI_API_KEY`
    - Request  : `model`, `stream: true`, `system_instruction`, `input`,
                 `generation_config: {"thinking_level": "low"|"medium"|"high"}`
                 （注意：gemini-4-carbon 忽略 temperature/top_p/top_k，严禁传 thinking_budget）
    - Response : SSE (`text/event-stream`) 实时推送 `interaction.created` / `step.start` /
                 `step.delta` / `interaction.completed` 及 `: keep-alive` 心跳；
                 仅提取 `event_type == "step.delta"` 且 `delta.type == "text"` 的文本分片，
                 彻底隔离内部 `thought` / `signature` 载荷，避免长思考触发代理超时。
    """

    def __init__(
        self,
        api_key: str | None = None,
        endpoint: str | None = None,
        model: str | None = None,
        thinking_level: str | None = None,
        timeout: float | None = None,
    ) -> None:
        _load_dotenv_if_present()
        self._api_key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
        self._endpoint = (endpoint or os.environ.get("GEMINI_INTERACTIONS_URL") or GEMINI_INTERACTIONS_URL).strip()
        self._model = (
            model
            or os.environ.get("GEMINI_MODEL")
            or os.environ.get("RSI_LLM_MODEL")
            or DEFAULT_GEMINI_MODEL
        ).strip()
        raw_level = (
            thinking_level
            or os.environ.get("GEMINI_THINKING_LEVEL")
            or os.environ.get("RSI_LLM_THINKING_LEVEL")
            or DEFAULT_GEMINI_THINKING_LEVEL
        ).strip().lower()
        self._thinking_level = raw_level if raw_level in ("low", "medium", "high") else DEFAULT_GEMINI_THINKING_LEVEL
        if timeout is None:
            try:
                timeout = float(os.environ.get("RSI_LLM_TIMEOUT", "180"))
            except ValueError:
                timeout = 180.0
        self._timeout = timeout
        self.last_source: str = "llm"
        self.last_error: str = ""

    @staticmethod
    def _read_interactions_stream(resp: Any) -> str:
        """严格按 Interactions API SSE 事件流解析，仅提取 delta.type == 'text' 文本输出。"""
        content_type = str(resp.headers.get("Content-Type", "") or "").lower()
        if "text/event-stream" not in content_type:
            raw_text = resp.read().decode("utf-8", errors="ignore").strip()
            if raw_text.startswith("{"):
                data = json.loads(raw_text)
                if isinstance(data.get("output_text"), str):
                    return data["output_text"]
                outputs = data.get("outputs") or (data.get("interaction") or {}).get("outputs") or []
                return "".join(
                    str(o.get("text", ""))
                    for o in outputs
                    if isinstance(o, dict) and o.get("type") == "text"
                )
            lines = raw_text.splitlines()
        else:
            lines = (raw_line.decode("utf-8", errors="ignore") for raw_line in resp)

        chunks: list[str] = []
        for raw_line in lines:
            line = raw_line.strip()
            # 忽略空行、event: 声明行与代理/服务端心跳 (: keep-alive)
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                event = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if event.get("event_type") == "step.delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text" and delta.get("text"):
                    chunks.append(str(delta["text"]))
        return "".join(chunks)

    def _chat(self, system_prompt: str, user_prompt: str, json_mode: bool = False) -> str:
        if not self._api_key:
            raise RuntimeError("Missing GEMINI_API_KEY for GeminiInteractionsBrainAdapter")

        sys_text = system_prompt
        if json_mode and "JSON" not in sys_text.upper():
            sys_text = f"{sys_text}\n请仅输出严格合法的 JSON 对象，不要包含额外解释。"

        body: dict[str, Any] = {
            "model": self._model,
            "stream": True,
            "system_instruction": sys_text,
            "input": user_prompt,
            "generation_config": {
                "thinking_level": self._thinking_level,
            },
        }
        req = urllib.request.Request(
            self._endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self._api_key,
            },
            method="POST",
        )
        last_net_err: Exception | None = None
        for opener in _build_proxy_openers():
            try:
                with opener.open(req, timeout=self._timeout) as resp:
                    text = self._read_interactions_stream(resp)
                    if not text.strip():
                        raise RuntimeError(f"Empty text output from Interactions API ({self._model})")
                    return text
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="ignore")[:500]
                except Exception:
                    pass
                raise RuntimeError(f"HTTP {exc.code} ({self._model}): {err_body or exc.reason}") from exc
            except Exception as exc:
                last_net_err = exc
                continue
        raise RuntimeError(f"Network/proxy error ({self._model}): {last_net_err}") from last_net_err

    def propose_candidates(
        self,
        prompt: str,
        context: dict[str, Any],
        max_candidates: int = 3,
    ) -> list[dict[str, Any]]:
        self.last_source = "llm"
        self.last_error = ""
        try:
            raw = self._chat(
                system_prompt=(
                    "你是资深量化投资研究员，负责提出结构化、抗过拟合、符合标准离散参数网格的策略改进假设。"
                    "必须严格仅输出 JSON 对象（不要用 Markdown 代码块包裹之外的多余文本）: {\"candidates\": [...]}。"
                ),
                user_prompt=prompt,
                json_mode=True,
            )
            parsed = json.loads(_strip_json_fences(raw))
            items = parsed.get("candidates", parsed if isinstance(parsed, list) else [])
            if items:
                return list(items)[:max_candidates]
            self.last_error = "LLM 返回空候选列表"
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning(f"Gemini Interactions API propose failed ({exc}); falling back to DiagnosticGuidedBrainAdapter.")
        self.last_source = "fallback"
        return DiagnosticGuidedBrainAdapter().propose_candidates(prompt, context, max_candidates=max_candidates)

    def reflect_round(self, prompt: str, round_payload: dict[str, Any]) -> str:
        try:
            return self._chat(
                system_prompt="你是量化研究错题本管理员，请用简洁大白话总结本轮成败规律与下轮建议（Markdown 列表）。",
                user_prompt=prompt,
                json_mode=False,
            )
        except Exception as exc:
            logger.warning(f"Gemini Interactions API reflect failed ({exc}); falling back to deterministic reflection.")
            return PlaybookCurator.format_deterministic_reflection(round_payload)


def resolve_default_brain_adapter() -> BrainAdapter:
    """根据 .env / 环境变量自动选择大脑：
    - 配置了 RSI_LLM_API_KEY → OpenAICompatibleBrainAdapter
    - 配置了 GEMINI_API_KEY → 优先使用官方 GeminiInteractionsBrainAdapter (/v1beta/interactions)
      （若显式指定 GEMINI_BASE_URL 指向 OpenAI 兼容路径，则仍走 OpenAICompatibleBrainAdapter）
    - 否则回退离线启发式大脑 DiagnosticGuidedBrainAdapter
    """
    _load_dotenv_if_present()
    mode = os.environ.get("RSI_BRAIN_MODE", "auto").strip().lower()
    if mode == "heuristic":
        return DiagnosticGuidedBrainAdapter()
    if _is_valid_api_key(os.environ.get("RSI_LLM_API_KEY")):
        adapter = OpenAICompatibleBrainAdapter()
        logger.info(f"RSI Brain using OpenAICompatibleBrainAdapter (model={adapter._model}, base={adapter._base_url})")
        return adapter
    if _is_valid_api_key(os.environ.get("GEMINI_API_KEY")):
        custom_base = (os.environ.get("GEMINI_BASE_URL") or "").strip().rstrip("/")
        if custom_base.endswith("/openai"):
            adapter = OpenAICompatibleBrainAdapter()
            logger.info(f"RSI Brain using OpenAICompatibleBrainAdapter (model={adapter._model}, base={adapter._base_url})")
            return adapter
        g_adapter = GeminiInteractionsBrainAdapter()
        logger.info(
            f"RSI Brain using GeminiInteractionsBrainAdapter "
            f"(model={g_adapter._model}, thinking_level={g_adapter._thinking_level}, endpoint={g_adapter._endpoint})"
        )
        return g_adapter
    return DiagnosticGuidedBrainAdapter()


class DiagnosticGuidedBrainAdapter:
    """离线诊断驱动大脑：读取体检单中的痛点 Regime 与已试验指纹，自动提出网格合规假设。"""

    # 按金融逻辑整理的精选标准假设种子库（均严格落在白名单网格内，<=2 个调节器）
    SEED_LIBRARY: list[dict[str, Any]] = [
        {
            "slug": "liq_dual_60d_cap15",
            "title": "宏观双利率紧缩刹车（60日窗口）",
            "hypothesis": "政策利率代理与10Y美债60日同步急升且TNX处于高位趋势上方时，压降高倍杠杆至1.5x/2.0x以提升风险收益比",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "liquidity": {
                    "enabled": True,
                    "lookback_days": 60,
                    "tnx_sma_days": 50,
                    "tnx_hike_bps": 0.60,
                    "tnx_min_level": 3.0,
                    "policy_hike_bps": 0.50,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                }
            },
            "tags": {"TIGHTENING", "liquidity"},
        },
        {
            "slug": "val_pe90_mild_cap20",
            "title": "估值极端泡沫温和限幅（PE>=90% 封顶 2.0x）",
            "hypothesis": "仅在纳指5年滚动PE进入90%/95%极度昂贵区时适度封顶杠杆（2.0x/1.5x），控制回撤同时尽量保留牛市跟涨率",
            "expected_effect": "improve_sharpe",
            "strategy_kwargs": {
                "valuation": {
                    "enabled": True,
                    "pct_window": "5y",
                    "high_pct": 0.90,
                    "extreme_high_pct": 0.95,
                    "high_cap": 2.0,
                    "extreme_high_cap": 1.5,
                }
            },
            "tags": {"HIGH", "EXTREME_HIGH", "valuation"},
        },
        {
            "slug": "liq_plus_erp_resonance",
            "title": "紧缩×低ERP共振防线（流动性 + 股权风险溢价）",
            "hypothesis": "针对TIGHTENING_HIGH_COMPRESSED痛点：叠加双利率紧缩与极度压缩ERP（<=10%分位且TNX>=3.5%）双重刹车，避免在利率平稳牛市误伤收益",
            "expected_effect": "improve_sharpe",
            "strategy_kwargs": {
                "liquidity": {
                    "enabled": True,
                    "lookback_days": 60,
                    "tnx_sma_days": 50,
                    "tnx_hike_bps": 0.60,
                    "tnx_min_level": 3.0,
                    "policy_hike_bps": 0.50,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                },
                "erp": {
                    "enabled": True,
                    "pct_window": "5y",
                    "compressed_pct": 0.15,
                    "severe_compressed_pct": 0.10,
                    "severe_erp_floor": -0.020,
                    "require_rate_pressure": True,
                    "tnx_sma_days": 50,
                    "min_tnx_level": 3.5,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                },
            },
            "tags": {"TIGHTENING", "COMPRESSED", "HIGH", "erp"},
        },
        {
            "slug": "erp_strict_rate_35",
            "title": "高利率门槛ERP共振（TNX>=3.5% + ERP<=10%）",
            "hypothesis": "提高ERP触发的利率底线至3.5%并将严苛分位收紧至10%，只在真正的高利率杀估值期限制杠杆，兼顾高夏普与牛市收益留存",
            "expected_effect": "improve_sharpe",
            "strategy_kwargs": {
                "erp": {
                    "enabled": True,
                    "pct_window": "5y",
                    "compressed_pct": 0.15,
                    "severe_compressed_pct": 0.10,
                    "severe_erp_floor": -0.020,
                    "require_rate_pressure": True,
                    "tnx_sma_days": 50,
                    "min_tnx_level": 3.5,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                }
            },
            "tags": {"COMPRESSED", "erp"},
        },
        {
            "slug": "liq_credit_confirm_60d",
            "title": "流动性紧缩+高收益债信用确认（HYG/TLT）",
            "hypothesis": "要求信用利差代理HYG/TLT同步跌破50日均线才触发流动性刹车，过滤无信用压力的良性加息牛市",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "liquidity": {
                    "enabled": True,
                    "lookback_days": 60,
                    "tnx_sma_days": 50,
                    "tnx_hike_bps": 0.60,
                    "tnx_min_level": 3.0,
                    "policy_hike_bps": 0.50,
                    "use_credit_confirmation": True,
                    "credit_sma_days": 50,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                }
            },
            "tags": {"TIGHTENING", "liquidity"},
        },
        {
            "slug": "liq_plus_val95_guard",
            "title": "双利率紧缩 + 估值极端95%泡沫护栏",
            "hypothesis": "以双利率紧缩为主刹车，叠加PE>=95%极度泡沫温和封顶2.0x，降低极值回撤而不拖累常态牛市",
            "expected_effect": "reduce_drawdown",
            "strategy_kwargs": {
                "liquidity": {
                    "enabled": True,
                    "lookback_days": 60,
                    "tnx_sma_days": 50,
                    "tnx_hike_bps": 0.60,
                    "tnx_min_level": 3.0,
                    "policy_hike_bps": 0.50,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                },
                "valuation": {
                    "enabled": True,
                    "pct_window": "5y",
                    "high_pct": 0.90,
                    "extreme_high_pct": 0.95,
                    "high_cap": 2.5,
                    "extreme_high_cap": 2.0,
                },
            },
            "tags": {"TIGHTENING", "EXTREME_HIGH", "valuation"},
        },
        {
            "slug": "p0_fast_derisk",
            "title": "P0：不对称冷却期（减仓免冷却，慢加仓/快减仓）",
            "hypothesis": "消除加仓与减仓共用5日冷却期的对称性缺陷：保留加仓5日冷却，但目标杠杆显著下降时跳过冷却期立即减仓，防止刚加仓即遇突发破位被锁死数日",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.25,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 5,
                }
            },
            "tags": {"TIGHTENING", "execution_guard"},
        },
        {
            "slug": "p01_asym_anti_whipsaw",
            "title": "P0+P1：慢加仓防锯齿（加仓门槛0.50x/冷却10天 + 减仓免冷却）",
            "hypothesis": "在低VIX箱体震荡期提高加仓门槛至0.50x并拉长加仓冷却至10交易日，大幅减少LEAPS追高杀跌换手损耗；同时风险降仓保持0.25x灵敏阈值且免冷却",
            "expected_effect": "improve_sharpe",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.50,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 10,
                }
            },
            "tags": {"TIGHTENING", "HIGH", "execution_guard"},
        },
        {
            "slug": "p2_cond_liq_trend_crack",
            "title": "P2：条件化双利率刹车（仅在趋势现裂痕 score<=6 时限杠杆）",
            "hypothesis": "修正纯利率刹车在强增长涨债牛市中的逆势踏空：当动量满分(score=7)时暂不封顶，一旦趋势出现裂痕(score<=6)且处于双利率紧缩环境则立刻压降杠杆至1.5x/2.0x",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "liquidity": {
                    "enabled": True,
                    "lookback_days": 60,
                    "tnx_sma_days": 50,
                    "tnx_hike_bps": 0.60,
                    "tnx_min_level": 3.0,
                    "policy_hike_bps": 0.50,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                    "max_momentum_score": 6,
                }
            },
            "tags": {"TIGHTENING", "COMPRESSED", "liquidity"},
        },
        {
            "slug": "p012_asym_plus_cond_liq",
            "title": "P0+P1+P2 联合体：不对称防锯齿执行 + 条件化双利率刹车",
            "hypothesis": "执行层用慢加仓(0.50x/10d)防低VIX震荡磨损+快减仓免冷却防突发冲击，宏观层用条件化双利率紧缩(score<=6才介入)防流动性杀估值，两层互补不冲突",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.50,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 10,
                },
                "liquidity": {
                    "enabled": True,
                    "lookback_days": 60,
                    "tnx_sma_days": 50,
                    "tnx_hike_bps": 0.60,
                    "tnx_min_level": 3.0,
                    "policy_hike_bps": 0.50,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                    "max_momentum_score": 6,
                },
            },
            "tags": {"TIGHTENING", "HIGH", "COMPRESSED", "execution_guard", "liquidity"},
        },
        {
            "slug": "dgs2_fed_shadow_p0",
            "title": "债市前瞻单因子①：2Y美债政策影子(DGS2) + P0快减仓",
            "hypothesis": "用实时反应CPI/PCE/非农预期差的2年期美债(DGS2>=2.5%且60日跳升>=50bps、趋势裂痕score<=6)替代滞后的美联储决议落地，提前压降高倍杠杆至2.0x，并继承P0减仓免冷却基底",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.25,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 5,
                },
                "forward_bond": {
                    "enabled": True,
                    "lookback_days": 60,
                    "sma_days": 50,
                    "use_dgs2": True,
                    "dgs2_hike_bps": 0.50,
                    "dgs2_min_level": 2.5,
                    "min_signals_for_mild": 1,
                    "min_signals_for_severe": 2,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                    "max_momentum_score": 6,
                },
            },
            "tags": {"TIGHTENING", "forward_bond", "dgs2"},
        },
        {
            "slug": "real_rate_dfii10_p0",
            "title": "债市前瞻单因子②：10Y实际利率冲击(DFII10) + P0快减仓",
            "hypothesis": "剥离名义利率噪音，直击长久期科技股与LEAPS估值的真实杀手——10Y TIPS实际利率(DFII10>=1.0%且60日上行>=35bps、score<=6)触发2.0x封顶，在负实际利率QE牛市中完全不误伤",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.25,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 5,
                },
                "forward_bond": {
                    "enabled": True,
                    "lookback_days": 60,
                    "sma_days": 50,
                    "use_real_rate": True,
                    "real_rate_hike_bps": 0.35,
                    "real_rate_min_level": 1.0,
                    "min_signals_for_mild": 1,
                    "min_signals_for_severe": 2,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                    "max_momentum_score": 6,
                },
            },
            "tags": {"TIGHTENING", "HIGH", "forward_bond", "dfii10"},
        },
        {
            "slug": "fisher_real_bei_p0",
            "title": "债市费雪双因子：10Y实际利率(DFII10) × 盈亏平衡通胀(T10YIE) + P0",
            "hypothesis": "按费雪方程将10Y名义美债拆解为实际利率(DFII10)与通胀预期(T10YIE)：单通道升温且score<=6时温和限幅2.0x，再通胀与实际资金成本双杀共振时严厉限幅1.5x",
            "expected_effect": "improve_sharpe",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.25,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 5,
                },
                "forward_bond": {
                    "enabled": True,
                    "lookback_days": 60,
                    "sma_days": 50,
                    "use_real_rate": True,
                    "real_rate_hike_bps": 0.35,
                    "real_rate_min_level": 1.0,
                    "use_breakeven": True,
                    "breakeven_hike_bps": 0.25,
                    "breakeven_min_level": 2.3,
                    "min_signals_for_mild": 1,
                    "min_signals_for_severe": 2,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                    "max_momentum_score": 6,
                },
            },
            "tags": {"TIGHTENING", "COMPRESSED", "forward_bond", "t10yie"},
        },
        {
            "slug": "credit_oas_widen_p0",
            "title": "债市前瞻单因子③：企业信用利差/高收益债OAS走阔 + P0快减仓",
            "hypothesis": "剥离国债久期干扰，直接监测企业债信用利差(BAA10Y/高收益债OAS高于均线且60日显著走阔>=25bps、score<=6)，在真实企业融资环境恶化初期提前降杠杆至2.0x",
            "expected_effect": "reduce_drawdown",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.25,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 5,
                },
                "forward_bond": {
                    "enabled": True,
                    "lookback_days": 60,
                    "sma_days": 50,
                    "use_credit_spread": True,
                    "credit_widen_bps": 0.25,
                    "credit_min_level": 2.5,
                    "min_signals_for_mild": 1,
                    "min_signals_for_severe": 2,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                    "max_momentum_score": 6,
                },
            },
            "tags": {"TIGHTENING", "forward_bond", "credit_oas"},
        },
        {
            "slug": "bond_4ch_resonance_p0",
            "title": "债市四维前瞻共振雷达(DGS2+实际利率+通胀预期+信用OAS) + P0",
            "hypothesis": "综合2Y政策影子、10Y实际利率、10Y通胀预期与信用OAS四大债市实时前瞻信号(20日灵敏窗口+score<=6确认)：任1项报警封顶2.0x，>=2项多维共振封顶1.5x，领先FOMC决议反应",
            "expected_effect": "improve_calmar",
            "strategy_kwargs": {
                "execution_guard": {
                    "enabled": True,
                    "fast_derisk_bypass_cooldown": True,
                    "rebalance_up_threshold": 0.25,
                    "rebalance_down_threshold": 0.25,
                    "add_cooldown_days": 5,
                },
                "forward_bond": {
                    "enabled": True,
                    "lookback_days": 20,
                    "sma_days": 50,
                    "use_dgs2": True,
                    "dgs2_hike_bps": 0.40,
                    "dgs2_min_level": 2.5,
                    "use_real_rate": True,
                    "real_rate_hike_bps": 0.35,
                    "real_rate_min_level": 1.0,
                    "use_breakeven": True,
                    "breakeven_hike_bps": 0.20,
                    "breakeven_min_level": 2.3,
                    "use_credit_spread": True,
                    "credit_widen_bps": 0.25,
                    "credit_min_level": 2.5,
                    "min_signals_for_mild": 1,
                    "min_signals_for_severe": 2,
                    "mild_cap": 2.0,
                    "severe_cap": 1.5,
                    "max_momentum_score": 6,
                },
            },
            "tags": {"TIGHTENING", "HIGH", "COMPRESSED", "forward_bond"},
        },
    ]

    def propose_candidates(
        self,
        prompt: str,
        context: dict[str, Any],
        max_candidates: int = 3,
    ) -> list[dict[str, Any]]:
        tried_fingerprints: set[str] = set(context.get("tried_fingerprints") or [])
        round_num = int(context.get("round_num", 1))
        parent_id = str(context.get("parent_id", "leaps_smartrisk"))

        # 若近期试验已有通过门禁的优胜基座，默认继承最优基座
        recent_exps = context.get("recent_experiments") or []
        passed_exps = [e for e in recent_exps if e.get("status") in ("GATE_PASSED", "LOCKBOX_PASSED")]
        if passed_exps and parent_id == "leaps_smartrisk":
            best_parent = max(passed_exps, key=lambda x: x.get("calmar", 0.0))
            parent_id = str(best_parent["candidate_id"])

        # 仅从「零、本轮人工指定研究主线」段落提取聚焦关键词（避免被白名单字段名误触发）
        focus_tokens: set[str] = set()
        if prompt and "【零、本轮人工指定研究主线" in prompt:
            focus_part = prompt.split("【一、", 1)[0].lower()
            if any(k in focus_part for k in ("债券", "债市", "dgs2", "dfii10", "t10yie", "oas", "forward_bond")):
                focus_tokens.add("forward_bond")

        # 提取体检单最痛环境关键词，用于优先排序匹配痛点的假设
        pain_tokens: set[str] = set()
        for item in context.get("worst_macro_regimes") or []:
            regime = str(item.get("regime", ""))
            for tok in ("TIGHTENING", "HIGH", "EXTREME_HIGH", "COMPRESSED"):
                if tok in regime:
                    pain_tokens.add(tok)

        scored: list[tuple[int, int, int, dict[str, Any]]] = []
        for idx, seed in enumerate(self.SEED_LIBRARY):
            fp = canonical_kwargs_fingerprint(seed["strategy_kwargs"])
            if fp in tried_fingerprints:
                continue
            focus_hit = 1 if (seed["tags"] & focus_tokens) else 0
            overlap = len(seed["tags"] & pain_tokens)
            scored.append((-focus_hit, -overlap, idx, seed))

        scored.sort(key=lambda x: (x[0], x[1], x[2]))

        # 提取当前《错题本》与最痛环境作为显式参考溯源（透明展示给人类）
        playbook_headings: list[str] = list(context.get("playbook_headings") or [])
        worst_regimes = context.get("worst_macro_regimes") or []
        top_pain_label = (
            f"体检最大痛点: {worst_regimes[0]['regime']} "
            f"(胜率 {worst_regimes[0]['win_rate']:.1%}, 日均 {worst_regimes[0]['avg_daily_pnl']:,.0f})"
            if worst_regimes
            else None
        )

        proposals: list[dict[str, Any]] = []
        for _, _, _, seed in scored[:max_candidates]:
            refs: list[str] = []
            for h in playbook_headings:
                if ("利率" in h or "leaps_vixterm" in h) and ("liquidity" in seed["strategy_kwargs"] or "erp" in seed["strategy_kwargs"]):
                    refs.append(h)
                elif ("估值" in h or "牛市" in h) and ("valuation" in seed["strategy_kwargs"] or "erp" in seed["strategy_kwargs"]):
                    refs.append(h)
                elif h.startswith("Round "):
                    refs.append(h)
            if top_pain_label and (seed["tags"] & pain_tokens):
                refs.append(top_pain_label)
            if not refs and playbook_headings:
                refs = playbook_headings[:2]

            proposals.append(
                {
                    "candidate_id": f"r{round_num:02d}_{seed['slug']}",
                    "parent_id": parent_id,
                    "round_num": round_num,
                    "title": seed["title"],
                    "hypothesis": seed["hypothesis"],
                    "expected_effect": seed["expected_effect"],
                    "strategy_version": "leaps_macro_smartrisk",
                    "strategy_kwargs": seed["strategy_kwargs"],
                    "referenced_lessons": refs,
                }
            )
        return proposals

    def reflect_round(self, prompt: str, round_payload: dict[str, Any]) -> str:
        return PlaybookCurator.format_deterministic_reflection(round_payload)


def canonical_kwargs_fingerprint(strategy_kwargs: dict[str, Any]) -> str:
    """生成规范化的参数指纹，用于过滤重复试验。"""
    return json.dumps(strategy_kwargs, sort_keys=True, separators=(",", ":"))


# ============================================================
# 2. HypothesisGenerator (角色 1: 出主意的大脑)
# ============================================================


class HypothesisGenerator:
    """假设生成器：组装《错题本》+ 体检梯度 + 标准参数白名单，驱动大脑产出结构化候选。"""

    def __init__(
        self,
        memory: ExperimentMemory,
        adapter: BrainAdapter | None = None,
    ) -> None:
        self._memory = memory
        self._adapter: BrainAdapter = adapter or resolve_default_brain_adapter()

    @staticmethod
    def allowed_grid_schema() -> dict[str, Any]:
        from src.strategy.registry import get_macro_smartrisk_block_fields

        return {
            "max_active_modulators": 2,
            "available_blocks": ["liquidity", "valuation", "erp", "forward_bond", "execution_guard"],
            "block_fields": get_macro_smartrisk_block_fields(),
            "lookback_days": sorted(ALLOWED_LOOKBACK_DAYS),
            "sma_days": sorted(ALLOWED_SMA_DAYS),
            "high_percentiles": sorted(ALLOWED_HIGH_PERCENTILES),
            "low_percentiles": sorted(ALLOWED_LOW_PERCENTILES),
            "pct_windows": sorted(ALLOWED_PCT_WINDOWS),
            "caps": sorted(ALLOWED_CAPS),
            "rate_bps": sorted(ALLOWED_RATE_BPS),
            "rate_levels": sorted(ALLOWED_RATE_LEVELS),
            "erp_floors": sorted(ALLOWED_ERP_FLOORS),
            "max_momentum_scores": sorted(ALLOWED_MAX_MOMENTUM_SCORES),
            "signal_counts": sorted(ALLOWED_SIGNAL_COUNTS),
            "rebalance_thresholds": sorted(ALLOWED_REBALANCE_THRESHOLDS),
            "add_cooldown_days": sorted(ALLOWED_ADD_COOLDOWN_DAYS),
            "forward_bond_fields": {
                "enabled": True,
                "lookback_days": "in lookback_days (20|60|120)",
                "sma_days": "in sma_days (20|50|100|200)",
                "use_dgs2": "bool (2Y Treasury policy shadow DGS2)",
                "dgs2_hike_bps": "in rate_bps",
                "dgs2_min_level": "in rate_levels",
                "use_real_rate": "bool (10Y TIPS real yield DFII10)",
                "real_rate_hike_bps": "in rate_bps",
                "real_rate_min_level": "in rate_levels",
                "use_breakeven": "bool (10Y breakeven inflation T10YIE)",
                "breakeven_hike_bps": "in rate_bps",
                "breakeven_min_level": "in rate_levels",
                "use_credit_spread": "bool (corporate credit spread BAA10Y / HY OAS BAMLH0A0HYM2)",
                "credit_widen_bps": "in rate_bps",
                "credit_min_level": "in rate_levels",
                "min_signals_for_mild": "in signal_counts (1|2|3)",
                "min_signals_for_severe": "in signal_counts (1|2|3)",
                "mild_cap": "in caps",
                "severe_cap": "in caps",
                "max_momentum_score": "null or in max_momentum_scores (5|6)",
            },
        }

    def build_proposal_context(
        self,
        round_num: int,
        reference_diag: DiagnosticReport | None = None,
        parent_id: str = "leaps_smartrisk",
    ) -> dict[str, Any]:
        """构造给大脑（或外部交互式 Agent）看的完整上下文。"""
        recent = self._memory.list_experiments(limit=30)
        pending = self._memory.list_proposals(status="PENDING")
        tried_fps = [canonical_kwargs_fingerprint(r.strategy_kwargs) for r in recent] + [
            canonical_kwargs_fingerprint(p["strategy_kwargs"]) for p in pending
        ]
        playbook_text = self._memory.read_playbook()
        playbook_headings = [
            line.lstrip("# ").strip()
            for line in playbook_text.splitlines()
            if line.startswith("### ")
        ]

        return {
            "round_num": round_num,
            "parent_id": parent_id,
            "trial_count": self._memory.get_trial_count(),
            "playbook": playbook_text,
            "playbook_headings": playbook_headings,
            "allowed_grid": self.allowed_grid_schema(),
            "reference_summary": reference_diag.human_summary if reference_diag else "",
            "worst_macro_regimes": reference_diag.worst_macro_regimes if reference_diag else [],
            "recent_experiments": [
                {
                    "candidate_id": r.candidate_id,
                    "status": r.status,
                    "failed_gate": r.failed_gate,
                    "cagr": round(r.cagr, 4),
                    "max_dd": round(r.max_drawdown, 4),
                    "sharpe": round(r.sharpe, 3),
                    "calmar": round(r.calmar, 3),
                    "title": r.title,
                }
                for r in recent[:10]
            ],
            "tried_fingerprints": tried_fps,
        }

    def build_proposal_prompt(
        self,
        context: dict[str, Any],
        max_candidates: int = 3,
        focus_directive: str = "",
    ) -> str:
        """生成可直接交给大模型或 Agent 的结构化中文研究提示词。"""
        focus_sec = (
            f"【零、本轮人工指定研究主线（最高优先级）】\n{focus_directive.strip()}\n\n"
            if focus_directive.strip()
            else ""
        )
        return (
            f"请作为量化策略研究大脑，为第 {context['round_num']} 轮进化提出最多 {max_candidates} 个候选改进假设。\n\n"
            f"{focus_sec}"
            f"【一、必须遵守的防过拟合纪律与参数白名单】\n"
            f"{json.dumps(context['allowed_grid'], ensure_ascii=False, indent=2)}\n"
            f"- 严禁使用白名单之外的魔数参数；严禁同时启用超过 2 个调节器；严禁重复已试验过的参数组合。\n"
            f"- 注意：所有键名必须严格与白名单一致（例如启用债市前瞻模块用 `forward_bond`，启用执行层快减仓用 `execution_guard`）。\n\n"
            f"【二、当前基准/最优策略体检单】\n"
            f"{context['reference_summary'] or '暂无参考体检单，请围绕 leaps_smartrisk 的流动性/估值痛点提出首个假设。'}\n\n"
            f"【三、历史《错题本》与先验教训】\n"
            f"{context['playbook']}\n\n"
            f"【四、近期试验摘要】\n"
            f"{json.dumps(context['recent_experiments'], ensure_ascii=False, indent=2)}\n\n"
            f"请输出 JSON: {{\"candidates\": [{{\"candidate_id\", \"parent_id\", \"title\", \"hypothesis\", "
            f"\"expected_effect\" (reduce_drawdown|improve_sharpe|improve_calmar|improve_cagr), "
            f"\"referenced_lessons\" (引用的错题本条目标题列表), "
            f"\"strategy_kwargs\"}}]}}。"
        )

    @staticmethod
    def parse_candidates(
        raw_items: list[dict[str, Any]],
        round_num: int,
        default_parent_id: str = "leaps_smartrisk",
    ) -> list[HypothesisSpec]:
        """将原始 JSON 候选列表解析并规范化为 HypothesisSpec 列表。"""
        from src.strategy.registry import normalize_macro_smartrisk_kwargs

        specs: list[HypothesisSpec] = []
        for idx, item in enumerate(raw_items):
            merged = dict(item)
            merged.setdefault("candidate_id", f"r{round_num:02d}_cand_{idx + 1}")
            merged.setdefault("parent_id", default_parent_id)
            merged["round_num"] = round_num
            merged.setdefault("strategy_version", "leaps_macro_smartrisk")
            if isinstance(merged.get("strategy_kwargs"), dict):
                merged["strategy_kwargs"] = normalize_macro_smartrisk_kwargs(merged["strategy_kwargs"])
            specs.append(HypothesisSpec.from_dict(merged))
        return specs

    def propose(
        self,
        round_num: int,
        reference_diag: DiagnosticReport | None = None,
        parent_id: str = "leaps_smartrisk",
        max_candidates: int = 3,
    ) -> list[HypothesisSpec]:
        """自动调用配置的 BrainAdapter 生成去重后的结构化候选假设。"""
        context = self.build_proposal_context(
            round_num=round_num,
            reference_diag=reference_diag,
            parent_id=parent_id,
        )
        prompt = self.build_proposal_prompt(context, max_candidates=max_candidates)
        raw_items = self._adapter.propose_candidates(prompt, context, max_candidates=max_candidates)

        tried = set(context["tried_fingerprints"])
        specs: list[HypothesisSpec] = []
        for spec in self.parse_candidates(raw_items, round_num=round_num, default_parent_id=parent_id):
            fp = canonical_kwargs_fingerprint(spec.strategy_kwargs)
            if fp in tried:
                logger.info(f"Skipping duplicate proposal {spec.candidate_id}")
                continue
            tried.add(fp)
            specs.append(spec)
        return specs


# ============================================================
# 3. PlaybookCurator (角色 4: 错题本蒸馏管理员 / Meta-Reflection)
# ============================================================


class PlaybookCurator:
    """每轮实验结束后对比成败案例，提炼规律并追加至 `data/rsi/playbook.md`。"""

    def __init__(
        self,
        memory: ExperimentMemory,
        adapter: BrainAdapter | None = None,
    ) -> None:
        self._memory = memory
        self._adapter = adapter

    @staticmethod
    def format_deterministic_reflection(round_payload: dict[str, Any]) -> str:
        """零 API Key 也能稳定产出的结构化中文反思总结。"""
        passed = round_payload.get("passed", [])
        failed = round_payload.get("failed", [])
        lines: list[str] = []

        if passed:
            lines.append("**✅ 本轮通过三道研发门禁的有效模式：**")
            for p in passed:
                lines.append(
                    f"- `{p['candidate_id']}` ({p['title']})：CAGR `{p['cagr']:.2%}` (`{p['cagr_delta']:+.2%}`)，"
                    f"MaxDD `{p['max_dd']:.2%}` (`{p['max_dd_delta']:+.2%}`)，"
                    f"Sharpe `{p['sharpe']:.2f}` (`{p['sharpe_delta']:+.2f}`)，"
                    f"Calmar `{p['calmar']:.2f}` (`{p['calmar_delta']:+.2f}`)，"
                    f"牛市跟涨率 `{p['bull_upside_retention']:.1%}`。"
                )
        else:
            lines.append("**⚠️ 本轮无候选通过全部三道门禁**（防过拟合防线正常生效）。")

        if failed:
            lines.append("")
            lines.append("**❌ 本轮淘汰教训（避坑清单）：**")
            for f in failed:
                lines.append(
                    f"- `{f['candidate_id']}` ({f['title']}) 挂在 `{f['failed_gate']}`：{f['fail_reason']}"
                )

        pain = round_payload.get("top_remaining_pain")
        if pain:
            lines.append("")
            lines.append(
                f"**🎯 下轮定向探索建议**：当前领先策略最痛环境为 `{pain['regime']}`"
                f"（{pain['trading_days']} 天，日均盈亏 `{pain['avg_daily_pnl']:,.0f}`，胜率 `{pain['win_rate']:.1%}`），"
                "建议下一轮优先围绕该环境做温和约束或共振过滤。"
            )
        return "\n".join(lines)

    def distill_round(
        self,
        round_num: int,
        outcomes: list[tuple[HypothesisSpec, DiagnosticReport, GateReport]],
        write_to_playbook: bool = True,
    ) -> str:
        """提炼一轮进化成果并写入 `playbook.md`。"""
        passed_items: list[dict[str, Any]] = []
        failed_items: list[dict[str, Any]] = []
        best_diag: DiagnosticReport | None = None

        for spec, diag, gate in outcomes:
            entry = {
                "candidate_id": spec.candidate_id,
                "title": spec.title,
                "hypothesis": spec.hypothesis,
                "cagr": diag.cagr,
                "cagr_delta": diag.cagr_delta,
                "max_dd": diag.max_drawdown,
                "max_dd_delta": diag.max_dd_delta,
                "sharpe": diag.sharpe,
                "sharpe_delta": diag.sharpe_delta,
                "calmar": diag.calmar,
                "calmar_delta": diag.calmar_delta,
                "bull_upside_retention": diag.bull_upside_retention,
            }
            if gate.passed_all:
                passed_items.append(entry)
                if best_diag is None or diag.calmar > best_diag.calmar:
                    best_diag = diag
            else:
                failed_chk = next((c for c in gate.checks if not c.passed), None)
                entry["failed_gate"] = gate.failed_gate or "unknown"
                entry["fail_reason"] = failed_chk.reason if failed_chk else "未通过门禁"
                failed_items.append(entry)

        if best_diag is None and outcomes:
            best_diag = max((d for _, d, _ in outcomes), key=lambda x: x.calmar)

        top_pain = (
            best_diag.worst_macro_regimes[0]
            if (best_diag and best_diag.worst_macro_regimes)
            else None
        )

        payload = {
            "round_num": round_num,
            "passed": passed_items,
            "failed": failed_items,
            "top_remaining_pain": top_pain,
        }

        if self._adapter is not None:
            prompt = (
                f"以下是第 {round_num} 轮策略进化实验的成败结果，请总结 3~5 条可直接指导下一轮研究的精炼中文经验：\n"
                f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
            )
            lesson_md = self._adapter.reflect_round(prompt, payload)
        else:
            lesson_md = self.format_deterministic_reflection(payload)

        if write_to_playbook:
            self._memory.append_playbook_lesson(f"Round {round_num:02d} 反思总结", lesson_md)
        return lesson_md


# ============================================================
# 4. EvolutionOrchestrator (串联四角色的单轮进化编排器)
# ============================================================


@dataclass
class RoundOutcome:
    """单轮自主进化执行结果摘要。"""

    round_num: int
    candidates_evaluated: int
    passed_ids: list[str] = field(default_factory=list)
    failed_ids: list[str] = field(default_factory=list)
    reflection_markdown: str = ""
    outcomes: list[tuple[HypothesisSpec, DiagnosticReport, GateReport]] = field(default_factory=list)


class EvolutionOrchestrator:
    """串联 Generator → Evaluator → Gatekeeper → Memory/PlaybookCurator 的研发期进化编排器。

    安全红线：
    - 仅在 `EVOLUTION_START_DATE ~ EVOLUTION_END_DATE` 内运行，绝不自动开启保险柜 Lockbox；
    - 绝不修改任何实盘配置 (`config/trading/`)。
    """

    def __init__(
        self,
        evaluator: DiagnosticEvaluator,
        gatekeeper: AntiOverfitGatekeeper,
        memory: ExperimentMemory,
        generator: HypothesisGenerator | None = None,
        curator: PlaybookCurator | None = None,
    ) -> None:
        self._evaluator = evaluator
        self._gatekeeper = gatekeeper
        self._memory = memory
        self._generator = generator or HypothesisGenerator(memory=memory)
        self._curator = curator or PlaybookCurator(memory=memory)

    def run_round(
        self,
        round_num: int,
        candidates: list[HypothesisSpec] | None = None,
        symbol: str = "QQQ",
        start_date: date = EVOLUTION_START_DATE,
        end_date: date = EVOLUTION_END_DATE,
        max_candidates: int = 3,
        reference_diag: DiagnosticReport | None = None,
    ) -> RoundOutcome:
        """执行一轮完整的研发期进化（提出假设 → 体检 → 过三关 → 存档 → 蒸馏错题本）。"""
        self._memory.ensure_playbook_seeded()

        specs = (
            candidates
            if candidates is not None
            else self._generator.propose(
                round_num=round_num,
                reference_diag=reference_diag,
                max_candidates=max_candidates,
            )
        )

        outcomes: list[tuple[HypothesisSpec, DiagnosticReport, GateReport]] = []
        passed_ids: list[str] = []
        failed_ids: list[str] = []

        for spec in specs:
            diag = self._evaluator.evaluate(
                spec,
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
                allow_lockbox=False,
            )
            gate = self._gatekeeper.screen_candidate(
                spec,
                diag,
                primary_symbol=symbol,
                start_date=start_date,
                end_date=end_date,
            )
            self._memory.record_experiment(spec, diag, gate)
            outcomes.append((spec, diag, gate))
            if gate.passed_all:
                passed_ids.append(spec.candidate_id)
            else:
                failed_ids.append(spec.candidate_id)

        reflection = (
            self._curator.distill_round(round_num, outcomes, write_to_playbook=True)
            if outcomes
            else ""
        )

        return RoundOutcome(
            round_num=round_num,
            candidates_evaluated=len(outcomes),
            passed_ids=passed_ids,
            failed_ids=failed_ids,
            reflection_markdown=reflection,
            outcomes=outcomes,
        )
