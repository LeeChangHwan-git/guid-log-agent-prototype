"""실제 MCP 통신 + HTTP 레이아웃/위키/게시판 API를 연결한 LangGraph StateGraph 에이전트."""

from collections import defaultdict
from datetime import datetime
from pathlib import Path
import re
from typing import Literal

import httpx
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from src.agent.html_renderer import (
    build_sequence_svg,
    build_standalone_report_html,
    build_system_summary_html,
)
from src.agent.mcp_client import call_mcp_log_server
from src.agent.parsers import parse_body_to_unified_json
from src.schemas import ErrOutputState, InputState, LogAgentState, UnifiedLog, VizOutputState

GUID_PATTERN = re.compile(r"\b[A-Za-z0-9]{36}\b")
MCP_SERVERS = [
    ("mcp_channel", "CHANNEL"),
    ("mcp_interface", "EAI"),
    ("mcp_core_a", "CORE_A"),
    ("mcp_core_b", "CORE_B"),
]


def build_guid_log_agent(
    *,
    platform_api_base: str = "http://127.0.0.1:18080",
    output_dir: Path | None = None,
):
    out_dir = output_dir or (Path(__file__).resolve().parents[2] / "output")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 진입·일자 검증 라우터
    def intake_router(state: LogAgentState):
        last_text = state["messages"][-1].content if state.get("messages") else ""
        match = GUID_PATTERN.search(last_text)

        if state.get("normalized_logs") and not match:
            wants_board = any(k in last_text for k in ("게시판", "올려", "등록"))
            return {"is_today_guid": True, "validation_error": None, "need_board_post": wants_board}

        if not match:
            return {
                "guid": "",
                "tx_key": "",
                "guid_date": "",
                "is_today_guid": False,
                "validation_error": "입력 문장에서 36자리 GUID를 찾을 수 없습니다. 36자 GUID를 포함해 요청해 주세요.",
                "need_board_post": False,
            }

        guid = match.group(0)
        guid_date = guid[6:14]
        server_today = datetime.now().strftime("%Y%m%d")

        if not guid_date.isdigit() or guid_date != server_today:
            return {
                "guid": guid,
                "tx_key": guid[:33],
                "guid_date": guid_date,
                "is_today_guid": False,
                "validation_error": (
                    f"당일 거래만 조회할 수 있습니다. "
                    f"(GUID 일자[6:14]: {guid_date}, 서버 오늘 날짜: {server_today})"
                ),
                "need_board_post": False,
            }

        return {
            "guid": guid,
            "tx_key": guid[:33],
            "guid_date": guid_date,
            "is_today_guid": True,
            "validation_error": None,
            "need_board_post": False,
        }

    def route_entry(state: LogAgentState) -> Literal["invalid_date_node", "broadcast_mcp", "merge_qa"]:
        if state.get("normalized_logs") and state.get("is_today_guid"):
            return "merge_qa"
        if not state.get("is_today_guid"):
            return "invalid_date_node"
        return "broadcast_mcp"

    def invalid_date_node(state: LogAgentState):
        err_msg = state.get("validation_error") or "오늘 날짜의 GUID가 아닙니다."
        return {"messages": [AIMessage(content=f"[조회 불가] {err_msg}")]}

    def broadcast_mcp(state: LogAgentState):
        return {}

    # 2. 서버별 실제 MCP 호출 노드 팩토리 (async 병렬 실행!)
    def make_mcp_node(node_name: str, server_name: str):
        async def _fetch(state: LogAgentState):
            logs = await call_mcp_log_server(server_name, state["tx_key"])
            return {"raw_logs": logs}

        _fetch.__name__ = node_name
        return _fetch

    # 3. 결정론적 파싱(FLAT 레이아웃 HTTP API / XML / JSON) + 2단계 복합 정렬
    async def normalize_node(state: LogAgentState):
        parsed: list[UnifiedLog] = []
        for log in state["raw_logs"]:
            item = dict(log)
            item["parsed_body"] = await parse_body_to_unified_json(platform_api_base, log)
            parsed.append(item)

        grouped: dict[str, list[UnifiedLog]] = defaultdict(list)
        for item in parsed:
            grouped[item["source_system"]].append(item)
        logs_by_system = {
            srv: sorted(items, key=lambda x: (x["seq_no"], x["step_code"], x["timestamp"]))
            for srv, items in grouped.items()
        }

        def e2e_sort_key(x: UnifiedLog):
            is_res = 1 if x["step_code"] in (300, 400) else 0
            seq_order = -x["seq_no"] if is_res else x["seq_no"]
            return (is_res, seq_order, x["step_code"], x["timestamp"])

        return {
            "logs_by_system": logs_by_system,
            "normalized_logs": sorted(parsed, key=e2e_sort_key),
            "wiki_rag_hits": [],
        }

    # 4-A. 서브그래프 1: viz_agent (SVG 도식화 → 서버별 요약 HTML)
    def viz_build_diagram(state: LogAgentState):
        return {"flow_diagram_svg": build_sequence_svg(state["normalized_logs"])}

    def viz_render_html(state: LogAgentState):
        summary = build_system_summary_html(state["logs_by_system"], state["normalized_logs"])
        return {"flow_html": summary}

    viz_builder = StateGraph(LogAgentState, output_schema=VizOutputState)
    viz_builder.add_node("viz_build_diagram", viz_build_diagram)
    viz_builder.add_node("viz_render_html", viz_render_html)
    viz_builder.add_edge(START, "viz_build_diagram")
    viz_builder.add_edge("viz_build_diagram", "viz_render_html")
    viz_builder.add_edge("viz_render_html", END)
    viz_subgraph = viz_builder.compile()

    # 4-B. 서브그래프 2: err_agent (ReAct 루프: err_model ↔ err_wiki_tools 실제 HTTP 위키 RAG 검색)
    def err_model(state: LogAgentState):
        errs = [(i, l) for i, l in enumerate(state["normalized_logs"]) if l["error_code"]]
        if not errs:
            return {
                "error_analysis": {
                    "found": False,
                    "first_error_idx": -1,
                    "propagation_path": "",
                    "wiki_hits": [],
                    "wiki_rag_hint": "정상 거래 (에러 없음)",
                }
            }

        if not state.get("wiki_rag_hits"):
            return {}

        first_idx, first = errs[0]
        propagation = [f"#{i+1} {e['source_system']}({e['step_code']})" for i, e in errs]
        hints = [f"[{h['id']}] {h['title']} — {h['resolution']}" for h in state["wiki_rag_hits"]]
        return {
            "error_analysis": {
                "found": True,
                "first_error_idx": first_idx,
                "first_error_seq": first["seq_no"],
                "first_error_step": first["step_label"],
                "error_server": first["source_system"],
                "error_code": first["error_code"],
                "error_message": first["error_message"],
                "propagation_path": " → ".join(propagation),
                "wiki_hits": state["wiki_rag_hits"],
                "wiki_rag_hint": " | ".join(hints),
            }
        }

    def err_route_tools(state: LogAgentState) -> Literal["err_wiki_tools", "__end__"]:
        errs = [l for l in state["normalized_logs"] if l["error_code"]]
        if errs and not state.get("wiki_rag_hits"):
            return "err_wiki_tools"
        return END

    async def err_wiki_tools(state: LogAgentState):
        first_err = next((l for l in state["normalized_logs"] if l["error_code"]), None)
        params = {
            "error_code": first_err["error_code"] if first_err else "",
            "server": first_err["source_system"] if first_err else "",
        }
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{platform_api_base}/wiki/search", params=params)
            resp.raise_for_status()
            hits = resp.json().get("hits", [])
        return {"wiki_rag_hits": hits}

    err_builder = StateGraph(LogAgentState, output_schema=ErrOutputState)
    err_builder.add_node("err_model", err_model)
    err_builder.add_node("err_wiki_tools", err_wiki_tools)
    err_builder.add_edge(START, "err_model")
    err_builder.add_conditional_edges("err_model", err_route_tools, {"err_wiki_tools": "err_wiki_tools", END: END})
    err_builder.add_edge("err_wiki_tools", "err_model")
    err_subgraph = err_builder.compile()

    # 5. Fan-in 통합 인터랙티브 HTML 생성 & 멀티턴 Q&A
    def merge_qa(state: LogAgentState):
        err = state["error_analysis"]

        if not state.get("report_html"):
            report = build_standalone_report_html(
                guid=state["guid"],
                tx_key=state["tx_key"],
                guid_date=state["guid_date"],
                normalized_logs=state["normalized_logs"],
                flow_diagram_svg=state["flow_diagram_svg"],
                system_summary_html=state["flow_html"],
                error_analysis=err,
            )
            tag = "error" if err.get("found") else "normal"
            out_file = out_dir / f"report_{tag}_{state['tx_key'][-8:]}.html"
            out_file.write_text(report, encoding="utf-8")

            if err.get("found"):
                msg = (
                    f"GUID({state['guid']}) 총 {len(state['normalized_logs'])}건 스냅샷 분석 완료! "
                    f"최초 에러: {err['error_server']} {err['first_error_step']} ({err['error_code']}). "
                    f"인터랙티브 리포트 저장: {out_file}"
                )
            else:
                msg = (
                    f"GUID({state['guid']}) 총 {len(state['normalized_logs'])}건 스냅샷 분석 완료! "
                    f"모든 구간 정상 완료. 인터랙티브 리포트 저장: {out_file}"
                )
            return {
                "report_html": report,
                "report_html_path": str(out_file),
                "messages": [AIMessage(content=msg)],
            }

        if state.get("need_board_post"):
            return {"messages": [AIMessage(content="질문게시판에 올릴 자료 초안을 정리해 HITL 승인 단계로 넘기겠습니다.")]}

        if err.get("found"):
            reply = (
                f"[후속 Q&A] 최초 장애는 경로 {err['first_error_seq']:03d} {err['error_server']} "
                f"[{err['first_error_step']}]에서 발생했고 ({err['propagation_path']}) 순으로 전파되었습니다. "
                f"위키 힌트: {err['wiki_rag_hint']}"
            )
        else:
            reply = f"[후속 Q&A] 해당 거래({state['guid']})는 총 {len(state['normalized_logs'])}건 모두 정상 완료되었습니다."
        return {"messages": [AIMessage(content=reply)]}

    def route_after_qa(state: LogAgentState) -> Literal["hitl_gate", "__end__"]:
        return "hitl_gate" if state.get("need_board_post") else END

    # 6. HITL 승인 게이트 & 실제 HTTP 질문게시판 등록
    def hitl_gate(state: LogAgentState):
        err = state["error_analysis"]
        draft = {
            "title": f"[장애문의] {state['tx_key']} {err.get('error_server', 'SYSTEM')} {err.get('error_code', '')} 분석 요청",
            "tx_key": state["tx_key"],
            "error_summary": err,
            "selected_steps": [
                f"{l['seq_no']:03d}|{l['source_system']}|{l['step_code']}|{l['from_system']}->{l['to_system']}|{l['error_code'] or 'OK'}"
                for l in state["normalized_logs"]
            ],
        }
        approved = interrupt({"message": "질문게시판에 올릴 자료를 확인해 주세요.", "draft": draft})
        return {"board_draft": approved, "need_board_post": False}

    async def qna_board(state: LogAgentState):
        draft = state["board_draft"]
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(f"{platform_api_base}/board/posts", json=draft)
            resp.raise_for_status()
            res = resp.json()
        post = res["post"]
        return {
            "board_post_result": res,
            "messages": [
                AIMessage(
                    content=(
                        f"질문게시판 등록 완료! [{post['post_id']}] {post['title']} "
                        f"(URL: {post['url']}, 위키 자동 인덱싱: {res['wiki_indexed']})"
                    )
                )
            ],
        }

    # 7. 메인 StateGraph 조립
    builder = StateGraph(LogAgentState, input_schema=InputState)
    builder.add_node("intake_router", intake_router)
    builder.add_node("invalid_date_node", invalid_date_node)
    builder.add_node("broadcast_mcp", broadcast_mcp)
    builder.add_node("normalize_node", normalize_node)
    builder.add_node("viz_agent", viz_subgraph)
    builder.add_node("err_agent", err_subgraph)
    builder.add_node("merge_qa", merge_qa)
    builder.add_node("hitl_gate", hitl_gate)
    builder.add_node("qna_board", qna_board)

    mcp_node_names = []
    for node_name, srv_name in MCP_SERVERS:
        mcp_node_names.append(node_name)
        builder.add_node(node_name, make_mcp_node(node_name, srv_name))
        builder.add_edge("broadcast_mcp", node_name)

    builder.add_edge(START, "intake_router")
    builder.add_conditional_edges(
        "intake_router",
        route_entry,
        {
            "invalid_date_node": "invalid_date_node",
            "broadcast_mcp": "broadcast_mcp",
            "merge_qa": "merge_qa",
        },
    )
    builder.add_edge("invalid_date_node", END)
    builder.add_edge(mcp_node_names, "normalize_node")
    builder.add_edge("normalize_node", "viz_agent")
    builder.add_edge("normalize_node", "err_agent")
    builder.add_edge(["viz_agent", "err_agent"], "merge_qa")
    builder.add_conditional_edges("merge_qa", route_after_qa, {"hitl_gate": "hitl_gate", END: END})
    builder.add_edge("hitl_gate", "qna_board")
    builder.add_edge("qna_board", END)

    return builder.compile(checkpointer=MemorySaver())
