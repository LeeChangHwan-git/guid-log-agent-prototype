"""GUID 거래 로그 대응 에이전트 통합 웹 서버 (FastAPI + SSE 실시간 스트리밍).

단일 서버(기본 127.0.0.1:8000)에서 아래 기능을 모두 제공합니다:
1. 모던 2-Pane 에이전트 웹 UI (GET /)
2. 예시 GUID 4종 & 모델 목록 제공 (GET /api/examples)
3. 실시간 SSE 스트리밍 채팅 (POST /api/chat/stream) — 후속 Q&A는 MCP 재조회 없이 캐시된 State로 0.6초대 실시간 토큰 스트리밍!
4. 일반 JSON 채팅 (POST /api/chat) — 테스트/외부 연동용 호환 유지
5. HITL 승인 / 취소 재개 (POST /api/hitl/resume)
6. 사내 Mock 플랫폼 API 내장 (/health, /layouts/{tx_code}/{msg_type}, /wiki/search, /board/posts)
"""

from datetime import datetime, timedelta
import json
from pathlib import Path
import time

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from pydantic import BaseModel

from src.agent.graph import GUID_PATTERN, _answer_followup_from_state, build_guid_log_agent
from src.agent.llm import get_llm_status, stream_followup_with_claude
from src.agent.observability import build_langfuse_callbacks
from src.mocks.mock_platform_api import (
    BOARD_POSTS,
    WIKI_DOCS,
    create_board_post,
    get_flat_layout,
    health,
    list_board_posts,
    search_wiki,
)

WEB_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = WEB_DIR / "index.html"
DEFAULT_PORT = 8000
BOARD_INTENT_KEYWORDS = ("게시판", "올려", "등록", "문의글")


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_web_app(port: int = DEFAULT_PORT) -> FastAPI:
    app = FastAPI(title="GUID Log Agent Web Workspace")
    api_base = f"http://127.0.0.1:{port}"
    graph = build_guid_log_agent(platform_api_base=api_base)

    # --- Mock 사내 플랫폼 API 엔드포인트 마운트 ---
    app.add_api_route("/health", health, methods=["GET"])
    app.add_api_route("/layouts/{tx_code}/{msg_type}", get_flat_layout, methods=["GET"])
    app.add_api_route("/wiki/search", search_wiki, methods=["GET"])
    app.add_api_route("/board/posts", create_board_post, methods=["POST"])
    app.add_api_route("/board/posts", list_board_posts, methods=["GET"])

    class ChatRequest(BaseModel):
        thread_id: str
        message: str
        model: str | None = None

    class HitlResumeRequest(BaseModel):
        thread_id: str
        approved: bool
        draft: dict | None = None

    @app.get("/", response_class=HTMLResponse)
    def serve_index() -> str:
        return INDEX_HTML_PATH.read_text(encoding="utf-8")

    @app.get("/api/examples")
    def get_examples() -> dict:
        today = datetime.now().strftime("%Y%m%d")
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
        return {
            "server_today": today,
            "llm": get_llm_status(),
            "examples": [
                {
                    "id": "err_today",
                    "kind": "error",
                    "badge": "장애 시나리오",
                    "title": "오늘 장애 거래 (CORE_B 타임아웃 + 200↔100 Diff)",
                    "guid": f"SYS001{today}0000000000000000001001",
                    "prompt": f"SYS001{today}0000000000000000001001 이 거래 로그 흐름이랑 에러 원인 분석해줘",
                    "desc": "MCI→CORE_A(200/300 2회)→EAI→CORE_B(ERR_9001) + EAI 200↔CORE_B 100 필드 차이 감지",
                },
                {
                    "id": "ok_today",
                    "kind": "normal",
                    "badge": "정상 시나리오",
                    "title": "오늘 정상 거래 (전 구간 24건 12홉 OK)",
                    "guid": f"SYS001{today}0000000000000000099001",
                    "prompt": f"SYS001{today}0000000000000000099001 정상 거래 흐름이랑 전문 확인해줘",
                    "desc": "CHANNEL→MCI→CORE_A(한도조회+이체)→EAI→CORE_B 전 구간 정상 완료",
                },
                {
                    "id": "err_yesterday",
                    "kind": "guard",
                    "badge": "일자 차단 테스트",
                    "title": "어제 날짜 GUID (당일 외 차단 라우터)",
                    "guid": f"SYS001{yesterday}0000000000000000001001",
                    "prompt": f"어제 거래 SYS001{yesterday}0000000000000000001001 이거 조회해줘",
                    "desc": "guid[6:14] != 서버 오늘 날짜 → MCP 호출 없이 invalid_date_node로 즉시 차단",
                },
                {
                    "id": "err_missing",
                    "kind": "guard",
                    "badge": "형식 오류 테스트",
                    "title": "GUID 누락 자연어 입력",
                    "guid": "",
                    "prompt": "방금 실패한 이체 거래 로그 분석해줘",
                    "desc": "문장에서 36자리 GUID 미검출 → 형식 안내 반환 후 즉시 종료",
                },
            ],
        }

    @app.get("/api/platform-status")
    def get_platform_status() -> dict:
        return {
            "board_count": len(BOARD_POSTS),
            "wiki_count": len(WIKI_DOCS),
            "board_posts": BOARD_POSTS,
            "wiki_docs": WIKI_DOCS,
        }

    @app.post("/api/chat")
    async def chat(req: ChatRequest) -> dict:
        t0 = time.perf_counter()
        callbacks = build_langfuse_callbacks(
            session_id=req.thread_id,
            trace_name="guid-log-agent-chat",
            tags=["guid-log-agent", req.model or "default"],
        )
        config: dict = {"configurable": {"thread_id": req.thread_id, "model": req.model}}
        if callbacks:
            config["callbacks"] = callbacks
        snap_before = await graph.aget_state(config)
        had_report_before = bool((snap_before.values or {}).get("report_html")) if snap_before else False
        prev_guid = (snap_before.values or {}).get("guid", "") if snap_before else ""

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=req.message)]},
            config=config,
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        interrupted = "__interrupt__" in result and bool(result["__interrupt__"])
        interrupt_payload = result["__interrupt__"][0].value if interrupted else None
        reply = result["messages"][-1].content if result.get("messages") else ""
        err = result.get("error_analysis") or {}
        has_report = bool(result.get("report_html"))
        report_updated = has_report and (not had_report_before or result.get("guid", "") != prev_guid)

        return {
            "reply": reply,
            "elapsed_ms": elapsed_ms,
            "guid": result.get("guid", ""),
            "is_today_guid": result.get("is_today_guid", False),
            "has_report": has_report,
            "report_updated": report_updated,
            "report_html": result.get("report_html", "") if report_updated else "",
            "has_error": bool(err.get("found")),
            "error_code": err.get("error_code"),
            "log_count": len(result.get("normalized_logs") or []),
            "hop_count": len(result.get("hop_pairs") or []),
            "interrupted": interrupted,
            "interrupt_payload": interrupt_payload,
            "board_count": len(BOARD_POSTS),
            "wiki_count": len(WIKI_DOCS),
            "llm": get_llm_status(req.model),
            "token_usage": result.get("last_token_usage") or {},
        }

    @app.post("/api/chat/stream")
    async def chat_stream(req: ChatRequest):
        """실시간 SSE 스트리밍 채팅:
        - 후속 Q&A: 저장된 State를 그대로 재사용(0 MCP 호출) + Claude 토큰 실시간 스트리밍(TTFT ~0.6초) + 도식 유지!
        - 신규 GUID / HITL: 전체 LangGraph 파이프라인 실행 + 단계 상태 전송 + 완료 시 도식 렌더링!
        """

        async def event_gen():
            t0 = time.perf_counter()
            llm_info = get_llm_status(req.model)
            callbacks = build_langfuse_callbacks(
                session_id=req.thread_id,
                trace_name="guid-log-agent-stream",
                tags=["guid-log-agent", llm_info["model"]],
            )
            config: dict = {"configurable": {"thread_id": req.thread_id, "model": req.model}}
            if callbacks:
                config["callbacks"] = callbacks
            snap = await graph.aget_state(config)
            existing = dict(snap.values) if (snap and snap.values) else {}

            has_new_guid = bool(GUID_PATTERN.search(req.message))
            wants_board = any(k in req.message for k in BOARD_INTENT_KEYWORDS)
            is_followup = bool(existing.get("normalized_logs")) and not has_new_guid and not wants_board

            # --- Fast Path: 저장된 State 기반 실시간 토큰 스트리밍 후속 Q&A (MCP 재호출 0회!) ---
            if is_followup:
                yield _sse({"type": "meta", "mode": "followup", "llm": llm_info})
                chunks: list[str] = []
                ttft_ms: int | None = None
                token_usage: dict = {}

                if llm_info["enabled"]:
                    try:
                        async for delta, usage in stream_followup_with_claude(
                            existing, req.message, model=req.model, callbacks=callbacks
                        ):
                            if delta:
                                if ttft_ms is None:
                                    ttft_ms = int((time.perf_counter() - t0) * 1000)
                                chunks.append(delta)
                                yield _sse({"type": "token", "delta": delta})
                            if usage:
                                token_usage = usage
                    except Exception:
                        chunks = []

                full_reply = "".join(chunks).strip()
                if not full_reply:
                    full_reply = _answer_followup_from_state(req.message, existing)
                    yield _sse({"type": "token", "delta": full_reply})

                # 대화 이력 + 토큰 사용량을 LangGraph Checkpointer에 누적 저장
                await graph.aupdate_state(
                    config,
                    {
                        "messages": [HumanMessage(content=req.message), AIMessage(content=full_reply)],
                        "last_token_usage": token_usage,
                    },
                )
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                err = existing.get("error_analysis") or {}
                yield _sse({
                    "type": "done",
                    "mode": "followup",
                    "reply": full_reply,
                    "elapsed_ms": elapsed_ms,
                    "ttft_ms": ttft_ms or elapsed_ms,
                    "guid": existing.get("guid", ""),
                    "is_today_guid": True,
                    "has_report": bool(existing.get("report_html")),
                    "report_updated": False,
                    "report_html": "",
                    "has_error": bool(err.get("found")),
                    "error_code": err.get("error_code"),
                    "log_count": len(existing.get("normalized_logs") or []),
                    "hop_count": len(existing.get("hop_pairs") or []),
                    "interrupted": False,
                    "interrupt_payload": None,
                    "board_count": len(BOARD_POSTS),
                    "wiki_count": len(WIKI_DOCS),
                    "llm": llm_info,
                    "token_usage": token_usage,
                })
                return

            # --- Full Pipeline Path: 신규 GUID 조회 또는 HITL 게시판 등록 ---
            yield _sse({
                "type": "meta",
                "mode": "hitl" if wants_board else "new_query",
                "llm": llm_info,
            })
            if wants_board:
                yield _sse({"type": "status", "text": "Claude가 질문게시판 문의 초안을 정리하고 있습니다..."})
            elif has_new_guid:
                yield _sse({"type": "status", "text": "5대 MCP 병렬 조회 → 100개 필드 파싱 · Diff → Claude 진단 중..."})

            prev_guid = existing.get("guid", "")
            had_report_before = bool(existing.get("report_html"))
            result = await graph.ainvoke(
                {"messages": [HumanMessage(content=req.message)]},
                config=config,
            )
            elapsed_ms = int((time.perf_counter() - t0) * 1000)

            interrupted = "__interrupt__" in result and bool(result["__interrupt__"])
            interrupt_payload = result["__interrupt__"][0].value if interrupted else None
            reply = result["messages"][-1].content if result.get("messages") else ""
            err = result.get("error_analysis") or {}
            has_report = bool(result.get("report_html"))
            report_updated = has_report and (not had_report_before or result.get("guid", "") != prev_guid)

            yield _sse({
                "type": "done",
                "mode": "hitl" if interrupted else "new_query",
                "reply": reply,
                "elapsed_ms": elapsed_ms,
                "ttft_ms": elapsed_ms,
                "guid": result.get("guid", ""),
                "is_today_guid": result.get("is_today_guid", False),
                "has_report": has_report,
                "report_updated": report_updated,
                "report_html": result.get("report_html", "") if report_updated else "",
                "has_error": bool(err.get("found")),
                "error_code": err.get("error_code"),
                "log_count": len(result.get("normalized_logs") or []),
                "hop_count": len(result.get("hop_pairs") or []),
                "interrupted": interrupted,
                "interrupt_payload": interrupt_payload,
                "board_count": len(BOARD_POSTS),
                "wiki_count": len(WIKI_DOCS),
                "llm": llm_info,
                "token_usage": result.get("last_token_usage") or {},
            })

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/hitl/resume")
    async def hitl_resume(req: HitlResumeRequest) -> dict:
        config = {"configurable": {"thread_id": req.thread_id}}
        resume_value = req.draft if (req.approved and req.draft) else {"cancelled": True}
        result = await graph.ainvoke(Command(resume=resume_value), config=config)
        reply = result["messages"][-1].content if result.get("messages") else ""
        return {
            "reply": reply,
            "board_post_result": result.get("board_post_result"),
            "board_count": len(BOARD_POSTS),
            "wiki_count": len(WIKI_DOCS),
        }

    return app
