from typing import Annotated, Literal, TypedDict
import operator

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

STEP_LABELS: dict[int, str] = {
    100: "100:본요청 수신(IN_REQ)",      # 서버로 최초 들어온 요청 (1개)
    200: "200:하위요청 송신(OUT_REQ)",   # 서버에서 내보낸 요청 (0..N개)
    300: "300:하위응답 수신(OUT_RES)",   # 내보낸 요청에 대한 응답 (0..N개)
    400: "400:본요청 응답(IN_RES)",      # 최초 들어온 요청에 대한 응답 (1개)
}


class UnifiedLog(TypedDict):
    guid: str
    tx_key: str
    seq_no: int                                # 경로번호 (구간 순번)
    call_seq: int                              # 동일 서버 내 200~300 다중 호출 순번 (1, 2, ... / 100·400은 0 또는 해당 구간)
    hop_id: str                                # 송신(200)↔수신(100) 또는 송신(400)↔수신(300) 짝 매칭 키
    step_code: Literal[100, 200, 300, 400]     # 100/400: 본요청·응답(1세트), 200/300: 하위 송수신(다중)
    step_label: str
    source_system: str                         # 이 로그를 기록한 서버/인터페이스 (CHANNEL, MCI, CORE_A, EAI, CORE_B)
    system_role: Literal["CHANNEL", "MCI", "EAI", "INTERNAL", "EXTERNAL"]
    from_system: str                           # 실제 전문 출발지
    to_system: str                             # 실제 전문 목적지
    direction: Literal["INBOUND", "OUTBOUND"]
    msg_type: Literal["REQ", "RES"]
    tx_code: str
    timestamp: str
    elapsed_ms: int | None
    error_code: str | None
    error_message: str | None
    body_format: Literal["FLAT", "XML", "JSON"]
    raw_body: str
    parsed_body: dict


class InputState(TypedDict):
    """유저가 최초로 넘기는 외부 입력 스키마 (자연어 채팅 messages 단일 입력)."""
    messages: Annotated[list[BaseMessage], add_messages]


class VizOutputState(TypedDict):
    """viz_agent 서브그래프 전용 출력 키 (병렬 실행 충돌 방지)."""
    flow_diagram_svg: str
    flow_html: str


class ErrOutputState(TypedDict):
    """err_agent 서브그래프 전용 출력 키 (병렬 실행 충돌 방지)."""
    wiki_rag_hits: list[dict]
    error_analysis: dict


class LogAgentState(InputState):
    """에이전트 내부 전체 State (각 노드가 점진적으로 채우는 공용 화이트보드)."""
    guid: str
    tx_key: str
    guid_date: str
    is_today_guid: bool
    validation_error: str | None
    raw_logs: Annotated[list[UnifiedLog], operator.add]
    logs_by_system: dict[str, list[UnifiedLog]]
    normalized_logs: list[UnifiedLog]
    hop_pairs: list[dict]                      # 200↔100 및 400↔300 송수신 짝 매칭 + 필드 Diff 결과
    flow_diagram_svg: str
    flow_html: str
    wiki_rag_hits: list[dict]
    error_analysis: dict
    report_html: str
    report_html_path: str
    need_board_post: bool
    board_draft: dict
    board_post_result: dict
