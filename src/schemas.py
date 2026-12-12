from typing import Annotated, Literal, TypedDict
import operator

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

STEP_LABELS: dict[int, str] = {
    100: "100:수신요청(IN_REQ)",   # 나한테 온 요청
    200: "200:송신요청(OUT_REQ)",  # 내가 내보낸 요청
    300: "300:송신응답(OUT_RES)",  # 내가 내보낸 요청에 대한 응답
    400: "400:수신응답(IN_RES)",   # 나한테 온 요청에 대한 응답
}


class UnifiedLog(TypedDict):
    guid: str
    tx_key: str
    seq_no: int
    step_code: Literal[100, 200, 300, 400]
    step_label: str
    source_system: str
    from_system: str
    to_system: str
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
    """viz_agent 서브그래프가 부모 그래프에 반환할 전용 출력 키 (병렬 충돌 방지)."""
    flow_diagram_svg: str
    flow_html: str


class ErrOutputState(TypedDict):
    """err_agent 서브그래프가 부모 그래프에 반환할 전용 출력 키 (병렬 충돌 방지)."""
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
    flow_diagram_svg: str
    flow_html: str
    wiki_rag_hits: list[dict]
    error_analysis: dict
    report_html: str
    report_html_path: str
    need_board_post: bool
    board_draft: dict
    board_post_result: dict
