"""GUID 거래 로그 대응 에이전트 통합 웹 서버 (FastAPI).

단일 서버(기본 127.0.0.1:8000)에서 아래 기능을 모두 제공합니다:
1. 모던 2-Pane 에이전트 웹 UI (GET /)
2. 예시 GUID 4종 제공 (GET /api/examples)
3. LangGraph 채팅 실행 — 5대 실제 MCP + HTTP API + 도식화 HTML 실시간 반환 (POST /api/chat)
4. HITL 승인 / 취소 재개 (POST /api/hitl/resume)
5. 사내 Mock 플랫폼 API 내장 (/health, /layouts/{tx_code}/{msg_type}, /wiki/search, /board/posts)
"""

from datetime import datetime, timedelta
from pathlib import Path
import time

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel

from src.agent.graph import build_guid_log_agent
from src.agent.llm import get_llm_status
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
        config = {"configurable": {"thread_id": req.thread_id}}
        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=req.message)]},
            config=config,
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)

        interrupted = "__interrupt__" in result and bool(result["__interrupt__"])
        interrupt_payload = result["__interrupt__"][0].value if interrupted else None
        reply = result["messages"][-1].content if result.get("messages") else ""
        err = result.get("error_analysis") or {}

        return {
            "reply": reply,
            "elapsed_ms": elapsed_ms,
            "guid": result.get("guid", ""),
            "is_today_guid": result.get("is_today_guid", False),
            "has_report": bool(result.get("report_html")),
            "report_html": result.get("report_html", ""),
            "has_error": bool(err.get("found")),
            "error_code": err.get("error_code"),
            "log_count": len(result.get("normalized_logs") or []),
            "hop_count": len(result.get("hop_pairs") or []),
            "interrupted": interrupted,
            "interrupt_payload": interrupt_payload,
            "board_count": len(BOARD_POSTS),
            "wiki_count": len(WIKI_DOCS),
            "llm": get_llm_status(),
        }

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
            "llm": get_llm_status(),
        }

    return app
