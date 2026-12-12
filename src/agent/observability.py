"""Langfuse 연동 대비 관측(Observability) & 토큰 사용량 집계 모듈.

- `.env`에 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`가 설정되어 있고 `langfuse` 패키지가 설치되어 있으면
  LangGraph `RunnableConfig(callbacks=[...])`에 Langfuse CallbackHandler를 자동 부착합니다.
- Langfuse 미설정 상태에서도 Anthropic 응답의 실제 `usage_metadata`
  (`input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`)를
  정확히 파싱해 UI와 API 응답에 실시간 노출합니다.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=False)

# 참고 단가 (USD / 1M tokens, 캐시 히트 90% 할인 반영)
MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {"in": 1.0, "out": 5.0, "cache_read": 0.10, "cache_write": 1.25},
    "claude-sonnet-4-6": {"in": 3.0, "out": 15.0, "cache_read": 0.30, "cache_write": 3.75},
}


def get_langfuse_status() -> dict[str, Any]:
    """Langfuse 활성화 여부를 반환합니다 (키 값은 노출하지 않음)."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    has_keys = bool(
        os.getenv("LANGFUSE_PUBLIC_KEY", "").strip()
        and os.getenv("LANGFUSE_SECRET_KEY", "").strip()
    )
    installed = False
    if has_keys:
        try:
            import langfuse  # noqa: F401
            installed = True
        except ImportError:
            installed = False
    return {
        "enabled": has_keys and installed,
        "host": os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"),
        "reason": "active" if (has_keys and installed) else ("keys_missing" if not has_keys else "pkg_missing"),
    }


def build_langfuse_callbacks(
    *,
    session_id: str,
    trace_name: str = "guid-log-agent",
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> list[Any]:
    """Langfuse가 설정된 경우 LangChain/LangGraph용 CallbackHandler 목록을 반환합니다."""
    if not get_langfuse_status()["enabled"]:
        return []
    try:
        from langfuse.langchain import CallbackHandler  # Langfuse v3+
        return [CallbackHandler()]
    except ImportError:
        try:
            from langfuse.callback import CallbackHandler  # Langfuse v2
            return [
                CallbackHandler(
                    session_id=session_id,
                    trace_name=trace_name,
                    tags=tags or ["guid-log-agent"],
                    metadata=metadata or {},
                )
            ]
        except Exception:
            return []


def extract_usage_metrics(usage_meta: dict[str, Any] | None, model: str = "claude-haiku-5-5") -> dict[str, Any]:
    """LangChain AIMessage / AIMessageChunk의 usage_metadata에서 토큰·캐시 히트·추정 비용을 추출합니다."""
    if not usage_meta:
        return {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "total_tokens": 0,
            "cache_hit_ratio": 0.0,
            "est_cost_usd": 0.0,
        }

    in_tok = int(usage_meta.get("input_tokens") or 0)
    out_tok = int(usage_meta.get("output_tokens") or 0)
    details = usage_meta.get("input_token_details") or {}
    cache_read = int(details.get("cache_read") or usage_meta.get("cache_read_input_tokens") or 0)
    cache_write = int(details.get("cache_creation") or usage_meta.get("cache_creation_input_tokens") or 0)
    # Anthropic은 input_tokens에 cache_read/write가 별도 또는 포함될 수 있으므로 총 입력 기준 계산
    effective_in = max(in_tok, cache_read + cache_write)
    fresh_in = max(in_tok - cache_read - cache_write, 0)
    ratio = round((cache_read / effective_in) * 100, 1) if effective_in > 0 else 0.0

    price = MODEL_PRICING_PER_1M.get(model, MODEL_PRICING_PER_1M["claude-haiku-5-5"])
    cost = (
        fresh_in * price["in"]
        + cache_read * price["cache_read"]
        + cache_write * price["cache_write"]
        + out_tok * price["out"]
    ) / 1_000_000

    return {
        "input_tokens": effective_in,
        "output_tokens": out_tok,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "total_tokens": effective_in + out_tok,
        "cache_hit_ratio": ratio,
        "est_cost_usd": round(cost, 6),
    }


def merge_usage_metrics(a: dict[str, Any] | None, b: dict[str, Any] | None, model: str = "claude-haiku-5-5") -> dict[str, Any]:
    """여러 LLM 호출의 토큰 메트릭을 합산합니다."""
    if not a:
        return b or extract_usage_metrics(None, model)
    if not b:
        return a
    in_tok = a["input_tokens"] + b["input_tokens"]
    out_tok = a["output_tokens"] + b["output_tokens"]
    cr = a["cache_read_tokens"] + b["cache_read_tokens"]
    cw = a["cache_write_tokens"] + b["cache_write_tokens"]
    ratio = round((cr / in_tok) * 100, 1) if in_tok > 0 else 0.0
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_read_tokens": cr,
        "cache_write_tokens": cw,
        "total_tokens": in_tok + out_tok,
        "cache_hit_ratio": ratio,
        "est_cost_usd": round(a["est_cost_usd"] + b["est_cost_usd"], 6),
    }
