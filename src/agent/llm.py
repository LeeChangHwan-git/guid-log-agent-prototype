"""Anthropic Claude LLM 연동 모듈 (2-Tier 토큰 최적화 + Prompt Caching + 스트리밍 + Langfuse Ready).

토큰 최적화 설계 핵심:
1. Tier-1 고정 캐시 컨텍스트 (SystemMessage + `cache_control: ephemeral`):
   - 24건 로그를 초압축 TSV(파이프 구분)로 직렬화 (JSON 대비 토큰 약 50% 절감)
   - 12개 홉 중 Diff가 있는 구간만 상세 나열, 나머지 일치 구간은 건수 요약
   - 100개 전문 필드 전체 대신 **핵심 16개 업무 필드**만 기본 포함 → 기본 입력 토큰 대폭 절감 & 매 턴 바이트 100% 동일해 캐시 히트 보장!
2. Tier-2 질문 기반 0-토큰 마이크로 검색 (`select_relevant_fields_for_query`):
   - 사용자가 나머지 84개 필드 중 특정 항목(예: MAC 주소, 차변계정, 원장파티션, 인증서, 한도 등)을 물으면
     `FIELD_META` 한글설명·카테고리·영문키를 0-토큰으로 매칭해 **해당 필드만** 현재 User Turn에 동적 주입!
   - 실전 100~300필드 × 수십 서버 환경에서도 토큰 폭발을 원천 차단합니다.
3. 슬라이딩 윈도우 히스토리 압축:
   - 최근 4개 메시지(2턴)만 유지하고 과거 AI 응답은 280자로 트림해 누적 토큰 증가 억제.
4. 역할별 `max_tokens` 예산 통제 & 실제 `usage_metadata` 집계 (Langfuse 즉시 연계 가능).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from src.agent.observability import extract_usage_metrics, get_langfuse_status
from src.mocks.telegram_spec import FIELD_META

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

# Tier-1에 항상 포함하는 핵심 16개 업무 필드 (나머지 84개 필드는 질문 시 Tier-2로 동적 주입)
CORE_FIELDS: tuple[str, ...] = (
    "txCode",
    "amount",
    "currency",
    "actionDetail",
    "statusFlag",
    "resultOrErrCode",
    "detailMessage",
    "approvalNo",
    "retryable",
    "channelCode",
    "custGrade",
    "withdrawAcctNo",
    "depositAcctNo",
    "feeAmount",
    "feeExemptionCd",
    "fdsScore",
    "reconcileKey",
)

# 카테고리 키워드 매핑 (질문에 카테고리가 언급되면 해당 카테고리 필드 자동 포함)
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "채널": ("채널", "단말", "ip", "mac", "앱", "ios", "세션", "지점", "화면", "취급"),
    "계좌/고객": ("계좌", "고객", "출금", "입금", "예금주", "은행", "등급", "kyc", "aml", "휴면", "cms", "메모"),
    "금액/한도": ("금액", "한도", "잔액", "수수료", "환율", "세금", "마이너스", "지급정지"),
    "인증/FDS": ("인증", "otp", "fds", "보안", "생체", "ars", "비밀번호", "pin", "암호", "서명", "이상거래"),
    "원장/회계": ("원장", "회계", "차변", "대변", "분개", "대사", "금결원", "대외", "정산", "영업일", "취소"),
    "제어/추적": ("타임아웃", "timeout", "sla", "재시도", "retry", "호스트", "파티션", "스레드", "라우팅", "예비", "filler", "압축", "동기"),
}


def get_llm_status(selected_model: str | None = None) -> dict[str, Any]:
    """현재 활성화된 LLM 및 Langfuse 상태를 반환합니다 (API 키 값은 절대 노출하지 않음)."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    has_key = bool(os.getenv("ANTHROPIC_API_KEY", "").strip()) and ChatAnthropic is not None
    env_model = os.getenv("ANTHROPIC_MODEL", DEFAULT_FAST_MODEL).strip() or DEFAULT_FAST_MODEL
    model = selected_model if (selected_model in ALLOWED_MODEL_IDS) else env_model
    return {
        "enabled": has_key,
        "provider": "Anthropic Claude" if has_key else "Mock (규칙 기반)",
        "model": model if has_key else "rule-fallback",
        "available_models": AVAILABLE_MODELS if has_key else [],
        "langfuse": get_langfuse_status(),
    }


def get_claude_llm(*, model: str | None = None, max_tokens: int = 550):
    """ChatAnthropic 인스턴스를 반환합니다 (Claude 5.x 호환을 위해 temperature 생략)."""
    status = get_llm_status(model)
    if not status["enabled"] or ChatAnthropic is None:
        return None
    return ChatAnthropic(
        model=status["model"],
        max_tokens=max_tokens,
        timeout=45,
        stream_usage=True,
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


def build_tier1_cached_context(state: dict[str, Any]) -> str:
    """[Tier-1 고정 캐시 컨텍스트] 토큰을 최소화한 TSV 타임라인 + Diff + 핵심 17필드만 압축 구성.
    매 턴 바이트가 100% 동일하므로 Anthropic Prompt Cache 히트를 극대화합니다.
    """
    logs = state.get("normalized_logs") or []
    hops = state.get("hop_pairs") or []
    err = state.get("error_analysis") or {}

    # 1. 초압축 TSV 타임라인 (헤더 1줄 + 데이터 24줄)
    tsv_lines = ["idx|seq|srv|step#call|from>to|tx|fmt|ms|err"]
    for i, l in enumerate(logs):
        tsv_lines.append(
            f"{i}|{l['seq_no']:03d}|{l['source_system']}|{l['step_code']}#{l['call_seq']}|"
            f"{l['from_system']}>{l['to_system']}|{l['tx_code']}|{l['body_format']}|"
            f"{l['elapsed_ms']}|{l['error_code'] or 'OK'}"
        )

    # 2. Diff가 있는 홉만 상세 나열 + 일치 홉 건수 요약
    diff_lines = []
    same_cnt = 0
    for h in hops:
        changed = [d for d in h.get("diffs", []) if d["status"] != "SAME"]
        if changed:
            items = ", ".join(f"{d['field']}:{d['sender']}->{d['receiver']}({d['status']})" for d in changed)
            diff_lines.append(f"- {h['label']}: {items}")
        else:
            same_cnt += 1
    hop_summary = (
        f"일치 홉 {same_cnt}/{len(hops)}개"
        + (("\n차이 감지 홉:\n" + "\n".join(diff_lines)) if diff_lines else " (전 구간 100필드 일치)")
    )

    # 3. 핵심 17개 업무 필드만 기본 추출 (초기 요청 + 최종/장애 차분)
    core_snap: dict[str, Any] = {}
    if logs:
        base_body = logs[0].get("parsed_body") or {}
        for k in CORE_FIELDS:
            if k in base_body and base_body[k] != "":
                core_snap[k] = base_body[k]
        first_err_idx = err.get("first_error_idx", -1)
        target_log = logs[first_err_idx] if (isinstance(first_err_idx, int) and 0 <= first_err_idx < len(logs)) else logs[-1]
        target_body = target_log.get("parsed_body") or {}
        final_delta = {
            k: target_body[k]
            for k in target_body
            if not k.startswith("_") and target_body[k] != base_body.get(k)
        }
    else:
        final_delta = {}

    # 4. 에러 & 위키 핵심만 압축
    if err.get("found"):
        wiki_short = "; ".join(f"[{w['id']}] {w['resolution']}" for w in (err.get("wiki_hits") or []))
        err_block = (
            f"ERR={err.get('error_code')} @ {err.get('error_server')}({err.get('first_error_step')}) "
            f"| msg={err.get('error_message')} | prop={err.get('propagation_path')}\n"
            f"WIKI={wiki_short}"
        )
    else:
        err_block = "STATUS=NORMAL (에러 없음)"

    return (
        f"GUID={state.get('guid', '')} | DATE={state.get('guid_date', '')} | LOGS={len(logs)} | HOPS={len(hops)}\n"
        f"[TIMELINE]\n" + "\n".join(tsv_lines) + "\n"
        f"[HOPS_DIFF]\n{hop_summary}\n"
        f"[ERROR_WIKI]\n{err_block}\n"
        f"[CORE_FIELDS]\n{json.dumps(core_snap, ensure_ascii=False, separators=(',', ':'))}\n"
        f"[FINAL_DELTA]\n{json.dumps(final_delta, ensure_ascii=False, separators=(',', ':'))}"
    )


def select_relevant_fields_for_query(user_query: str, state: dict[str, Any], max_fields: int = 18) -> dict[str, Any]:
    """[Tier-2 0-토큰 마이크로 검색] 사용자 질문과 관련된 나머지 84개 전문 필드만 동적 추출합니다."""
    logs = state.get("normalized_logs") or []
    if not logs:
        return {}
    q = user_query.lower()
    tokens = [t for t in re.split(r"[\s,?!./()·]+", q) if len(t) >= 2]
    if not tokens:
        return {}

    # 기준 전문(CHANNEL_200)과 최종/장애 전문 병합 (최종값 우선)
    err = state.get("error_analysis") or {}
    first_err_idx = err.get("first_error_idx", -1)
    target_log = logs[first_err_idx] if (isinstance(first_err_idx, int) and 0 <= first_err_idx < len(logs)) else logs[-1]
    merged_body = {
        **{k: v for k, v in (logs[0].get("parsed_body") or {}).items() if not k.startswith("_")},
        **{k: v for k, v in (target_log.get("parsed_body") or {}).items() if not k.startswith("_")},
    }

    matched_cats = {
        cat for cat, kws in CATEGORY_KEYWORDS.items() if any(kw in q for kw in kws)
    }
    scored: list[tuple[int, str, Any]] = []
    for k, v in merged_body.items():
        if k in CORE_FIELDS:
            continue
        meta = FIELD_META.get(k, {"category": "", "desc": ""})
        hay = f"{k} {meta['desc']} {meta['category']} {v}".lower()
        score = 0
        if k.lower() in q:
            score += 5
        for tok in tokens:
            if tok in hay:
                score += 2
        if meta["category"] in matched_cats:
            score += 1
        if score > 0:
            scored.append((score, k, v))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return {k: v for _, k, v in scored[:max_fields]}


def _build_cached_qa_messages(state: dict[str, Any], user_message: str) -> list:
    """Tier-1 고정 캐시 SystemMessage + 슬라이딩 4개 이력 + Tier-2 동적 필드 보강 UserMessage를 생성합니다."""
    tier1 = build_tier1_cached_context(state)
    sys_msg = SystemMessage(
        content=[
            {
                "type": "text",
                "text": f"[거래 핵심 데이터]\n{tier1}",
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": (
                    "당신은 사내 GUID 거래 로그 추적 AI 에이전트입니다.\n"
                    "- 반드시 제공된 데이터에 근거해 한국어로 핵심만 간결하게 답하세요.\n"
                    "- 전문 필드 질문 시 필드명과 실제 값을 정확히 인용하세요. 없는 값은 없다고 답하세요."
                ),
            },
        ]
    )

    # 슬라이딩 윈도우: 최근 4개 메시지만 유지하고 과거 AI 답변은 280자로 압축 (토큰 누적 방지!)
    history = []
    raw_msgs = state.get("messages") or []
    for m in raw_msgs[-4:]:
        if isinstance(m, HumanMessage):
            if str(m.content).strip() == user_message.strip():
                continue
            history.append(HumanMessage(content=str(m.content)[:300]))
        elif isinstance(m, AIMessage):
            txt = str(m.content)
            history.append(AIMessage(content=(txt[:280] + "...") if len(txt) > 280 else txt))

    # Tier-2: 질문에 필요한 나머지 전문 필드만 동적 주입 (System 캐시 무효화 없음!)
    extra_fields = select_relevant_fields_for_query(user_message, state)
    if extra_fields:
        user_payload = (
            f"{user_message}\n\n"
            f"[질문 관련 추가 전문 필드]\n{json.dumps(extra_fields, ensure_ascii=False, separators=(',', ':'))}"
        )
    else:
        user_payload = user_message

    return [sys_msg, *history, HumanMessage(content=user_payload)]


async def analyze_error_with_claude(
    state: dict[str, Any],
    error_analysis: dict[str, Any],
    *,
    model: str | None = None,
    callbacks: list[Any] | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """에러 분석 서브에이전트(err_agent)용 Claude 진단 요약 + 실제 토큰 사용량 반환."""
    model_id = get_llm_status(model)["model"]
    llm = get_claude_llm(model=model_id, max_tokens=420)
    if llm is None or not error_analysis.get("found"):
        return None, None
    tier1 = build_tier1_cached_context({**state, "error_analysis": error_analysis})
    sys_msg = SystemMessage(
        content=[
            {
                "type": "text",
                "text": f"[거래 핵심 데이터]\n{tier1}",
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": (
                    "당신은 금융권 분산 거래(MCI·EAI·계정계) 장애 분석 전문가입니다. "
                    "제목(#) 없이 한국어 불릿 3개(각 1~2줄)로 핵심 원인·200↔100 Diff 인과관계·즉시 점검사항을 완결되게 작성하세요."
                ),
            },
        ]
    )
    try:
        cfg = {"callbacks": callbacks} if callbacks else None
        resp = await llm.ainvoke([sys_msg, HumanMessage(content="장애 핵심 진단을 불릿 3개로 작성해 주세요.")], config=cfg)
        usage = extract_usage_metrics(getattr(resp, "usage_metadata", None), model_id)
        return _extract_text(resp.content).strip(), usage
    except Exception:
        return None, None


async def answer_with_claude(
    state: dict[str, Any],
    user_message: str,
    *,
    is_initial_report: bool = False,
    model: str | None = None,
    callbacks: list[Any] | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """초기 브리핑 또는 비스트리밍 후속 Q&A를 Claude로 응답하고 토큰 사용량을 함께 반환합니다."""
    model_id = get_llm_status(model)["model"]
    llm = get_claude_llm(model=model_id, max_tokens=360 if is_initial_report else 550)
    if llm is None:
        return None, None

    if is_initial_report:
        tier1 = build_tier1_cached_context(state)
        messages = [
            SystemMessage(
                content=[
                    {
                        "type": "text",
                        "text": f"[거래 핵심 데이터]\n{tier1}",
                        "cache_control": {"type": "ephemeral"},
                    },
                    {
                        "type": "text",
                        "text": (
                            "당신은 사내 GUID 거래 로그 추적 AI 에이전트입니다. "
                            "제목(#) 없이 한국어 불릿 3개(4줄 이내)로 정상 거래 요약(금액·출금/입금계좌·승인번호·소요시간)을 작성하세요."
                        ),
                    },
                ]
            ),
            HumanMessage(content=user_message),
        ]
    else:
        messages = _build_cached_qa_messages(state, user_message)

    try:
        cfg = {"callbacks": callbacks} if callbacks else None
        resp = await llm.ainvoke(messages, config=cfg)
        usage = extract_usage_metrics(getattr(resp, "usage_metadata", None), model_id)
        return _extract_text(resp.content).strip(), usage
    except Exception:
        return None, None


async def stream_followup_with_claude(
    state: dict[str, Any],
    user_message: str,
    *,
    model: str | None = None,
    callbacks: list[Any] | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any] | None]]:
    """후속 Q&A 답변을 실시간 토큰 스트리밍하고 마지막에 실제 usage_metadata를 함께 yield합니다.
    Yields: (delta_text, usage_dict_or_none)
    """
    model_id = get_llm_status(model)["model"]
    llm = get_claude_llm(model=model_id, max_tokens=550)
    if llm is None:
        return
    messages = _build_cached_qa_messages(state, user_message)
    cfg = {"callbacks": callbacks} if callbacks else None
    final_usage: dict[str, Any] | None = None
    async for chunk in llm.astream(messages, config=cfg):
        delta = _extract_text(chunk.content)
        if delta:
            yield delta, None
        u = getattr(chunk, "usage_metadata", None)
        if u:
            final_usage = extract_usage_metrics(u, model_id)
    if final_usage:
        yield "", final_usage


async def draft_board_post_with_claude(
    state: dict[str, Any],
    *,
    model: str | None = None,
    callbacks: list[Any] | None = None,
) -> tuple[dict[str, str] | None, dict[str, Any] | None]:
    """HITL 승인 전, Claude가 질문게시판 제목·본문 초안을 작성합니다."""
    model_id = get_llm_status(model)["model"]
    llm = get_claude_llm(model=model_id, max_tokens=450)
    if llm is None:
        return None, None

    tier1 = build_tier1_cached_context(state)
    sys_msg = SystemMessage(
        content=[
            {
                "type": "text",
                "text": f"[거래 핵심 데이터]\n{tier1}",
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": (
                    "당신은 금융권 장애 에스컬레이션 담당자입니다. "
                    "사내 질문게시판 문의글 초안을 순수 JSON 객체 하나만 반환하세요.\n"
                    '형식: {"title": "간결한 장애 문의 제목", "body": "1) 현상 요약\\n2) 최초 발생 및 200↔100 Diff\\n3) 요청 사항"}'
                ),
            },
        ]
    )
    try:
        cfg = {"callbacks": callbacks} if callbacks else None
        resp = await llm.ainvoke([sys_msg, HumanMessage(content="질문게시판 초안 JSON을 작성해 주세요.")], config=cfg)
        usage = extract_usage_metrics(getattr(resp, "usage_metadata", None), model_id)
        text = _extract_text(resp.content).strip()
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict) and parsed.get("title") and parsed.get("body"):
                return {"title": str(parsed["title"]), "body": str(parsed["body"])}, usage
    except Exception:
        pass
    return None, None
