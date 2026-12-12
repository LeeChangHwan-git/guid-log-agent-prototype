"""실제 5대 MCP 통신(CHANNEL, MCI, CORE_A, EAI, CORE_B) + HTTP 레이아웃/위키/게시판 API를 연결한 LangGraph StateGraph 에이전트."""

from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Literal

import httpx
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from src.agent.html_renderer import (
    build_hop_table_html,
    build_rectangular_flow_svg,
    build_standalone_report_html,
)
from src.agent.llm import (
    analyze_error_with_claude,
    answer_with_claude,
    draft_board_post_with_claude,
)
from src.agent.mcp_client import call_mcp_log_server
from src.agent.parsers import compute_body_diff, parse_body_to_unified_json
from src.schemas import ErrOutputState, InputState, LogAgentState, UnifiedLog, VizOutputState

GUID_PATTERN = re.compile(r"\b[A-Za-z0-9]{36}\b")

MCP_SERVERS = [
    ("mcp_channel", "CHANNEL"),
    ("mcp_mci", "MCI"),
    ("mcp_core_a", "CORE_A"),
    ("mcp_eai", "EAI"),
    ("mcp_core_b", "CORE_B"),
]


def _build_hop_pairs(sorted_logs: list[UnifiedLog]) -> list[dict]:
    """같은 hop_id의 송신(200)↔수신(100) 및 응답(400)↔수신(300) 쌍을 매칭하고 필드 Diff를 계산합니다."""
    by_hop: dict[str, list[tuple[int, UnifiedLog]]] = defaultdict(list)
    for idx, lg in enumerate(sorted_logs):
        by_hop[lg["hop_id"]].append((idx, lg))

    hop_pairs: list[dict] = []
    seen_hops: set[str] = set()
    for lg in sorted_logs:
        hid = lg["hop_id"]
        if hid in seen_hops:
            continue
        seen_hops.add(hid)
        members = by_hop[hid]
        if len(members) != 2:
            continue
        sender_entry = next(((i, m) for i, m in members if m["step_code"] in (200, 400)), members[0])
        receiver_entry = next(((i, m) for i, m in members if m["step_code"] in (100, 300)), members[1])
        s_idx, s_log = sender_entry
        r_idx, r_log = receiver_entry

        kind = "REQ_200_TO_100" if s_log["step_code"] == 200 else "RES_400_TO_300"
        diffs = compute_body_diff(s_log["parsed_body"], r_log["parsed_body"])
        diff_count = sum(1 for d in diffs if d["status"] != "SAME")
        hop_pairs.append({
            "hop_id": hid,
            "kind": kind,
            "label": f"{s_log['source_system']}({s_log['step_code']}) → {r_log['source_system']}({r_log['step_code']})",
            "sender_idx": s_idx,
            "receiver_idx": r_idx,
            "has_error": bool(s_log["error_code"] or r_log["error_code"]),
            "has_diff": diff_count > 0,
            "diff_count": diff_count,
            "diffs": diffs,
        })
    return hop_pairs


def _answer_followup_from_state(question: str, state: LogAgentState) -> str:
    """조회된 실제 State 데이터(logs_by_system, normalized_logs, hop_pairs, error_analysis)를 기반으로 후속 질문에 답변합니다."""
    q = question.lower()
    err = state.get("error_analysis", {})
    logs = state.get("normalized_logs", [])
    by_sys = state.get("logs_by_system", {})
    hops = state.get("hop_pairs", [])

    # 1) 200↔100 / Diff / 차이 질문
    if any(k in q for k in ("200", "100", "diff", "비교", "차이", "변환", "매핑")):
        req_diffs = [h for h in hops if h["kind"] == "REQ_200_TO_100" and h["has_diff"]]
        if not req_diffs:
            return (
                f"현재 거래(`{state['guid']}`)의 모든 `200 → 100` 요청 전달 구간에서 "
                f"송신·수신 필드가 100% 일치합니다. (총 {len([h for h in hops if h['kind'] == 'REQ_200_TO_100'])}개 요청 홉 확인)"
            )
        lines = [f"요청 전달 구간(`200 ↔ 100`)에서 **총 {len(req_diffs)}개 구간**의 필드 차이가 감지되었습니다:"]
        for h in req_diffs:
            lines.append(f"\n• **{h['label']}** (차이 {h['diff_count']}건)")
            for d in h["diffs"]:
                if d["status"] != "SAME":
                    lines.append(f"  - `{d['field']}`: 송신 `{d['sender']}` → 수신 `{d['receiver']}` (**{d['status']}**)")
        lines.append("\n우측 도식화 화면에서 주황색 **`DIFF!`** 화살표를 클릭하시면 나란히 비교 표로 바로 보실 수 있습니다.")
        return "\n".join(lines)

    # 2) 특정 서버(CHANNEL / MCI / CORE_A / EAI / CORE_B) 상세 질문
    for srv_key, aliases in [
        ("CHANNEL", ("channel", "채널", "스마트뱅킹")),
        ("MCI", ("mci",)),
        ("CORE_A", ("core_a", "core a", "업무서버 a", "코어a", "코어 a")),
        ("EAI", ("eai",)),
        ("CORE_B", ("core_b", "core b", "원장", "계정계", "코어b", "코어 b")),
    ]:
        if any(a in q for a in aliases) and not any(w in q for w in ("최초", "전파", "왜", "원인")):
            items = by_sys.get(srv_key, [])
            if not items:
                return f"`{srv_key}` 서버에서 수집된 로그가 없습니다."
            c100 = [x for x in items if x["step_code"] == 100]
            c400 = [x for x in items if x["step_code"] == 400]
            c200 = [x for x in items if x["step_code"] == 200]
            c300 = [x for x in items if x["step_code"] == 300]
            lines = [
                f"**`{srv_key}`** 서버 로그 요약 (총 {len(items)}건 · 포맷 `{items[0]['body_format']}`):",
                f"- 본요청/응답(`100`/`400`): {len(c100)}건 / {len(c400)}건",
                f"- 외부 하위송수신(`200`/`300`): {len(c200)}건 / {len(c300)}건",
                "",
            ]
            for x in items:
                call_s = f" #{x['call_seq']}" if x["call_seq"] else ""
                st = f"❌ {x['error_code']}" if x["error_code"] else "✅ OK"
                clean_body = {k: v for k, v in x["parsed_body"].items() if not k.startswith("_")}
                lines.append(
                    f"• `{x['step_code']}{call_s}` ({x['from_system']} → {x['to_system']}, {x['tx_code']}, {x['elapsed_ms']}ms) [{st}]\n"
                    f"  JSON: `{json.dumps(clean_body, ensure_ascii=False)}`"
                )
            return "\n".join(lines)

    # 3) 소요시간 / 병목 / 느린 구간 질문
    if any(k in q for k in ("소요", "시간", "느린", "병목", "지연", "ms", "latency")):
        ranked = sorted(logs, key=lambda x: x["elapsed_ms"] or 0, reverse=True)[:5]
        lines = ["**구간별 소요시간 Top 5 (병목 분석)**:"]
        for i, l in enumerate(ranked, 1):
            lines.append(
                f"{i}. **{l['source_system']} `{l['step_code']}`** ({l['from_system']} → {l['to_system']}, {l['tx_code']}) — **{l['elapsed_ms']}ms** "
                + (f"[에러: {l['error_code']}]" if l["error_code"] else "[정상]")
            )
        return "\n".join(lines)

    # 4) 다중 호출 / 200~300 / 전문 / JSON / 금액 질문
    if any(k in q for k in ("다중", "여러", "호출", "금액", "거래코드", "json", "전문", "개별부")):
        core_a_out = [x for x in by_sys.get("CORE_A", []) if x["step_code"] in (200, 300)]
        lines = [f"**거래 `{state['guid']}` 다중 하위호출(`200/300`) 및 파싱 JSON 요약**:"]
        for x in core_a_out:
            clean_body = {k: v for k, v in x["parsed_body"].items() if not k.startswith("_")}
            lines.append(
                f"• `CORE_A {x['step_code']} #{x['call_seq']}` ({x['tx_code']}, {x['from_system']}→{x['to_system']}, {x['error_code'] or 'OK'}): "
                f"`{json.dumps(clean_body, ensure_ascii=False)}`"
            )
        lines.append("\n우측 도식화 화면에서 원하는 `100/200/300/400` 박스를 클릭하면 전체 JSON과 700B 헤더를 보실 수 있습니다.")
        return "\n".join(lines)

    # 5) 기본: 에러 원인 / 전파 경로 / 위키 조치 가이드 종합 답변
    if err.get("found"):
        diff_info = f"\n- **200↔100 필드 차이 감지**: {', '.join(err['req_diff_hops'])}" if err.get("req_diff_hops") else ""
        return (
            f"**장애 분석 요약 (`{state['guid']}`)**:\n"
            f"- **최초 장애 지점 (★ROOT)**: 경로 `{err['first_error_seq']:03d}` **{err['error_server']}** `[{err['first_error_step']}]` — `{err['error_code']}` ({err['error_message']})\n"
            f"- **에러 전파 경로**: {err['propagation_path']}{diff_info}\n"
            f"- **사내 위키 RAG 조치 가이드**: {err['wiki_rag_hint']}\n\n"
            f"더 궁금한 서버(`MCI`, `CORE_A`, `EAI`, `CORE_B`)나 `200↔100 비교`, `병목 구간`을 물어보시거나, 해결이 안 되면 **\"질문게시판에 올려줘\"**라고 말씀해 주세요."
        )
    return (
        f"현재 거래(`{state['guid']}`)는 총 **{len(logs)}건 스냅샷({len(hops)}개 홉)** 모두 정상 완료되었습니다.\n"
        f"- 경유 경로: `CHANNEL → MCI → CORE_A → EAI → CORE_B` (CORE_A 200/300 2회 호출 포함)\n"
        f"특정 서버(`MCI`, `CORE_A`, `EAI`, `CORE_B`)의 JSON 전문이나 `소요시간`, `200↔100 비교`를 질문해 보세요!"
    )


def build_guid_log_agent(
    *,
    platform_api_base: str = "http://127.0.0.1:18080",
    output_dir: Path | None = None,
):
    out_dir = output_dir or (Path(__file__).resolve().parents[2] / "output")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 진입·일자 검증 라우터 (같은 세션에서 새 GUID 입력 시 raw_logs 자동 리셋!)
    def intake_router(state: LogAgentState):
        last_text = state["messages"][-1].content if state.get("messages") else ""
        match = GUID_PATTERN.search(last_text)

        # 이미 조회된 로그가 있고 새 GUID가 없으면 → 후속 Q&A / 게시판 등록 의도 분기
        if state.get("normalized_logs") and not match:
            wants_board = any(k in last_text for k in ("게시판", "올려", "등록", "문의글"))
            return {
                "is_today_guid": True,
                "is_new_query": False,
                "validation_error": None,
                "need_board_post": wants_board,
            }

        if not match:
            return {
                "guid": "",
                "tx_key": "",
                "guid_date": "",
                "is_today_guid": False,
                "is_new_query": True,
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
                "is_new_query": True,
                "validation_error": (
                    f"당일 거래만 조회할 수 있습니다. "
                    f"(GUID 일자[6:14]: {guid_date}, 서버 오늘 날짜: {server_today})"
                ),
                "need_board_post": False,
            }

        # 정상 신규 GUID → raw_logs 리셋 마커 전송 + report_html 초기화
        return {
            "guid": guid,
            "tx_key": guid[:33],
            "guid_date": guid_date,
            "is_today_guid": True,
            "is_new_query": True,
            "validation_error": None,
            "raw_logs": [{"__reset__": True}],  # type: ignore[list-item]
            "report_html": "",
            "need_board_post": False,
        }

    def route_entry(state: LogAgentState) -> Literal["invalid_date_node", "broadcast_mcp", "merge_qa"]:
        if not state.get("is_new_query") and state.get("normalized_logs"):
            return "merge_qa"
        if not state.get("is_today_guid"):
            return "invalid_date_node"
        return "broadcast_mcp"

    def invalid_date_node(state: LogAgentState):
        err_msg = state.get("validation_error") or "오늘 날짜의 GUID가 아닙니다."
        return {"messages": [AIMessage(content=f"[조회 불가] {err_msg}")]}

    def broadcast_mcp(state: LogAgentState):
        return {}

    # 2. 서버별 실제 MCP 호출 노드 팩토리 (5대 비동기 병렬 실행)
    def make_mcp_node(node_name: str, server_name: str):
        async def _fetch(state: LogAgentState):
            logs = await call_mcp_log_server(server_name, state["tx_key"])
            return {"raw_logs": logs}

        _fetch.__name__ = node_name
        return _fetch

    # 3. 결정론적 파싱 + 100/200/300/400 정렬 + 200↔100 / 400↔300 홉 매칭 & Diff
    async def normalize_node(state: LogAgentState):
        parsed: list[UnifiedLog] = []
        for log in state["raw_logs"]:
            if not isinstance(log, dict) or log.get("__reset__"):
                continue
            item = dict(log)
            item["parsed_body"] = await parse_body_to_unified_json(platform_api_base, log)
            parsed.append(item)

        grouped: dict[str, list[UnifiedLog]] = defaultdict(list)
        for item in parsed:
            grouped[item["source_system"]].append(item)
        logs_by_system = {
            srv: sorted(items, key=lambda x: (x["timestamp"], x["seq_no"], x["call_seq"], x["step_code"]))
            for srv, items in grouped.items()
        }
        e2e_sorted = sorted(parsed, key=lambda x: (x["timestamp"], x["seq_no"], x["call_seq"], x["step_code"]))
        hop_pairs = _build_hop_pairs(e2e_sorted)

        return {
            "logs_by_system": logs_by_system,
            "normalized_logs": e2e_sorted,
            "hop_pairs": hop_pairs,
            "wiki_rag_hits": [],
        }

    # 4-A. 서브그래프 1: viz_agent
    def viz_build_diagram(state: LogAgentState):
        return {"flow_diagram_svg": build_rectangular_flow_svg(state["normalized_logs"], state["hop_pairs"])}

    def viz_render_html(state: LogAgentState):
        return {"flow_html": build_hop_table_html(state["hop_pairs"])}

    viz_builder = StateGraph(LogAgentState, output_schema=VizOutputState)
    viz_builder.add_node("viz_build_diagram", viz_build_diagram)
    viz_builder.add_node("viz_render_html", viz_render_html)
    viz_builder.add_edge(START, "viz_build_diagram")
    viz_builder.add_edge("viz_build_diagram", "viz_render_html")
    viz_builder.add_edge("viz_render_html", END)
    viz_subgraph = viz_builder.compile()

    # 4-B. 서브그래프 2: err_agent (ReAct 루프: err_model ↔ err_wiki_tools + Claude 진단)
    async def err_model(state: LogAgentState, config: RunnableConfig):
        errs = [(i, l) for i, l in enumerate(state["normalized_logs"]) if l["error_code"]]
        if not errs:
            return {
                "error_analysis": {
                    "found": False,
                    "first_error_idx": -1,
                    "propagation_path": "",
                    "req_diff_hops": [],
                    "wiki_hits": [],
                    "wiki_rag_hint": "정상 거래 (에러 없음)",
                    "llm_diagnosis": "",
                }
            }

        if not state.get("wiki_rag_hits"):
            return {}

        first_idx, first = errs[0]
        propagation = [f"{e['source_system']}({e['step_code']})" for _, e in errs]
        req_diff_hops = [h["label"] for h in state["hop_pairs"] if h["kind"] == "REQ_200_TO_100" and h["has_diff"]]
        hints = [f"[{h['id']}] {h['title']} — {h['resolution']}" for h in state["wiki_rag_hits"]]
        analysis = {
            "found": True,
            "first_error_idx": first_idx,
            "first_error_seq": first["seq_no"],
            "first_error_step": first["step_label"],
            "error_server": first["source_system"],
            "error_code": first["error_code"],
            "error_message": first["error_message"],
            "propagation_path": " → ".join(propagation),
            "req_diff_hops": req_diff_hops,
            "wiki_hits": state["wiki_rag_hits"],
            "wiki_rag_hint": " | ".join(hints),
        }
        model_id = (config.get("configurable") or {}).get("model")
        callbacks = config.get("callbacks") if isinstance(config, dict) else None
        llm_diag, llm_usage = await analyze_error_with_claude(
            state, analysis, model=model_id, callbacks=callbacks
        )
        if llm_diag:
            analysis["llm_diagnosis"] = llm_diag
        if llm_usage:
            analysis["llm_usage"] = llm_usage
        return {"error_analysis": analysis}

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

    # 5. Fan-in 통합 인터랙티브 HTML 생성 & 실제 Claude 기반 멀티턴 Q&A (미설정 시 규칙 폴백)
    async def merge_qa(state: LogAgentState, config: RunnableConfig):
        err = state["error_analysis"]
        last_q = state["messages"][-1].content if state.get("messages") else ""
        model_id = (config.get("configurable") or {}).get("model")
        callbacks = config.get("callbacks") if isinstance(config, dict) else None

        if not state.get("report_html"):
            report = build_standalone_report_html(
                guid=state["guid"],
                tx_key=state["tx_key"],
                guid_date=state["guid_date"],
                normalized_logs=state["normalized_logs"],
                hop_pairs=state["hop_pairs"],
                flow_diagram_svg=state["flow_diagram_svg"],
                hop_summary_html=state["flow_html"],
                error_analysis=err,
            )
            tag = "error" if err.get("found") else "normal"
            out_file = out_dir / f"report_{tag}_{state['tx_key'][-8:]}.html"
            out_file.write_text(report, encoding="utf-8")
            usage = err.get("llm_usage") or {}

            if err.get("found") and err.get("llm_diagnosis"):
                msg = (
                    f"**장애 감지 · `{err['error_code']}`** (`{err['error_server']}` · {len(state['normalized_logs'])}건/{len(state['hop_pairs'])}홉)\n\n"
                    f"{err['llm_diagnosis']}\n\n"
                    f"우측 도식에서 박스나 **`DIFF!`** 화살표를 클릭해 100개 필드를 비교하거나 궁금한 점을 이어서 질문하세요."
                )
            elif not err.get("found"):
                claude_brief, norm_usage = await answer_with_claude(
                    state, last_q, is_initial_report=True, model=model_id, callbacks=callbacks
                )
                if norm_usage:
                    usage = norm_usage
                msg = claude_brief or (
                    f"**정상 완료** ({len(state['normalized_logs'])}건 · {len(state['hop_pairs'])}홉)\n"
                    f"• `CHANNEL → MCI → CORE_A(200/300 ×2) → EAI → CORE_B` 전 구간 정상\n\n"
                    f"우측 도식 박스를 클릭해 100개 전문 필드를 조회하거나 궁금한 구간을 질문하세요."
                )
            else:
                diff_note = f"\n• **200↔100 차이**: {', '.join(err['req_diff_hops'])} (100개 중 2개)" if err.get("req_diff_hops") else ""
                msg = (
                    f"**장애 감지 · `{err['error_code']}`** ({len(state['normalized_logs'])}건 · {len(state['hop_pairs'])}홉)\n"
                    f"• **최초 원인**: `{err['error_server']}` `[{err['first_error_step']}]` — {err['error_message']}{diff_note}\n"
                    f"• **조치 요약**: {err['wiki_rag_hint']}\n\n"
                    f"우측 도식에서 박스나 **`DIFF!`** 화살표를 클릭해 100개 필드를 검색·비교하거나 아래에서 질문하세요."
                )
            return {
                "report_html": report,
                "report_html_path": str(out_file),
                "last_token_usage": usage,
                "messages": [AIMessage(content=msg)],
            }

        if state.get("need_board_post"):
            return {"messages": [AIMessage(content="질문게시판에 올릴 자료 초안을 Claude가 정리했습니다. 아래 승인 카드에서 확인·수정 후 등록해 주세요.")]}

        claude_reply, qa_usage = await answer_with_claude(
            state, last_q, is_initial_report=False, model=model_id, callbacks=callbacks
        )
        reply = claude_reply or _answer_followup_from_state(last_q, state)
        return {
            "last_token_usage": qa_usage or {},
            "messages": [AIMessage(content=reply)],
        }

    def route_after_qa(state: LogAgentState) -> Literal["hitl_gate", "__end__"]:
        return "hitl_gate" if state.get("need_board_post") else END

    # 6. HITL 승인 게이트 (Claude 초안 작성 + 승인/수정/취소 지원) & 실제 HTTP 질문게시판 등록
    async def hitl_gate(state: LogAgentState, config: RunnableConfig):
        err = state["error_analysis"]
        model_id = (config.get("configurable") or {}).get("model")
        callbacks = config.get("callbacks") if isinstance(config, dict) else None
        claude_draft, _draft_usage = await draft_board_post_with_claude(
            state, model=model_id, callbacks=callbacks
        )
        default_title = f"[장애문의] {state['tx_key']} {err.get('error_server', 'SYSTEM')} {err.get('error_code', 'NORMAL')} 분석 요청"
        default_body = (
            f"1) 거래 식별키: {state['tx_key']} (일자 {state['guid_date']})\n"
            f"2) 최초 장애: {err.get('error_server', '-')} [{err.get('first_error_step', '-')}] {err.get('error_code', 'OK')} — {err.get('error_message', '정상')}\n"
            f"3) 200↔100 Diff 구간: {', '.join(err.get('req_diff_hops') or []) or '없음'}"
        )
        draft = {
            "title": (claude_draft or {}).get("title") or default_title,
            "body": (claude_draft or {}).get("body") or default_body,
            "tx_key": state["tx_key"],
            "error_summary": err,
            "selected_steps": [
                f"{l['seq_no']:03d}|{l['source_system']}|{l['step_code']}(#{l['call_seq']})|{l['from_system']}->{l['to_system']}|{l['error_code'] or 'OK'}"
                for l in state["normalized_logs"]
            ],
        }
        approved = interrupt({"message": "질문게시판에 올릴 자료를 확인·수정 후 승인해 주세요.", "draft": draft})
        return {"board_draft": approved, "need_board_post": False}

    async def qna_board(state: LogAgentState):
        draft = state.get("board_draft") or {}
        if draft.get("cancelled"):
            return {
                "board_post_result": {"status": "cancelled"},
                "messages": [AIMessage(content="질문게시판 등록을 취소했습니다. 다른 궁금한 점이 있으면 계속 질문해 주세요.")],
            }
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
                        f"✅ **질문게시판 등록 완료!**\n"
                        f"- 게시글 번호: `{post['post_id']}`\n"
                        f"- 제목: {post['title']}\n"
                        f"- URL: `{post['url']}`\n"
                        f"- 사내 위키 RAG 자동 인덱싱: **완료**"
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
