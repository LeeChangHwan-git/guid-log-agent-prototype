"""원클릭 End-to-End 실행 및 검증 스크립트 (5대 MCP: CHANNEL · MCI · CORE_A · EAI · CORE_B)."""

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

        # 시나리오 1: 어제 날짜 GUID 차단
        print("\n=== [시나리오 1] 어제 날짜 GUID 입력 (일자 검증 차단 테스트) ===")
        yesterday_guid = f"SYS001{yesterday}0000000000000000001001"
        res1 = await graph.ainvoke(
            {"messages": [HumanMessage(content=f"어제 거래 {yesterday_guid} 분석해줘")]},
            config={"configurable": {"thread_id": "demo-invalid-date"}},
        )
        assert res1["is_today_guid"] is False
        assert not res1.get("raw_logs")
        print("  ✓ 차단 확인:", res1["messages"][-1].content)

        # 시나리오 2: 오늘 장애 거래 GUID (5대 MCP: CHANNEL → MCI → CORE_A → EAI → CORE_B, 다중 200/300 포함!)
        print("\n=== [시나리오 2] 오늘 장애 거래 GUID (5대 MCP · MCI/EAI · 다중 200/300 · 200↔100 Diff · 직사각형 HTML) ===")
        err_guid = f"SYS001{today}0000000000000000001001"
        cfg_err = {"configurable": {"thread_id": "demo-error-tx"}}
        t0 = time.perf_counter()
        res2 = await graph.ainvoke(
            {"messages": [HumanMessage(content=f"{err_guid} 거래 흐름이랑 에러 원인 분석해줘")]},
            config=cfg_err,
        )
        elapsed = time.perf_counter() - t0
        assert res2["is_today_guid"] is True
        assert len(res2["raw_logs"]) == 24, f"Expected 24 logs across 5 MCPs, got {len(res2['raw_logs'])}"
        assert len(res2["hop_pairs"]) == 12, f"Expected 12 hop pairs, got {len(res2['hop_pairs'])}"
        # CORE_A는 100(1개), 200(2개), 300(2개), 400(1개) = 총 6건
        core_a_steps = [x["step_code"] for x in res2["logs_by_system"]["CORE_A"]]
        assert core_a_steps == [100, 200, 300, 200, 300, 400], f"Unexpected CORE_A steps: {core_a_steps}"
        # EAI(200) → CORE_B(100) 구간에서 200↔100 Diff 감지 확인
        diff_hops = [h for h in res2["hop_pairs"] if h["kind"] == "REQ_200_TO_100" and h["has_diff"]]
        assert any("EAI(200) → CORE_B(100)" in h["label"] for h in diff_hops)
        assert res2["error_analysis"]["error_server"] == "CORE_B"

        print(f"  ✓ 5대 MCP + HTTP API 파이프라인 완료 ({elapsed:.2f}s)")
        print("  ✓ CORE_A 내부 단계 (100·400 1세트 + 200·300 2세트):", core_a_steps)
        print("  ✓ 200↔100 필드 Diff 감지 구간:", [f"{h['label']} (차이 {h['diff_count']}건)" for h in diff_hops])
        print("  ✓ 최초 에러(ROOT):", res2["error_analysis"]["error_server"], res2["error_analysis"]["first_error_step"])
        print("  ✓ 생성된 장애 리포트 HTML:", res2["report_html_path"])

        # 시나리오 3: 2턴 후속 Q&A + 3턴 HITL 승인 등록
        print("\n=== [시나리오 3] 2턴 후속 Q&A → 3턴 HITL 승인 → 질문게시판 등록 & 위키 재인덱싱 ===")
        res_qna = await graph.ainvoke(
            {"messages": [HumanMessage(content="어느 서버에서 에러가 났고 200↔100 차이 구간은 어디야?")]},
            config=cfg_err,
        )
        print("  ✓ 2턴 Q&A:", res_qna["messages"][-1].content)

        res_hitl = await graph.ainvoke(
            {"messages": [HumanMessage(content="해결이 안 되네 질문게시판에 올려줘")]},
            config=cfg_err,
        )
        assert "__interrupt__" in res_hitl
        draft = res_hitl["__interrupt__"][0].value["draft"]
        res_posted = await graph.ainvoke(Command(resume=draft), config=cfg_err)
        assert res_posted["board_post_result"]["status"] == "created"
        print("  ✓ HITL 승인 후 등록 완료:", res_posted["messages"][-1].content)

        # 시나리오 4: 오늘 정상 거래 GUID
        print("\n=== [시나리오 4] 오늘 정상 거래 GUID 입력 (정상 리포트 HTML 생성) ===")
        normal_guid = f"SYS001{today}0000000000000000099001"
        res4 = await graph.ainvoke(
            {"messages": [HumanMessage(content=f"{normal_guid} 정상 거래 흐름 확인해줘")]},
            config={"configurable": {"thread_id": "demo-normal-tx"}},
        )
        assert res4["error_analysis"]["found"] is False
        assert len(res4["raw_logs"]) == 24
        print("  ✓ 정상 거래 24건(12홉) 분석 완료!")
        print("  ✓ 생성된 정상 리포트 HTML:", res4["report_html_path"])

        print("\n🎉 모든 E2E 시나리오(1~4) 100% 통과!")
    finally:
        server.should_exit = True


if __name__ == "__main__":
    asyncio.run(run_e2e_demo())
