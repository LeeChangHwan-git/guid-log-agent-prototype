"""Anthropic Claude LLM 연동 모듈 (스트리밍 + Prompt Caching + 모델 선택).

- 로컬 `.env`의 `ANTHROPIC_API_KEY`가 설정되어 있으면 실제 Claude 모델을 비동기 호출합니다.
- 거래 컨텍스트(24건 로그 + 100개 전문 필드 + Diff + 위키)에 `cache_control: ephemeral`을 적용해
  후속 턴에서 프롬프트 캐시 히트로 속도와 비용을 크게 절감합니다.
- 후속 Q&A는 `stream_followup_with_claude`로 실시간 토큰 스트리밍(TTFT ~0.6초)을 제공합니다.
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

try:
    from langchain_anthropic import ChatAnthropic
except ImportError:  # pragma: no cover
    ChatAnthropic = None  # type: ignore[assignment,misc]

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=False)

DEFAULT_FAST_MODEL = "claude-haiku-5-5"
DEFAULT_DEEP_MODEL = "claude-sonnet-4-6"

AVAILABLE_MODELS = [
    {"id": "claude-haiku-5-5", "label": "⚡ Haiku 5.5 (빠름)"},
    {"id": "claude-sonnet-4-6", "label": "✦ Sonnet 4.6 (정밀)"},
]
ALLOWED_MODEL_IDS = {m["id"] for m in AVAILABLE_MODELS}


def get_llm_status(selected_model: str | None = None) -> dict[str, Any]:
    """현재 활성화된 LLM 상태를 반환합니다 (API 키 값은 절대 노출하지 않음)."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    has_key = bool(os.getenv("ANTHROPIC_API_KEY", "").strip()) and ChatAnthropic is not None
    env_model = os.getenv("ANTHROPIC_MODEL", DEFAULT_FAST_MODEL).strip() or DEFAULT_FAST_MODEL
    model = selected_model if (selected_model in ALLOWED_MODEL_IDS) else env_model
    return {
        "enabled": has_key,
        "provider": "Anthropic Claude" if has_key else "Mock (규칙 기반)",
        "model": model if has_key else "rule-fallback",
        "available_models": AVAILABLE_MODELS if has_key else [],
    }


def get_claude_llm(*, model: str | None = None, max_tokens: int = 900):
    """환경변수에 ANTHROPIC_API_KEY가 있으면 ChatAnthropic 인스턴스를 반환합니다.
    (Claude 5.x 호환을 위해 deprecated된 temperature 파라미터를 생략합니다.)
    """
    status = get_llm_status(model)
    if not status["enabled"] or ChatAnthropic is None:
        return None
    return ChatAnthropic(
        model=status["model"],
        max_tokens=max_tokens,
        timeout=45,
    )


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "".join(parts)
    return str(content)


def build_trace_context_for_llm(state: dict[str, Any]) -> str:
    """현재 State의 로그 타임라인·200↔100 Diff·100개 전문 필드·에러/위키 분석을 컴팩트 컨텍스트로 구성합니다."""
    logs = state.get("normalized_logs") or []
    hops = state.get("hop_pairs") or []
    err = state.get("error_analysis") or {}

    timeline = [
        f"#{i:02d} seq={l['seq_no']:03d} {l['source_system']}({l['system_role']}) "
        f"step={l['step_code']}(#{l['call_seq']}) {l['from_system']}->{l['to_system']} "
        f"tx={l['tx_code']} fmt={l['body_format']} {l['elapsed_ms']}ms err={l['error_code'] or 'OK'}"
        + (f" ({l['error_message']})" if l.get("error_message") else "")
        for i, l in enumerate(logs)
    ]

    hop_lines = []
    for h in hops:
        changed = [d for d in h.get("diffs", []) if d["status"] != "SAME"]
        if changed:
            diff_str = "; ".join(
                f"{d['field']}: 송신={d['sender']} vs 수신={d['receiver']} [{d['status']}]"
                for d in changed
            )
            hop_lines.append(f"- {h['label']} ({h['kind']}): DIFF {len(changed)}건 -> {diff_str}")
        else:
            hop_lines.append(f"- {h['label']} ({h['kind']}): 100개 필드 일치")

    # 100개 표준전문 필드 스냅샷 (최초 요청 1건 + 최종/장애 시 변경된 필드만 차분 기록 → 토큰 절감 & 캐시 효율 극대화!)
    snapshots: dict[str, dict] = {}
    if logs:
        base_body = {
            k: v for k, v in logs[0].get("parsed_body", {}).items() if not k.startswith("_")
        }
        snapshots["기준전문_100필드(CHANNEL_200)"] = base_body
        first_err_idx = err.get("first_error_idx", -1)
        target_log = logs[first_err_idx] if (isinstance(first_err_idx, int) and 0 <= first_err_idx < len(logs)) else logs[-1]
        target_body = {
            k: v for k, v in target_log.get("parsed_body", {}).items() if not k.startswith("_")
        }
        delta_from_base = {k: v for k, v in target_body.items() if base_body.get(k) != v}
        snapshots[f"최종/장애_차분필드({target_log['source_system']}_{target_log['step_code']})"] = delta_from_base

    wiki_lines = [
        f"- [{w['id']}] {w['title']} | 조치: {w['resolution']}"
        for w in (err.get("wiki_hits") or [])
    ]

    return (
        f"## 거래 기본 정보\n"
        f"- GUID: {state.get('guid', '')} / tx_key: {state.get('tx_key', '')} / 일자: {state.get('guid_date', '')}\n"
        f"- 총 스냅샷: {len(logs)}건 / 홉: {len(hops)}개\n\n"
        f"## 1. 로그 타임라인 (100/400=본요청·응답 1세트, 200/300=외부 하위호출 다중세트)\n"
        + "\n".join(timeline)
        + "\n\n## 2. 200↔100 / 400↔300 홉 Diff\n"
        + "\n".join(hop_lines)
        + "\n\n## 3. 에러 분석 & 위키 RAG\n"
        + json.dumps(
            {
                "found": err.get("found"),
                "error_server": err.get("error_server"),
                "first_error_step": err.get("first_error_step"),
                "error_code": err.get("error_code"),
                "error_message": err.get("error_message"),
                "propagation_path": err.get("propagation_path"),
                "req_diff_hops": err.get("req_diff_hops"),
            },
            ensure_ascii=False,
        )
        + ("\n### 위키 RAG\n" + "\n".join(wiki_lines) if wiki_lines else "")
        + "\n\n## 4. 표준전문 100개 필드 (기준 100필드 + 최종/장애 차분)\n"
        + json.dumps(snapshots, ensure_ascii=False, separators=(",", ":"))
    )


def _build_cached_qa_messages(state: dict[str, Any], user_message: str) -> list:
    """Anthropic Prompt Caching이 적용된 멀티턴 Q&A 메시지 목록을 생성합니다."""
    context = build_trace_context_for_llm(state)
    sys_msg = SystemMessage(
        content=[
            {
                "type": "text",
                "text": (
                    "당신은 사내 GUID 거래 로그 추적 AI 에이전트입니다.\n"
                    "규칙:\n"
                    "- 반드시 아래 [수집된 거래 데이터]에 근거해 한국어로 정확하고 간결하게 답하세요.\n"
                    "- 전문 필드 질문(계좌번호, 고객등급, FDS 점수, 수수료, timeoutMs 등)에는 정확한 필드명과 실제 값을 인용하세요.\n"
                    "- 불필요한 서론을 빼고 핵심부터 바로 답하세요. 데이터에 없는 값은 없다고 말하세요."
                ),
            },
            {
                "type": "text",
                "text": f"[수집된 거래 데이터]\n{context}",
                "cache_control": {"type": "ephemeral"},
            },
        ]
    )
    history = []
    for m in (state.get("messages") or [])[-8:]:
        if isinstance(m, HumanMessage):
            history.append(HumanMessage(content=str(m.content)))
        elif isinstance(m, AIMessage):
            history.append(AIMessage(content=str(m.content)))
    if not history or not isinstance(history[-1], HumanMessage) or history[-1].content != user_message:
        history.append(HumanMessage(content=user_message))
    return [sys_msg, *history]


async def analyze_error_with_claude(
    state: dict[str, Any],
    error_analysis: dict[str, Any],
    *,
    model: str | None = None,
) -> str | None:
    """에러 분석 서브에이전트(err_agent)용 Claude 진단 요약 생성."""
    llm = get_claude_llm(model=model or DEFAULT_FAST_MODEL, max_tokens=700)
    if llm is None or not error_analysis.get("found"):
        return None
    context = build_trace_context_for_llm({**state, "error_analysis": error_analysis})
    sys_msg = SystemMessage(
        content=[
            {
                "type": "text",
                "text": (
                    "당신은 금융권 분산 거래(MCI·EAI·계정계) 장애 로그 분석 전문가입니다. "
                    "주어진 로그, 200↔100 Diff, 위키 RAG 결과를 근거로 핵심 원인·인과관계·즉시 점검 항목을 "
                    "제목(#) 없이 한국어 불릿 3개(총 6줄 이내)로 끊김 없이 완결되게 진단하세요."
                ),
            },
            {
                "type": "text",
                "text": f"[수집된 거래 데이터]\n{context}",
                "cache_control": {"type": "ephemeral"},
            },
        ]
    )
    try:
        resp = await llm.ainvoke([sys_msg, HumanMessage(content="장애 핵심 진단을 불릿 3개로 간결하게 작성해 주세요.")])
        return _extract_text(resp.content).strip()
    except Exception:
        return None


async def answer_with_claude(
    state: dict[str, Any],
    user_message: str,
    *,
    is_initial_report: bool = False,
    model: str | None = None,
) -> str | None:
    """초기 브리핑 또는 비스트리밍 후속 Q&A를 Claude로 응답합니다."""
    llm = get_claude_llm(model=model or DEFAULT_FAST_MODEL, max_tokens=850)
    if llm is None:
        return None

    if is_initial_report:
        context = build_trace_context_for_llm(state)
        messages = [
            SystemMessage(
                content=[
                    {
                        "type": "text",
                        "text": (
                            "당신은 사내 GUID 거래 로그 추적 AI 에이전트입니다. "
                            "우측에 직사각형 흐름도와 100개 필드 인스펙터가 이미 렌더링되었습니다.\n"
                            "정상 거래 요약 브리핑을 제목(#) 없이 한국어 불릿 3~4개(5줄 이내)로 간결하게 작성하세요: "
                            "거래 결과·금액·출금/입금계좌·승인번호·총 소요시간을 포함하고, 마지막 줄에 후속 질문을 유도하세요."
                        ),
                    },
                    {
                        "type": "text",
                        "text": f"[수집된 거래 데이터]\n{context}",
                        "cache_control": {"type": "ephemeral"},
                    },
                ]
            ),
            HumanMessage(content=user_message),
        ]
    else:
        messages = _build_cached_qa_messages(state, user_message)

    try:
        resp = await llm.ainvoke(messages)
        return _extract_text(resp.content).strip()
    except Exception:
        return None


async def stream_followup_with_claude(
    state: dict[str, Any],
    user_message: str,
    *,
    model: str | None = None,
) -> AsyncIterator[str]:
    """후속 Q&A 답변을 실시간 토큰 스트리밍(SSE용)으로 생성합니다."""
    llm = get_claude_llm(model=model or DEFAULT_FAST_MODEL, max_tokens=900)
    if llm is None:
        return
    messages = _build_cached_qa_messages(state, user_message)
    async for chunk in llm.astream(messages):
        delta = _extract_text(chunk.content)
        if delta:
            yield delta


async def draft_board_post_with_claude(
    state: dict[str, Any],
    *,
    model: str | None = None,
) -> dict[str, str] | None:
    """HITL 승인 전, Claude가 질문게시판 제목·본문 초안을 작성합니다."""
    llm = get_claude_llm(model=model or DEFAULT_FAST_MODEL, max_tokens=800)
    if llm is None:
        return None

    context = build_trace_context_for_llm(state)
    sys_msg = SystemMessage(
        content=[
            {
                "type": "text",
                "text": (
                    "당신은 금융권 장애 에스컬레이션 담당자입니다. "
                    "주어진 거래 로그와 에러 분석 결과를 바탕으로 사내 질문게시판에 올릴 문의글 초안을 순수 JSON 객체 하나만 반환하세요.\n"
                    '형식: {"title": "간결한 장애 문의 제목", "body": "1) 현상 요약\\n2) 최초 발생 지점 및 200↔100 Diff\\n3) 확인/요청 사항"}'
                ),
            },
            {
                "type": "text",
                "text": f"[수집된 거래 데이터]\n{context}",
                "cache_control": {"type": "ephemeral"},
            },
        ]
    )
    try:
        resp = await llm.ainvoke([sys_msg, HumanMessage(content="질문게시판 문의글 초안 JSON을 작성해 주세요.")])
        text = _extract_text(resp.content).strip()
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict) and parsed.get("title") and parsed.get("body"):
                return {"title": str(parsed["title"]), "body": str(parsed["body"])}
    except Exception:
        pass
    return None
