"""원클릭 End-to-End 실행 및 검증 스크립트:
1. Mock Platform API 서버(FastAPI: 레이아웃 메타 + 위키 RAG + 질문게시판) 자동 기동
2. LangGraph 에이전트 컴파일
3. 4개 시나리오 실제 실행:
   - 시나리오 1: 어제 날짜 GUID 입력 → invalid_date_node 차단 (MCP 0회 호출)
   - 시나리오 2: 오늘 장애 거래 GUID 입력 → 4대 MCP 실제 stdio 통신 → FLAT 레이아웃 HTTP API & XML 파싱 → 100~400 복합 정렬 → 병렬 서브그래프 → 인터랙티브 HTML 생성
   - 시나리오 3: 같은 세션 후속 Q&A → 미해결 시 HITL interrupt() → 승인 재개 → 실제 질문게시판 POST 등록 & 위키 재인덱싱 확인
   - 시나리오 4: 오늘 정상 거래 GUID 입력 → 정상 거래 인터랙티브 HTML 생성
"""

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
import threading
import time

import httpx
from langchain_core.messages import HumanMessage
from langgraph.types import Command
import uvicorn

from src.agent.graph import build_guid_log_agent
from src.mocks.mock_platform_api import app as platform_app

API_HOST = "127.0.0.1"
API_PORT = 18080
API_BASE = f"http://{API_HOST}:{API_PORT}"


def start_platform_api_in_background() -> uvicorn.Server:
    config = uvicorn.Config(platform_app, host=API_HOST, port=API_PORT, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        try:
            r = httpx.get(f"{API_BASE}/health", timeout=0.5)
            if r.status_code == 200:
                return server
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("Mock Platform API server failed to start")


async def run_e2e_demo() -> None:
    print("▶ [0] Mock Platform API 서버(레이아웃/위키/게시판) 기동 중...")
    server = start_platform_api_in_background()
    print(f"  ✓ 기동 완료: {API_BASE}/health")

    try:
        out_dir = Path(__file__).resolve().parent / "output"
        graph = build_guid_log_agent(platform_api_base=API_BASE, output_dir=out_dir)

        today = datetime.now().strftime("%Y%m%d")
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")

        # ------------------------------------------------------------------
        # 시나리오 1: 어제 날짜 GUID → invalid_date_node 차단 검증
        # ------------------------------------------------------------------
        print("\n=== [시나리오 1] 어제 날짜 GUID 입력 (일자 검증 차단 테스트) ===")
        yesterday_guid = f"SYS001{yesterday}0000000000000000001001"
        res1 = await graph.ainvoke(
            {"messages": [HumanMessage(content=f"어제 거래 {yesterday_guid} 분석해줘")]},
            config={"configurable": {"thread_id": "demo-invalid-date"}},
        )
        assert res1["is_today_guid"] is False
        assert not res1.get("raw_logs"), "어제 GUID인데 MCP가 호출되면 안 됨!"
        print("  ✓ 차단 확인:", res1["messages"][-1].content)

        # ------------------------------------------------------------------
        # 시나리오 2: 오늘 장애 거래 GUID (1턴) → 실제 4대 MCP + HTTP API + HTML 생성
        # ------------------------------------------------------------------
        print("\n=== [시나리오 2] 오늘 장애 거래 GUID 입력 (실제 4대 MCP + 레이아웃 API + 위키 RAG + HTML) ===")
        err_guid = f"SYS001{today}0000000000000000001001"
        cfg_err = {"configurable": {"thread_id": "demo-error-tx"}}
        t0 = time.perf_counter()
        res2 = await graph.ainvoke(
            {"messages": [HumanMessage(content=f"{err_guid} 거래 로그 흐름이랑 에러 원인 분석해줘")]},
            config=cfg_err,
        )
        elapsed = time.perf_counter() - t0
        assert res2["is_today_guid"] is True
        assert len(res2["raw_logs"]) == 12, f"Expected 12 logs, got {len(res2['raw_logs'])}"
        assert [x["step_code"] for x in res2["logs_by_system"]["EAI"]] == [100, 200, 300, 400]
        assert res2["error_analysis"]["error_server"] == "CORE_B"
        assert res2["error_analysis"]["first_error_seq"] == 4
        assert len(res2["error_analysis"]["wiki_hits"]) >= 1
        # FLAT 파싱 검증 (레이아웃 API에서 받은 필드명 확인)
        core_b_err = res2["normalized_logs"][res2["error_analysis"]["first_error_idx"]]
        assert core_b_err["parsed_body"]["_parser"] == "flat_layout_api(TRX001/RES)"
        assert core_b_err["parsed_body"]["resultOrErrCode"] == "ERR_9001"
        print(f"  ✓ 4대 MCP + HTTP API 파이프라인 완료 ({elapsed:.2f}s)")
        print("  ✓ EAI 100~400 정렬:", [x["step_code"] for x in res2["logs_by_system"]["EAI"]])
        print("  ✓ 최초 에러(ROOT):", res2["error_analysis"]["error_server"], res2["error_analysis"]["first_error_step"])
        print("  ✓ FLAT 파싱 결과(CORE_B 400):", core_b_err["parsed_body"])
        print("  ✓ 생성된 장애 리포트 HTML:", res2["report_html_path"])

        # ------------------------------------------------------------------
        # 시나리오 3: 같은 세션 2턴 Q&A + 3턴 HITL 중단 & 승인 → 질문게시판 등록 + 위키 재인덱싱
        # ------------------------------------------------------------------
        print("\n=== [시나리오 3] 2턴 후속 Q&A → 3턴 HITL 승인 → 질문게시판 등록 & 위키 재인덱싱 ===")
        res_qna = await graph.ainvoke(
            {"messages": [HumanMessage(content="어느 서버에서 최초 에러가 났고 어떻게 전파됐어?")]},
            config=cfg_err,
        )
        print("  ✓ 2턴 Q&A:", res_qna["messages"][-1].content)

        res_hitl = await graph.ainvoke(
            {"messages": [HumanMessage(content="해결이 안 되네 질문게시판에 올려줘")]},
            config=cfg_err,
        )
        assert "__interrupt__" in res_hitl, "hitl_gate에서 interrupt 중단되어야 함!"
        draft = res_hitl["__interrupt__"][0].value["draft"]
        print("  ✓ 3턴 HITL 중단 확인! 초안 제목:", draft["title"])

        res_posted = await graph.ainvoke(Command(resume=draft), config=cfg_err)
        assert res_posted["board_post_result"]["status"] == "created"
        assert res_posted["board_post_result"]["wiki_indexed"] is True
        print("  ✓ HITL 승인 후 등록 완료:", res_posted["messages"][-1].content)

        health_after = httpx.get(f"{API_BASE}/health", timeout=2.0).json()
        print("  ✓ 사내 플랫폼 현황 (등록 후 위키 재인덱싱 확인):", health_after)

        # ------------------------------------------------------------------
        # 시나리오 4: 오늘 정상 거래 GUID (끝자리 99) → 정상 리포트 HTML 생성
        # ------------------------------------------------------------------
        print("\n=== [시나리오 4] 오늘 정상 거래 GUID 입력 (정상 리포트 HTML 생성) ===")
        normal_guid = f"SYS001{today}0000000000000000099001"
        res4 = await graph.ainvoke(
            {"messages": [HumanMessage(content=f"{normal_guid} 정상 거래 흐름 확인해줘")]},
            config={"configurable": {"thread_id": "demo-normal-tx"}},
        )
        assert res4["error_analysis"]["found"] is False
        assert len(res4["normalized_logs"]) == 12
        print("  ✓ 정상 거래 12건 스냅샷 분석 완료!")
        print("  ✓ 생성된 정상 리포트 HTML:", res4["report_html_path"])

        print("\n🎉 모든 E2E 시나리오(1~4) 100% 통과!")
    finally:
        server.should_exit = True


if __name__ == "__main__":
    asyncio.run(run_e2e_demo())
