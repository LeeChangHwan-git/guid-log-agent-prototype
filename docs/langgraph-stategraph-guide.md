# LangGraph `StateGraph` 핵심 개념 해설서

이 문서는 [`guid_log_agent_langgraph.ipynb`](../guid_log_agent_langgraph.ipynb)에 작성된 GUID 로그 대응 에이전트 코드를 기준으로, **LangGraph의 기초 용어**부터 실제 에이전트의 **`State`, `Reducer`, `Node`, `Edge`, `Conditional Edge`, `Send`, `Fan-out/Fan-in`, `Checkpointer`, `HITL (interrupt)`**가 각각 어떻게 동작하는지 정리한 학습용 가이드입니다.

---

## 0. LangGraph 기초 용어 한눈에 이해하기

LangGraph는 AI 에이전트의 작업 흐름을 **순서도(그래프)** 형태로 조립하는 프레임워크입니다. 아래 9가지 기초 용어만 잡으면 전체 구조가 바로 읽힙니다.

| 기초 용어 | 쉬운 비유 | 핵심 역할 | 이 프로젝트에서의 예시 |
| :--- | :--- | :--- | :--- |
| **`StateGraph`** | 전체 업무 순서도 | 작업자(`Node`)와 이동 경로(`Edge`)를 묶어 실행 가능한 에이전트로 컴파일하는 틀 | `builder = StateGraph(LogAgentState)` |
| **`InputState`** | 외부 접수 창구 | 유저가 최초로 넘길 수 있는 입력 필드만 제한한 스키마 (`input_schema`) | 유저는 오직 채팅 `messages` 1개만 입력 (나머지 필드는 비어있는 상태로 시작) |
| **`State` (상태)** | 공용 화이트보드 | 그래프 안의 모든 노드가 단계별로 채워가고 함께 읽고 쓰는 전체 공유 데이터(`TypedDict`) | `messages` + 노드가 점진적으로 채우는 `guid`, `raw_logs`, `report_html` 등 |
| **`Node` (노드)** | 담당 작업자 (함수) | 화이트보드(`State`)에서 필요한 값을 읽고 실제 작업을 한 뒤, 바꿀 필드만 반환하는 파이썬 함수 | `intake_router`, `normalize_node`, `viz_agent`, `err_agent` |
| **`Edge` (엣지)** | 고정 화살표 | "A 작업이 끝나면 무조건 B로 이동"하는 고정 연결선 | `normalize_node` → `viz_agent`, `hitl_gate` → `qna_board` |
| **`Conditional Edge`** | 갈림길 (if/else 신호등) | `State` 값을 보고 다음에 어느 노드로 갈지 조건에 따라 분기하는 화살표 | 오늘 날짜가 아니면 `invalid_date_node`, 맞으면 `fetch_one_mcp` |
| **`Reducer` (리듀서)** | 화이트보드 기록 규칙 | 기존 `State` 값에 새 값을 **덮어쓸지** 아니면 **뒤에 이어 붙일지** 정하는 병합 함수 | `add_messages`(대화 누적), `operator.add`(병렬 로그 합치기) |
| **`START` / `END`** | 출발점 / 종료점 | 그래프 실행이 시작되고 끝나는 특수 지점 | `START` → `intake_router`, `invalid_date_node` → `END` |
| **`Send` (Fan-out) & `Fan-in`** | 여러 명 동시 출동 & 합류 | 실행 시점에 작업자를 N개 복제해 동시에 돌리고(`Fan-out`), 모두 끝나면 한 노드로 합침(`Fan-in`) | 등록된 전체 서버 MCP에 33자리 키 동시 조회 후 `normalize_node`로 합류 |
| **`Checkpointer` & `HITL`** | 세이브 파일 & 일시정지 | 세션(`thread_id`)별 `State`를 자동 저장하고, 중요 작업 전 `interrupt()`로 멈춰 사람 승인 후 재개 | 후속 질문 시 DB 재조회 생략, 질문게시판 등록 전 초안 승인 |

### 동작 흐름을 한 문장으로 요약하면?
> **`START`**에서 출발해 → 각 **`Node`**(작업자)가 **`State`**(화이트보드)를 읽고 수정하며 → **`Reducer`** 규칙대로 값이 갱신되고 → **`Edge` / `Conditional Edge`**(화살표)를 따라 이동하다가 → 필요 시 **`interrupt()`**로 사람 승인을 받고 **`END`**에서 끝납니다.

---

## 1. 전체 `StateGraph` 구조 한눈에 보기

```mermaid
flowchart TD
    S(("START")) --> intake_router["intake_router<br/>문장 내 36자 GUID 추출 · 일자 검증 · 의도 판별"]
    intake_router -.->|"Conditional Edge 1: 오늘 날짜 아님 / 형식 오류"| invalid_date_node["invalid_date_node<br/>조회 불가 에러 안내 반환"]
    invalid_date_node --> E0(("END"))
    intake_router -.->|"Conditional Edge 2 + Send: 오늘 GUID 브로드캐스트"| fetch_one_mcp["fetch_one_mcp x N<br/>서버·I/F별 MCP 병렬 호출"]
    intake_router -.->|"Conditional Edge 3: 후속 질문"| merge_qa
    fetch_one_mcp -->|"Fan-in + operator.add"| normalize_node["normalize_node<br/>FLAT·XML·JSON 파싱 및 경로순번 소팅"]
    normalize_node -->|"Fan-out 1"| viz_agent["viz_agent<br/>시각화 서브에이전트"]
    normalize_node -->|"Fan-out 2"| err_agent["err_agent<br/>에러분석 서브에이전트 + 위키 RAG"]
    viz_agent -->|"Fan-in"| merge_qa["merge_qa<br/>통합 HTML 생성 및 멀티턴 Q&A"]
    err_agent -->|"Fan-in"| merge_qa
    merge_qa -.->|"Conditional Edge: 해결 완료"| E1(("END"))
    merge_qa -.->|"Conditional Edge: 미해결 시"| hitl_gate["hitl_gate<br/>HITL interrupt 자료 승인 대기"]
    hitl_gate -->|"승인 후 재개 Command.resume"| qna_board["qna_board<br/>질문게시판 등록"]
    qna_board --> E2(("END"))
```

---

## 2. `InputState`, `State`, 그리고 `Reducer` — 입력 vs 내부 상태와 병합 규칙

### 자주 하는 오해: "노드 파라미터가 `state: LogAgentState`면 처음부터 모든 값이 다 채워져 들어오나요?"
**아닙니다!** `LogAgentState`는 그래프가 끝날 때까지 각 노드가 차례대로 채워나갈 **전체 공용 화이트보드의 설계도**일 뿐입니다.
* 외부(유저)가 최초로 `graph.invoke(...)`에 넘기는 값은 **`InputState`에 정의된 `messages` 딱 하나**(예: `"SYS00120261212... 이거 분석해줘"`)입니다.
* 최초 시점에 `raw_logs`, `normalized_logs`, `report_html` 등은 **전부 비어 있으며**, `intake_router`가 문장에서 `guid`를 추출해 채우면 다음 노드가 그 값을 이어받아 차례대로 빈칸을 채워나갑니다.
* 그래서 노드 내부에서는 아직 채워지지 않았을 수 있는 키를 안전하게 읽기 위해 `state.get("normalized_logs")`처럼 `.get()`을 사용합니다.

LangGraph에서는 모든 노드가 이 `State`를 읽고 자신이 바꿀 필드만 딕셔너리로 반환하며, **"기존 State 값과 노드가 새로 반환한 값을 어떻게 합칠지"** 결정하는 함수가 **`Reducer`**입니다.

```python
# 1) 유저가 실제로 입력하는 외부 스키마 (채팅 메시지 하나만 입력!)
class InputState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]      # Reducer 1: 대화 누적

# 2) 에이전트 내부 전체 State (각 노드가 단계별로 채워가는 공용 화이트보드)
class LogAgentState(InputState):
    guid: str                                                 # 문장에서 추출한 36자 GUID
    tx_key: str                                               # 앞 33자 거래키
    guid_date: str                                            # guid[6:14] 추출 일자 (YYYYMMDD)
    is_today_guid: bool                                       # 에이전트 서버 오늘 날짜 일치 여부
    validation_error: str | None                              # 일자/형식 검증 실패 사유
    raw_logs: Annotated[list[UnifiedLog], operator.add]       # Reducer 2: 병렬 리스트 합치기
    normalized_logs: list[UnifiedLog]                         # 기본 Reducer: 덮어쓰기
    flow_html: str                                            # 기본 Reducer: 덮어쓰기
    error_analysis: dict                                      # 기본 Reducer: 덮어쓰기
    report_html: str                                          # 기본 Reducer: 덮어쓰기
    need_board_post: bool                                     # 후속 발화에서 게시판 등록 의도 감지
    board_draft: dict                                         # 기본 Reducer: 덮어쓰기

# 그래프 선언 시 input_schema 지정
builder = StateGraph(LogAgentState, input_schema=InputState)
```

### 왜 필드마다 다른 `Reducer`를 쓰나요?

| 필드 | 적용된 `Reducer` | 동작 방식 | 이 에이전트에서 필요한 이유 |
| :--- | :--- | :--- | :--- |
| `messages` | `add_messages` | 새 메시지를 기존 리스트 뒤에 추가 (같은 ID면 교체) | 멀티턴 Q&A 및 에러 안내 메시지가 턴마다 덮어써지지 않고 누적되어야 함 |
| `raw_logs` | `operator.add` | 여러 노드가 반환한 리스트를 `list1 + list2`로 자동 결합 | `Send`로 4개 이상 MCP 서버를 **동시(병렬)** 호출할 때, 서로 덮어쓰지 않고 모든 서버의 로그를 하나로 모아야 함 |
| `guid_date`, `is_today_guid`, `validation_error` 등 | **기본(지정 안 함)** | 새 반환값으로 기존 값을 덮어씀 | 단일 노드가 계산해 최신 판별 결과 1개를 보관하면 되는 필드 |

> **핵심 포인트**: 만약 `raw_logs`에 `operator.add` Reducer를 붙이지 않고 `Send`로 병렬 호출하면, LangGraph가 *"여러 병렬 노드가 같은 State 키에 동시에 덮어쓰려 한다(`InvalidUpdateError`)"*며 에러를 발생시킵니다.

---

## 3. `Node` (노드) 상세 역할표

노드는 실제로 작업을 수행하는 파이썬 함수(또는 서브그래프)입니다. 현재 `State`(또는 `Send` payload)를 입력받아 **업데이트할 State 일부만 `dict`로 반환**합니다.

| 노드명 | 유형 | 입력 | 반환(갱신하는 State 키) | 역할 설명 |
| :--- | :--- | :--- | :--- | :--- |
| **`intake_router`** | 진입 · 파싱 · 검증 노드 | `messages[-1]`, `normalized_logs` | `guid`, `tx_key`, `guid_date`, `is_today_guid`, `validation_error`, `need_board_post` | 유저의 자연어 채팅 문장에서 36자 GUID를 자동 추출해 `guid[6:14]`가 서버 오늘 날짜인지 검증하고, 후속 턴의 게시판 등록 의도까지 판별 |
| **`invalid_date_node`** | 예외 응답 노드 | `validation_error` | `messages` | `guid[6:14]`가 오늘 날짜가 아니거나 GUID 형식이 잘못된 경우 조회 불가 안내 `AIMessage`를 반환하고 즉시 `END` |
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
builder.add_edge("invalid_date_node", END)
builder.add_edge("fetch_one_mcp", "normalize_node")
builder.add_edge("hitl_gate", "qna_board")
builder.add_edge("qna_board", END)
```
* 조건 없이 고정된 순서로 이동합니다.
* `START`와 `END`는 그래프의 시작과 종료를 나타내는 특수 노드입니다.

### ② 3갈래 조건부 엣지 (`add_conditional_edges`) + `Send` 동적 Fan-out
```python
def route_entry(state: LogAgentState):
    # 1) 이미 조회된 로그가 있으면 후속 Q&A로 이동
    if state.get("normalized_logs"):
        return "merge_qa"
    # 2) 최초 요청에서 오늘 날짜가 아니거나 형식 오류면 에러 노드로 튕김
    if not state.get("is_today_guid"):
        return "invalid_date_node"
    # 3) 오늘 날짜 검증 통과 → 전체 서버 MCP에 앞 33자리로 브로드캐스트 Fan-out
    return [
        Send("fetch_one_mcp", {"server": srv, "tx_key": state["tx_key"]})
        for srv in MCP_SERVERS
    ]

builder.add_conditional_edges(
    "intake_router",
    route_entry,
    ["invalid_date_node", "fetch_one_mcp", "merge_qa"],
)
```
* **라우팅 함수와 노드의 역할 분리**: `intake_router` 노드가 날짜 비교와 State 기록을 수행하고, `route_entry` 함수는 State만 읽고 **어디로 보낼지만 결정**합니다.
* **조기 차단(Fail-fast)**: 오늘 날짜가 아닌 GUID는 MCP 브로드캐스트까지 가지 않고 `invalid_date_node` → `END`로 즉시 종료됩니다.
* **시각화 팁**: `add_conditional_edges`의 세 번째 인자(`["invalid_date_node", "fetch_one_mcp", "merge_qa"]`)를 명시해야 `draw_mermaid_png()`가 3갈래 분기 화살표를 모두 정확하게 그려줍니다.

### ③ 후속 Q&A 종료 vs HITL 분기 (`add_conditional_edges`)
```python
def route_after_qa(state: LogAgentState) -> Literal["hitl_gate", "__end__"]:
    return "hitl_gate" if state.get("need_board_post") else END

builder.add_conditional_edges(
    "merge_qa",
    route_after_qa,
    {"hitl_gate": "hitl_gate", END: END},
)
```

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
* 덕분에 후속 질문을 할 때 매번 일자 재검증이나 MCP DB 재조회 없이 `intake_router` → `merge_qa`로 바로 넘어가 응답할 수 있습니다.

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

1. **`intake_router`**: 사내 표준 타임존(`Asia/Seoul`) 고정 및 공휴일/영업일 예외 규칙이 필요하면 확장
2. **`fetch_one_mcp`**: Mock 대신 `langchain-mcp-adapters`를 연결해 실제 서버별 MCP 도구 호출
3. **`normalize_node`**: `FLAT` 포맷일 때 실제 사내 레이아웃 API 호출 + 바이트 슬라이싱 함수, `XML`일 때 `xmltodict.parse()` 적용
4. **`err_agent`**: 질문게시판 위키 문서를 임베딩한 VectorDB(Chroma/FAISS/PGVector) Retriever 도구 연결
5. **`viz_agent` & `merge_qa`**: LLM(`ChatOpenAI`, `ChatAnthropic`, `ChatGoogleGenerativeAI` 등)과 구조화 출력(`with_structured_output`) 연결
6. **`Checkpointer`**: 프로토타입 `MemorySaver` → 영속 저장소(`SqliteSaver` 또는 `PostgresSaver`)로 교체
