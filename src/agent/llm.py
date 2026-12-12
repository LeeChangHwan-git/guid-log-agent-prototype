"""Anthropic Claude LLM 연동 모듈 (LangChain ChatAnthropic).

- 로컬 `.env`의 `ANTHROPIC_API_KEY`가 설정되어 있으면 실제 Claude 모델을 비동기 호출합니다.
- 키가 없거나 오프라인 환경이면 None을 반환하여 규칙 기반 Mock 모드로 안전하게 폴백합니다.
- 100개 표준전문 필드 + 24건 로그 타임라인 + 200↔100 Diff + 위키 RAG 결과를 컴팩트한 구조화 컨텍스트로 전달합니다.
"""

from __future__ import annotations

import json
import os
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

DEFAULT_MODEL = "claude-sonnet-4-6"


def get_llm_status() -> dict[str, Any]:
    """현재 활성화된 LLM 상태를 반환합니다 (API 키 값은 절대 노출하지 않음)."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    has_key = bool(os.getenv("ANTHROPIC_API_KEY", "").strip()) and ChatAnthropic is not None
    model = os.getenv("ANTHROPIC_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    return {
        "enabled": has_key,
        "provider": "Anthropic Claude" if has_key else "Mock (규칙 기반)",
        "model": model if has_key else "rule-fallback",
    }


def get_claude_llm(*, temperature: float = 0.1, max_tokens: int = 1024):
    """환경변수에 ANTHROPIC_API_KEY가 있으면 ChatAnthropic 인스턴스를 반환합니다."""
    status = get_llm_status()
    if not status["enabled"] or ChatAnthropic is None:
        return None
    return ChatAnthropic(
        model=status["model"],
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=30,
    )


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return "\n".join(p for p in parts if p).strip()
    return str(content).strip()


def build_trace_context_for_llm(state: dict[str, Any]) -> str:
    """현재 State의 로그 타임라인·200↔100 Diff·100개 전문 필드·에러/위키 분석을 Claude용 컨텍스트로 요약합니다."""
    logs = state.get("normalized_logs") or []
    hops = state.get("hop_pairs") or []
    err = state.get("error_analysis") or {}

    # 1. 전체 24건 타임라인 요약
    timeline = [
        f"#{i:02d} seq={l['seq_no']:03d} {l['source_system']}({l['system_role']}) "
        f"step={l['step_code']}(call#{l['call_seq']}) {l['from_system']}->{l['to_system']} "
        f"tx={l['tx_code']} fmt={l['body_format']} {l['elapsed_ms']}ms err={l['error_code'] or 'OK'}"
        + (f" ({l['error_message']})" if l.get("error_message") else "")
        for i, l in enumerate(logs)
    ]

    # 2. 홉 및 Diff 요약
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

    # 3. 대표 100개 표준전문 필드 스냅샷 (최초 요청 + 장애 시 ROOT 노드 및 Diff 송수신 노드)
    snapshots: dict[str, dict] = {}
    if logs:
        snapshots["최초요청_CHANNEL_200"] = {
            k: v for k, v in logs[0].get("parsed_body", {}).items() if not k.startswith("_")
        }
    first_err_idx = err.get("first_error_idx", -1)
    if isinstance(first_err_idx, int) and 0 <= first_err_idx < len(logs):
        root_log = logs[first_err_idx]
        snapshots[f"최초장애_{root_log['source_system']}_{root_log['step_code']}"] = {
            k: v for k, v in root_log.get("parsed_body", {}).items() if not k.startswith("_")
        }
    elif logs:
        last_log = logs[-1]
        snapshots[f"최종응답_{last_log['source_system']}_{last_log['step_code']}"] = {
            k: v for k, v in last_log.get("parsed_body", {}).items() if not k.startswith("_")
        }

    # 4. 에러 분석 & 위키 RAG
    wiki_lines = [
        f"- [{w['id']}] {w['title']} | 요약: {w['summary']} | 조치: {w['resolution']}"
        for w in (err.get("wiki_hits") or [])
    ]

    return (
        f"## 거래 기본 정보\n"
        f"- GUID: {state.get('guid', '')}\n"
        f"- tx_key(33자): {state.get('tx_key', '')}\n"
        f"- 거래일자: {state.get('guid_date', '')}\n"
        f"- 총 스냅샷: {len(logs)}건 / 총 홉: {len(hops)}개\n\n"
        f"## 1. 전체 로그 타임라인 (100/400=본요청·응답 1세트, 200/300=외부 하위호출 다중세트)\n"
        + "\n".join(timeline)
        + "\n\n## 2. 200↔100 / 400↔300 송수신 홉 Diff 분석\n"
        + "\n".join(hop_lines)
        + "\n\n## 3. 에러 분석 & 위키 RAG 결과\n"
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
        + ("\n### 위키 RAG 검색 결과\n" + "\n".join(wiki_lines) if wiki_lines else "")
        + "\n\n## 4. 표준전문 100개 필드 스냅샷 (JSON)\n"
        + json.dumps(snapshots, ensure_ascii=False)
    )


async def analyze_error_with_claude(state: dict[str, Any], error_analysis: dict[str, Any]) -> str | None:
    """에러 분석 서브에이전트(err_agent)용 Claude 진단 요약 생성."""
    llm = get_claude_llm(temperature=0.1, max_tokens=900)
    if llm is None or not error_analysis.get("found"):
        return None
    context = build_trace_context_for_llm({**state, "error_analysis": error_analysis})
    sys_prompt = (
        "당신은 금융권 분산 거래(MCI·EAI·계정계) 장애 로그 분석 전문가입니다. "
        "주어진 24건 로그, 200↔100 Diff, 위키 RAG 결과를 근거로 핵심 원인·인과관계·즉시 점검 항목을 "
        "제목(#) 없이 한국어 불릿 3개(총 6줄 이내)로 끊김 없이 완결되게 진단하세요. 데이터에 없는 사실은 추측하지 마세요."
    )
    try:
        resp = await llm.ainvoke([
            SystemMessage(content=sys_prompt),
            HumanMessage(content=f"아래 거래 트레이스를 분석해 장애 핵심 진단을 작성해 주세요.\n\n{context}"),
        ])
        return _extract_text(resp.content)
    except Exception:
        return None


async def answer_with_claude(
    state: dict[str, Any],
    user_message: str,
    *,
    is_initial_report: bool = False,
) -> str | None:
    """초기 분석 브리핑 또는 후속 다중 턴 Q&A를 실제 Claude로 응답합니다."""
    llm = get_claude_llm(temperature=0.15, max_tokens=900)
    if llm is None:
        return None

    context = build_trace_context_for_llm(state)
    if is_initial_report:
        sys_prompt = (
            "당신은 사내 GUID 거래 로그 추적 AI 에이전트입니다. "
            "우측 화면에는 이미 직사각형 흐름도(CHANNEL→MCI→CORE_A→EAI→CORE_B)와 100개 필드 인스펙터가 렌더링되어 있습니다.\n"
            "사용자에게 첫 분석 브리핑을 한국어로 간결하게(6줄 이내, 불릿과 굵은 글씨 활용) 제공하세요:\n"
            "1) 거래 결과(정상 또는 장애코드·최초 발생 서버/단계)\n"
            "2) 장애 시: 200↔100 Diff 핵심 차이점과 원인 요약 + 위키 조치 핵심 1~2가지\n"
            "3) 정상 시: 주요 거래 정보(금액·출금/입금계좌·승인번호·총 소요시간)\n"
            "4) 마지막 1줄: 우측 도식에서 박스/DIFF! 클릭 또는 후속 질문 유도\n"
            "절대 장황하게 쓰지 말고 데이터에 근거한 정확한 값만 말하세요."
        )
        messages = [
            SystemMessage(content=sys_prompt),
            HumanMessage(content=f"[사용자 요청]\n{user_message}\n\n[수집된 거래 데이터]\n{context}"),
        ]
    else:
        sys_prompt = (
            "당신은 사내 GUID 거래 로그 추적 AI 에이전트입니다. "
            "아래 [수집된 거래 데이터]에는 5대 서버(CHANNEL/MCI/CORE_A/EAI/CORE_B)의 24건 로그, "
            "100개 표준전문 필드, 200↔100 Diff, 위키 RAG 검색 결과가 모두 들어 있습니다.\n"
            "규칙:\n"
            "- 반드시 제공된 데이터에 근거해 한국어로 정확하고 간결하게 답하세요.\n"
            "- 전문 필드 질문(예: 계좌번호, 고객등급, FDS 점수, 수수료, timeoutMs 등)에는 정확한 필드명과 실제 값을 인용하세요.\n"
            "- 고객 안내 문구 작성, 재처리 가능 여부 판단, 원인 심층 설명 등 어떤 자유 질문에도 실무 금융 개발자/운영자 눈높이로 답하세요.\n"
            "- 데이터에 없는 값은 없다고 명확히 말하고 추측하지 마세요.\n\n"
            f"[수집된 거래 데이터]\n{context}"
        )
        # 최근 대화 이력(최대 8개 메시지)을 전달해 자연스러운 멀티턴 대화 유지
        history = []
        raw_msgs = state.get("messages") or []
        for m in raw_msgs[-8:]:
            if isinstance(m, HumanMessage):
                history.append(HumanMessage(content=str(m.content)))
            elif isinstance(m, AIMessage):
                history.append(AIMessage(content=str(m.content)))
        if not history or not isinstance(history[-1], HumanMessage):
            history.append(HumanMessage(content=user_message))
        messages = [SystemMessage(content=sys_prompt), *history]

    try:
        resp = await llm.ainvoke(messages)
        return _extract_text(resp.content)
    except Exception:
        return None


async def draft_board_post_with_claude(state: dict[str, Any]) -> dict[str, str] | None:
    """HITL 승인 전, Claude가 현재 거래 로그와 대화 맥락을 바탕으로 질문게시판 제목·본문 초안을 작성합니다."""
    llm = get_claude_llm(temperature=0.1, max_tokens=900)
    if llm is None:
        return None

    context = build_trace_context_for_llm(state)
    sys_prompt = (
        "당신은 금융권 장애 에스컬레이션 담당자입니다. "
        "주어진 거래 로그와 에러 분석 결과를 바탕으로 사내 질문게시판에 올릴 문의글 초안을 순수 JSON 객체 하나만 반환하세요.\n"
        '형식: {"title": "간결한 장애 문의 제목", "body": "1) 현상 요약\\n2) 최초 발생 지점 및 200↔100 Diff\\n3) 확인/요청 사항"}'
    )
    try:
        resp = await llm.ainvoke([
            SystemMessage(content=sys_prompt),
            HumanMessage(content=context),
        ])
        text = _extract_text(resp.content)
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict) and parsed.get("title") and parsed.get("body"):
                return {"title": str(parsed["title"]), "body": str(parsed["body"])}
    except Exception:
        pass
    return None
