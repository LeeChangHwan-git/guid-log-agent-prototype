# LangGraph `StateGraph` 핵심 개념 해설서

이 문서는 [`guid_log_agent_langgraph.ipynb`](../guid_log_agent_langgraph.ipynb)에 작성된 GUID 로그 대응 에이전트 코드를 기준으로, LangGraph의 **`State`, `Reducer`, `Node`, `Edge`, `Conditional Edge`, `Send`, `Fan-out/Fan-in`, `Checkpointer`, `HITL (interrupt)`**가 각각 어떤 역할을 하는지 정리한 학습용 가이드입니다.

---

## 1. 전체 `StateGraph` 구조 한눈에 보기

```mermaid
flowchart TD
    S((START)) --> intake_router[intake_router<br/>33자 거래키 추출]
    intake_router -.->|"Conditional Edge + Send<br/>신규 GUID (전체 서버 브로드캐스트)"| fetch_one_mcp[fetch_one_mcp × N<br/>서버·I/F별 MCP 병렬 호출]
    intake_router -.->|"Conditional Edge<br/>후속 질문"| merge_qa
    fetch_one_mcp -->|"Fan-in + operator.add"| normalize_node[normalize_node<br/>FLAT/XML/JSON 파싱 & 경로순번 소팅]
    normalize_node -->|"Fan-out 1"| viz_agent[viz_agent<br/>시각화 서브에이전트]
    normalize_node -->|"Fan-out 2"| err_agent[err_agent<br/>에러분석 서브에이전트 + 위키 RAG]
    viz_agent -->|"Fan-in"| merge_qa[merge_qa<br/>통합 HTML 생성 & 멀티턴 Q&A]
    err_agent -->|"Fan-in"| merge_qa
    merge_qa -.->|"Conditional Edge<br/>해결 완료"| E1((END))
    merge_qa -.->|"Conditional Edge<br/>미해결 시"| hitl_gate[hitl_gate<br/>HITL interrupt 자료 승인 대기]
    hitl_gate -->|"Command(resume=...)"| qna_board[qna_board<br/>질문게시판 등록]
    qna_board --> E2((END))
```

---

## 2. `State`와 `Reducer` — 공유 데이터판과 병합 규칙

LangGraph에서는 모든 노드가 하나의 **`State`(`TypedDict`)**를 읽고, 자신이 바꿀 필드만 딕셔너리로 반환합니다. 이때 **"기존 State 값과 노드가 새로 반환한 값을 어떻게 합칠지"**를 결정하는 함수가 **`Reducer`**입니다.

```python
class LogAgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]      # Reducer 1: 대화 누적
    guid: str                                                 # 기본 Reducer: 덮어쓰기
    tx_key: str                                               # 기본 Reducer: 덮어쓰기
    raw_logs: Annotated[list[UnifiedLog], operator.add]       # Reducer 2: 병렬 리스트 합치기
    normalized_logs: list[UnifiedLog]                         # 기본 Reducer: 덮어쓰기
    flow_html: str                                            # 기본 Reducer: 덮어쓰기
    error_analysis: dict                                      # 기본 Reducer: 덮어쓰기
    report_html: str                                          # 기본 Reducer: 덮어쓰기
    need_board_post: bool                                     # 기본 Reducer: 덮어쓰기
    board_draft: dict                                         # 기본 Reducer: 덮어쓰기
```

### 왜 필드마다 다른 `Reducer`를 쓰나요?

| 필드 | 적용된 `Reducer` | 동작 방식 | 이 에이전트에서 필요한 이유 |
| :--- | :--- | :--- | :--- |
| `messages` | `add_messages` | 새 메시지를 기존 리스트 뒤에 추가 (같은 ID면 교체) | 멀티턴 Q&A 대화 이력이 턴마다 덮어써지지 않고 누적되어야 함 |
| `raw_logs` | `operator.add` | 여러 노드가 반환한 리스트를 `list1 + list2`로 자동 결합 | `Send`로 4개 이상 MCP 서버를 **동시(병렬)** 호출할 때, 서로 덮어쓰지 않고 모든 서버의 로그를 하나로 모아야 함 |
| `flow_html`, `error_analysis` 등 | **기본(지정 안 함)** | 새 반환값으로 기존 값을 덮어씀 | 단일 노드가 계산해 최신 결과 1개를 보관하면 되는 필드 *(두 병렬 서브에이전트가 서로 다른 키에 쓰므로 충돌 없음)* |

> **핵심 포인트**: 만약 `raw_logs`에 `operator.add` Reducer를 붙이지 않고 `Send`로 병렬 호출하면, LangGraph가 *"여러 병렬 노드가 같은 State 키에 동시에 덮어쓰려 한다(`InvalidUpdateError`)"*며 에러를 발생시킵니다.

---

## 3. `Node` (노드) 상세 역할표

노드는 실제로 작업을 수행하는 파이썬 함수(또는 서브그래프)입니다. 현재 `State`(또는 `Send` payload)를 입력받아 **업데이트할 State 일부만 `dict`로 반환**합니다.

| 노드명 | 유형 | 입력 | 반환(갱신하는 State 키) | 역할 설명 |
| :--- | :--- | :--- | :--- | :--- |
| **`intake_router`** | 메인 노드 | `guid` | `tx_key` | 36자 `GUID`에서 앞 33자리 공통 거래키(`tx_key`)를 추출하고 다음 분기 준비 |
| **`fetch_one_mcp`** | 병렬 워커 노드 | `Send` payload (`server`, `tx_key`) | `raw_logs` (`list`) | 지정된 1개 서버/인터페이스 MCP를 호출해 해당 거래의 로그 스냅샷 Row들을 통일 양식으로 반환 |
| **`normalize_node`** | 결정론적 코드 노드 | `raw_logs` | `normalized_logs` | `FLAT`(레이아웃 API) · `XML`(파서) · `JSON` 개별부를 통일 JSON(`parsed_body`)으로 변환하고 뒤 3자리 `seq_no` 순 정렬 |
| **`viz_agent`** | 서브에이전트 1 | `normalized_logs` | `flow_html` | 정렬된 로그에서 채널·인터페이스·서버 간 요청/응답 흐름을 추적해 HTML 다이어그램 조각 생성 |
| **`err_agent`** | 서브에이전트 2 | `normalized_logs` | `error_analysis` | 700B 표준 에러필드 + 전후 스냅샷 + 질문게시판 위키 RAG 검색 결과를 종합해 장애 원인 추론 |
| **`merge_qa`** | Fan-in 병합·응답 노드 | `flow_html`, `error_analysis`, `messages` | `report_html`, `messages` | 두 서브에이전트 결과를 단일 통합 HTML로 합치고, State를 바탕으로 사용자 질문에 답변 |
| **`hitl_gate`** | HITL 승인 노드 | `tx_key`, `error_analysis`, `normalized_logs` | `board_draft` | 미해결 시 LLM이 추려낸 게시 자료 초안을 만들고 `interrupt()`로 실행을 중단해 사용자 승인 대기 |
| **`qna_board`** | 외부 연동 노드 | `board_draft` | `messages` | 사용자가 승인한 초안을 사내 질문게시판 API(또는 MCP)로 등록하고 완료 메시지 기록 |

---

## 4. `Edge` (엣지)의 4가지 패턴

엣지는 **"한 노드가 끝난 뒤 다음에 어떤 노드를 실행할지"** 결정하는 연결선입니다. 이 에이전트에서는 LangGraph의 핵심 엣지 패턴 4가지를 모두 활용합니다.

### ① 일반 엣지 (`add_edge`) — 무조건 다음 노드로 이동
```python
builder.add_edge(START, "intake_router")
builder.add_edge("fetch_one_mcp", "normalize_node")
builder.add_edge("hitl_gate", "qna_board")
builder.add_edge("qna_board", END)
```
* 조건 없이 고정된 순서로 이동합니다.
* `START`와 `END`는 그래프의 시작과 종료를 나타내는 특수 노드입니다.

### ② 조건부 엣지 (`add_conditional_edges`) — State를 보고 분기
```python
def route_after_qa(state: LogAgentState) -> Literal["hitl_gate", "__end__"]:
    return "hitl_gate" if state.get("need_board_post") else END

builder.add_conditional_edges(
    "merge_qa",
    route_after_qa,
    {"hitl_gate": "hitl_gate", END: END},
)
```
* `route_after_qa` 같은 라우팅 함수가 현재 `State`를 검사해 다음 노드 이름을 반환합니다.
* **주의**: 라우팅 함수는 `State`를 변경하지 않고 **어디로 갈지만 결정**합니다.

### ③ `Send` 동적 Fan-out — 실행 시점에 병렬 워커 개수 결정
```python
def route_entry(state: LogAgentState):
    if state.get("tx_key") and not state.get("normalized_logs"):
        return [
            Send("fetch_one_mcp", {"server": srv, "tx_key": state["tx_key"]})
            for srv in MCP_SERVERS
        ]
    return "merge_qa"

builder.add_conditional_edges("intake_router", route_entry, ["fetch_one_mcp", "merge_qa"])
```
* 서버가 4대든 20대든 `MCP_SERVERS` 목록만큼 `fetch_one_mcp` 노드를 **동시에 병렬 실행**합니다.
* 각 워커가 끝난 뒤 모두 `normalize_node`로 자동 합류(Fan-in)하며, 반환된 `raw_logs`는 `operator.add` Reducer로 합쳐집니다.
* **시각화 팁**: `add_conditional_edges`의 세 번째 인자(`["fetch_one_mcp", "merge_qa"]`)를 명시해야 `draw_mermaid_png()`가 `Send` 분기 화살표를 누락하지 않고 정확하게 그려줍니다.

### ④ 정적 병렬 Fan-out & Fan-in — 역할이 다른 서브에이전트 동시 실행
```python
builder.add_edge("normalize_node", "viz_agent")           # 병렬 Fan-out 1
builder.add_edge("normalize_node", "err_agent")           # 병렬 Fan-out 2
builder.add_edge(["viz_agent", "err_agent"], "merge_qa")  # Fan-in (둘 다 끝날 때까지 대기)
```
* `normalize_node`에서 두 갈래로 동시에 출발하고, `["viz_agent", "err_agent"]` 리스트 엣지 덕분에 **두 서브에이전트가 모두 완료된 뒤에야** `merge_qa`가 딱 한 번 실행됩니다.

---

## 5. `Checkpointer`와 `HITL (interrupt)` — 멀티턴 기억과 사람 승인

### ① `Checkpointer` (`MemorySaver` / 운영 시 `PostgresSaver`)
```python
graph = builder.compile(checkpointer=MemorySaver())
config = {"configurable": {"thread_id": "session-001"}}
```
* 같은 `thread_id`로 호출할 때마다 이전 턴의 `State`(이미 수집한 `normalized_logs`, `report_html`, `messages`)가 자동으로 복원됩니다.
* 덕분에 후속 질문을 할 때 매번 MCP로 DB를 다시 조회하지 않고 `intake_router` → `merge_qa`로 바로 넘어가 응답할 수 있습니다.

### ② `interrupt()`와 `Command(resume=...)` (Human-in-the-Loop)
```python
# 1) hitl_gate 노드 내부: 여기서 그래프 실행이 멈추고 상태가 Checkpointer에 저장됨
approved = interrupt({"message": "질문게시판에 올릴 자료를 확인해 주세요.", "draft": draft})

# 2) 사용자가 자료를 확인·수정한 뒤 재개하면 approved 변수에 값이 들어가며 다음 노드(qna_board)로 진행
final = graph.invoke(Command(resume=approved_draft), config=config)
```
* 질문게시판 등록처럼 **되돌리기 어려운 외부 쓰기 작업** 직전에 그래프를 안전하게 일시 정지합니다.
* `Checkpointer`가 필수이며, 재개 시 처음부터 다시 실행하지 않고 `hitl_gate`에서 `qna_board`로 이어서 완료합니다.

---

## 6. 다음 학습 · 구현 확장 체크리스트

프로토타입 Mock 노트북을 실제 동작하는 에이전트로 발전시킬 때 각 노드를 아래 순서로 교체하면 됩니다.

1. **`fetch_one_mcp`**: Mock 대신 `langchain-mcp-adapters`를 연결해 실제 서버별 MCP 도구 호출
2. **`normalize_node`**: `FLAT` 포맷일 때 실제 사내 레이아웃 API 호출 + 바이트 슬라이싱 함수, `XML`일 때 `xmltodict.parse()` 적용
3. **`err_agent`**: 질문게시판 위키 문서를 임베딩한 VectorDB(Chroma/FAISS/PGVector) Retriever 도구 연결
4. **`viz_agent` & `merge_qa`**: LLM(`ChatOpenAI`, `ChatAnthropic`, `ChatGoogleGenerativeAI` 등)과 구조화 출력(`with_structured_output`) 연결
5. **`Checkpointer`**: 프로토타입 `MemorySaver` → 영속 저장소(`SqliteSaver` 또는 `PostgresSaver`)로 교체
