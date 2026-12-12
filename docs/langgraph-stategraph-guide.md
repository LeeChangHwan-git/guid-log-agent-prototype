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
| **`Fan-out` & `Fan-in`** | 여러 명 동시 출동 & 합류 | 한 노드에서 여러 노드로 동시에 뻗어 병렬 실행(`Fan-out`)하고, 모두 끝난 뒤 한 노드로 모음(`Fan-in`) | `broadcast_mcp` → 4개 MCP 노드 동시 조회 후 `normalize_node`로 합류 |
| **`Checkpointer` & `HITL`** | 세이브 파일 & 일시정지 | 세션(`thread_id`)별 `State`를 자동 저장하고, 중요 작업 전 `interrupt()`로 멈춰 사람 승인 후 재개 | 후속 질문 시 DB 재조회 생략, 질문게시판 등록 전 초안 승인 |

### 동작 흐름을 한 문장으로 요약하면?
> **`START`**에서 출발해 → 각 **`Node`**(작업자)가 **`State`**(화이트보드)를 읽고 수정하며 → **`Reducer`** 규칙대로 값이 갱신되고 → **`Edge` / `Conditional Edge`**(화살표)를 따라 이동하다가 → 필요 시 **`interrupt()`**로 사람 승인을 받고 **`END`**에서 끝납니다.

---

## 1. 전체 `StateGraph` 구조 한눈에 보기

```mermaid
flowchart TD
    S(("START")) --> intake_router["intake_router<br/>문장 내 36자 GUID 추출 · 일자 검증 · 의도 판별"]
    intake_router -.->|"Conditional Edge 1: 오늘 날짜 아님 / GUID 누락"| invalid_date_node["invalid_date_node<br/>조회 불가 에러 안내 반환"]
    invalid_date_node --> E0(("END"))
    intake_router -.->|"Conditional Edge 2: 오늘 GUID 통과"| broadcast_mcp["broadcast_mcp<br/>전체 MCP 정적 Fan-out"]
    intake_router -.->|"Conditional Edge 3: 후속 질문"| merge_qa
    broadcast_mcp --> mcp_channel["mcp_channel<br/>채널 DB (JSON)"]
    broadcast_mcp --> mcp_mci["mcp_mci<br/>채널↔내부 MCI (XML)"]
    broadcast_mcp --> mcp_core_a["mcp_core_a<br/>내부서버 A (FLAT)"]
    broadcast_mcp --> mcp_eai["mcp_eai<br/>내부↔내부·대외 EAI (XML)"]
    broadcast_mcp --> mcp_core_b["mcp_core_b<br/>계정계 B (FLAT)"]
    mcp_channel -->|"Fan-in + operator.add"| normalize_node["normalize_node<br/>FLAT·XML·JSON 파싱 · 100~400 정렬 · 200↔100 Diff"]
    mcp_mci -->|"Fan-in + operator.add"| normalize_node
    mcp_core_a -->|"Fan-in + operator.add"| normalize_node
    mcp_eai -->|"Fan-in + operator.add"| normalize_node
    mcp_core_b -->|"Fan-in + operator.add"| normalize_node
    normalize_node -->|"Fan-out 1"| viz_build_diagram
    normalize_node -->|"Fan-out 2"| err_model
    subgraph viz_agent["viz_agent (직사각형 박스 도식화 · HTML 서브그래프)"]
        viz_build_diagram["viz_build_diagram<br/>서버 직사각형 + 100~400 + 200→100 화살표 SVG"] --> viz_render_html["viz_render_html<br/>200↔100 비교 빠른선택 HTML"]
    end
    subgraph err_agent["err_agent (ReAct 서브그래프 / create_agent 교체 영역)"]
        err_model["err_model<br/>최초 장애 · 전파 · 원인 추론"] -.->|"RAG 필요 시"| err_wiki_tools["err_wiki_tools<br/>위키 RAG 검색 도구"]
        err_wiki_tools --> err_model
    end
    viz_render_html -->|"Fan-in"| merge_qa["merge_qa<br/>SVG + 에러배지 + 클릭 JSON 인스펙터 통합 및 Q&A"]
    err_model -->|"Fan-in"| merge_qa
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
    logs_by_system: dict[str, list[UnifiedLog]]               # 서버별 100 / 다중 200·300 / 400 정렬
    normalized_logs: list[UnifiedLog]                         # 전체 E2E 타임라인 복합 정렬
    hop_pairs: list[dict]                                     # 200↔100 및 400↔300 송수신 짝 매칭 + 필드 Diff
    wiki_rag_hits: list[str]                                  # err_agent 내부 위키 RAG 검색 결과
    flow_diagram_svg: str                                     # viz_agent 1단계: 왕복 시퀀스 SVG 도식
    flow_html: str                                            # viz_agent 2단계: 도식 + 표 통합 HTML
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

> **핵심 포인트 1 (병렬 노드가 같은 키에 쓸 때)**: 만약 `raw_logs`에 `operator.add` Reducer를 붙이지 않고 4개 MCP 노드를 병렬 호출하면, LangGraph가 *"여러 병렬 노드가 같은 State 키에 동시에 덮어쓰려 한다(`InvalidUpdateError`)"*며 에러를 발생시킵니다.
>
> **핵심 포인트 2 (병렬 서브그래프 `output_schema` 분리)**: `viz_agent`와 `err_agent`처럼 **서브그래프 2개를 병렬로 실행**할 때는 각 서브그래프에 `output_schema=VizOutputState` / `output_schema=ErrOutputState`를 지정해 **자기 결과 키만 부모에 반환**하게 해야 합니다. 지정하지 않으면 두 서브그래프가 종료 시 부모의 `guid` 등 공유 키까지 함께 반환해 `InvalidUpdateError`가 발생합니다.

---

## 3. `Node` (노드) 상세 역할표

노드는 실제로 작업을 수행하는 파이썬 함수(또는 서브그래프)입니다. 현재 `State`(또는 `Send` payload)를 입력받아 **업데이트할 State 일부만 `dict`로 반환**합니다.

| 노드명 | 유형 | 입력 | 반환(갱신하는 State 키) | 역할 설명 |
| :--- | :--- | :--- | :--- | :--- |
| **`intake_router`** | 진입 · 파싱 · 검증 노드 | `messages[-1]`, `normalized_logs` | `guid`, `tx_key`, `guid_date`, `is_today_guid`, `validation_error`, `need_board_post` | 유저의 자연어 채팅 문장에서 36자 GUID를 자동 추출해 `guid[6:14]`가 서버 오늘 날짜인지 검증하고, 후속 턴의 게시판 등록 의도까지 판별 |
| **`invalid_date_node`** | 예외 응답 노드 | `validation_error` | `messages` | `guid[6:14]`가 오늘 날짜가 아니거나 GUID 형식이 잘못된 경우 조회 불가 안내 `AIMessage`를 반환하고 즉시 `END` |
| **`broadcast_mcp`** | 브로드캐스트 디스패처 | `tx_key` | `{}` (상태 변경 없음) | 일자 검증을 통과한 33자리 `tx_key`를 등록된 모든 MCP 서버 노드로 동시에 쏘는 정적 Fan-out 진입점 |
| **`mcp_channel` · `mcp_mci` · `mcp_core_a` · `mcp_eai` · `mcp_core_b`** | 5대 서버별 MCP 워커 노드 | `tx_key` | `raw_logs` (`list`) | `MCI`(채널↔내부)와 `EAI`(내부↔내부·대외)를 구분해 각 DB에서 `100/400`(1세트) + `200/300`(다중) 스냅샷 조회 → `operator.add` 자동 병합 |
| **`normalize_node`** | 결정론적 코드 노드 | `raw_logs` | `logs_by_system`, `normalized_logs`, `hop_pairs` | `FLAT`(레이아웃 API) · `XML`(루트 평탄화) · `JSON` 통일 파싱 + 서버별/E2E 정렬 + **`A의 200 ↔ 인터페이스/B의 100` 홉 매칭 & 필드 Diff 계산** |
| **`viz_agent` (`viz_build_diagram` → `viz_render_html`)** | 서브그래프 1 (`VizOutputState`) | `normalized_logs`, `hop_pairs` | `flow_diagram_svg`, `flow_html` | ① 5개 서버를 세로 **직사각형 박스**로 그리고 내부에 `100 / 다중 200·300 / 400` 블록과 `200→100` 화살표(`DIFF!`·`★ROOT`) 도식화 → ② 홉 비교 빠른선택 HTML 생성 |
| **`err_agent` (`err_model` ↔ `err_wiki_tools`)** | 서브그래프 2 (ReAct) | `normalized_logs`, `wiki_rag_hits` | `wiki_rag_hits`, `error_analysis` | E2E 왕복 시퀀스 기준 **최초 에러 발생 인덱스/서버/단계(예: CORE_B 400)**와 **에러 전파 경로**, 위키 RAG 유사사례를 ReAct 루프로 분석 |
| **`merge_qa`** | Fan-in 통합·인스펙터·Q&A | `flow_diagram_svg`, `flow_html`, `error_analysis`, `normalized_logs`, `messages` | `report_html`, `messages` | 클릭 가능한 SVG 도식 + 에러 분석 배지 + **화살표 클릭 시 해당 구간의 700B 헤더·`parsed_body` JSON·원문·위키 힌트를 표시하는 인터랙티브 인스펙터 HTML**을 결합하고 후속 Q&A 응답 |
| **`hitl_gate`** | HITL 승인 노드 | `tx_key`, `error_analysis`, `normalized_logs` | `board_draft` | 미해결 시 LLM이 추려낸 게시 자료 초안을 만들고 `interrupt()`로 실행을 중단해 사용자 승인 대기 |
| **`qna_board`** | 외부 연동 노드 | `board_draft` | `messages` | 사용자가 승인한 초안을 사내 질문게시판 API(또는 MCP)로 등록하고 완료 메시지 기록 |

---

## 4. `Edge` (엣지)의 4가지 패턴

엣지는 **"한 노드가 끝난 뒤 다음에 어떤 노드를 실행할지"** 결정하는 연결선입니다. 이 에이전트에서는 LangGraph의 핵심 엣지 패턴 4가지를 모두 활용합니다.

### ① 일반 엣지 (`add_edge`) — 무조건 다음 노드로 이동
```python
builder.add_edge(START, "intake_router")
builder.add_edge("invalid_date_node", END)
builder.add_edge("hitl_gate", "qna_board")
builder.add_edge("qna_board", END)
```
* 조건 없이 고정된 순서로 이동합니다.
* `START`와 `END`는 그래프의 시작과 종료를 나타내는 특수 노드입니다.

### ② 3갈래 조건부 엣지 (`add_conditional_edges`) — 조기 차단 vs 브로드캐스트 vs Q&A
```python
def route_entry(state: LogAgentState) -> Literal["invalid_date_node", "broadcast_mcp", "merge_qa"]:
    if state.get("normalized_logs") and state.get("is_today_guid"):
        return "merge_qa"
    if not state.get("is_today_guid"):
        return "invalid_date_node"
    return "broadcast_mcp"

builder.add_conditional_edges(
    "intake_router",
    route_entry,
    {
        "invalid_date_node": "invalid_date_node",
        "broadcast_mcp": "broadcast_mcp",
        "merge_qa": "merge_qa",
    },
)
```
* **조기 차단(Fail-fast)**: 오늘 날짜가 아니거나 GUID가 누락된 요청은 `broadcast_mcp`로 넘어가지 않고 `invalid_date_node` → `END`로 즉시 종료됩니다.

### ③ 서버별 MCP 정적 Fan-out & Fan-in (왜 `Send` 대신 이 방식을 썼나요?)
```python
mcp_node_names = []
for spec in MCP_SERVER_SPECS:
    node_name = spec["node"]
    mcp_node_names.append(node_name)
    builder.add_node(node_name, make_mcp_node(spec))
    builder.add_edge("broadcast_mcp", node_name)      # 4개 MCP 서버로 동시 병렬 Fan-out

builder.add_edge(mcp_node_names, "normalize_node")    # 4개 모두 끝나면 Fan-in (operator.add 병합)
```
* **`Send`(동적 Fan-out)와 비교**:
  * `Send`는 실행 시점에 워커를 복제하므로 `draw_mermaid_png()` 그림에 대표 노드 1개만 보입니다.
  * 반면 **서버별 MCP 노드를 `for` 루프로 등록하는 정적 Fan-out**은 `MCP_SERVER_SPECS` 리스트만 관리하면 코드가 깔끔하면서도, **`StateGraph` 그림에 `mcp_channel`, `mcp_interface`, `mcp_core_a`, `mcp_core_b`가 모두 병렬 박스로 펼쳐져** 구조가 한눈에 들어옵니다.
* **합치기는 `Reducer`가 담당**: 4개 MCP 노드는 각자 `[자기 로그]`만 반환하고, `raw_logs: Annotated[list[UnifiedLog], operator.add]`가 4개 결과를 자동으로 합쳐 `normalize_node`로 넘깁니다.

### ④ 후속 Q&A 종료 vs HITL 분기 & 병렬 서브에이전트 Fan-out / Fan-in
```python
builder.add_edge("normalize_node", "viz_agent")           # 병렬 서브에이전트 Fan-out 1
builder.add_edge("normalize_node", "err_agent")           # 병렬 서브에이전트 Fan-out 2
builder.add_edge(["viz_agent", "err_agent"], "merge_qa")  # Fan-in (둘 다 끝날 때까지 대기)
builder.add_conditional_edges("merge_qa", route_after_qa, {"hitl_gate": "hitl_gate", END: END})
```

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

## 6. `create_agent` vs 직접 조립 `StateGraph` & 하이브리드 패턴 (`xray=True`)

수업이나 빠른 프로토타입에서 자주 쓰는 **`from langchain.agents import create_agent`**도 내부적으로 LangGraph `StateGraph`를 자동 컴파일해 주므로 `.get_graph().draw_mermaid_png()`가 바로 동작합니다.

### 언제 무엇을 써야 할까요?

| 구분 | `create_agent` (고수준 자동 API) | 직접 조립 `StateGraph` | **하이브리드 (본 프로젝트 채택)** |
| :--- | :--- | :--- | :--- |
| **자동 생성 구조** | 단일 ReAct 루프 (`START → model ↔ tools → END`) | 원하는 노드·분기·병렬 흐름을 자유롭게 설계 | **바깥 뼈대 `StateGraph` + 안쪽 서브노드 `create_agent`** |
| **적합한 작업** | LLM이 도구를 자유롭게 골라가며 문제를 푸는 챗봇 | 100% 지켜야 하는 검증·병렬·순서·승인 파이프라인 | 고정 규칙(일자차단·4개 MCP 병렬·100~400 정렬) + 유연한 추론(위키 RAG 에러분석) |
| **단독 사용 한계** | 일자 차단을 프롬프트에 맡기면 누락 위험, 4개 MCP 동시 브로드캐스트 보장 어려움 | 모든 단순 도구 루프까지 일일이 엣지를 짜야 함 | 두 방식의 장점만 결합 |

### `get_graph(xray=True)`로 양쪽 서브그래프 내부까지 한눈에 보기
* **`viz_agent`**(`viz_build_diagram` → `viz_render_html`)와 **`err_agent`**(`err_model` ↔ `err_wiki_tools`)를 모두 서브그래프로 장착한 뒤:
  * `graph.get_graph().draw_mermaid_png()` → 두 서브에이전트가 각각 **박스 1개씩** 요약되어 표시
  * `graph.get_graph(xray=True).draw_mermaid_png()` → **도식화·HTML 서브그래프와 ReAct 에러분석 서브그래프 내부까지 통째로 펼쳐져** 표시!
* 실제 API 키를 붙일 때는 Mock `err_subgraph`를 **`create_agent(model=..., tools=[search_wiki_rag], system_prompt=...)`** 5줄로 교체해 그대로 장착하면 됩니다.

---

## 7. 실전 프로토타입 구현 반영 사항 (LLM · 인터럽트 레이어 · 성능 최적화)

로컬 웹 앱(`run_web.py`)에는 이론 설계에서 한 단계 더 나아가 실전 운영 패턴까지 반영되어 있습니다.

### 7.1 결정론적 코드 vs 실제 Claude LLM 역할 분리 (`src/agent/llm.py`)
* **결정론적 코드로 유지**: `intake_router`(정규식·당일 검증), 5대 MCP 호출, `normalize_node`(100개 필드 오프셋 파싱·정렬·Diff), `viz_agent`(직사각형 SVG/HTML 생성). LLM에 맡기면 환각·지연·깨짐이 생기는 영역입니다.
* **실제 Claude LLM 연결 (3곳)**:
  1. `err_model` (`err_agent` 내부): 최초 에러 + `200↔100` Diff + 위키 RAG를 종합한 근본 원인 진단
  2. `merge_qa` & `/api/chat/stream`: 24건 로그·100개 전문 필드 스냅샷을 근거로 자유 멀티턴 Q&A 응답
  3. `hitl_gate`: 대화 맥락을 요약해 질문게시판 제목·본문 초안 생성
* `.env`에 `ANTHROPIC_API_KEY`가 없으면 규칙 기반 Mock 응답으로 자동 폴백합니다.

### 7.2 HITL 인터럽트 레이어 상세 동작 (`interrupt()` ↔ `Command(resume=...)`)
```mermaid
sequenceDiagram
    participant User as 사용자 (Web UI)
    participant API as FastAPI (/api/chat/stream, /api/hitl/resume)
    participant Graph as LangGraph (MemorySaver)
    participant Board as 사내 질문게시판 / 위키 RAG

    User->>API: "해결이 안 되네 질문게시판에 올려줘"
    API->>Graph: ainvoke(messages, thread_id)
    Graph->>Graph: intake_router → merge_qa → hitl_gate (Claude 초안 생성)
    Graph-->>API: __interrupt__ (실행 일시정지 + draft 반환)
    API-->>User: 인라인 HITL 승인 카드 렌더링 (제목·본문 수정 가능)
    alt 사용자가 승인 클릭
        User->>API: POST /api/hitl/resume (approved=true, 수정된 draft)
        API->>Graph: ainvoke(Command(resume=draft), thread_id)
        Graph->>Board: POST /board/posts (게시글 등록 + 위키 자동 인덱싱)
        Board-->>User: 등록 완료 URL 및 위키 반영 안내
    else 사용자가 취소 클릭
        User->>API: POST /api/hitl/resume (approved=false)
        API->>Graph: ainvoke(Command(resume={"cancelled": true}), thread_id)
        Graph-->>User: 등록 취소 안내 후 대화 유지
    end
```
* **현재 적용 위치**: 외부 쓰기(Write) 액션인 `hitl_gate`(질문게시판 등록 직전) 1곳
* **추후 확장 가능 위치**: ① 어제 이전 아카이브 DB 조회 승인, ② 계좌/고객명 마스킹 해제 승인, ③ 장애 거래 재처리·롤백 실행 전 승인

### 7.3 토큰 최적화 & Langfuse 관측 아키텍처 (`src/agent/llm.py`, `src/agent/observability.py`)
1. **Checkpointer State 재사용 (0 MCP 호출)**: `thread_id`의 `MemorySaver`에 저장된 `normalized_logs`·`hop_pairs`·`error_analysis`를 재사용하므로 후속 질문 시 5대 MCP와 파싱을 다시 돌리지 않습니다.
2. **2-Tier 컨텍스트 분리 (100~300필드 토큰 폭발 방지)**:
   * **Tier 1 (고정 캐시 Prefix)**: TSV 타임라인(`idx|seq|srv|step#call|from>to|tx|fmt|ms|err`) + Diff 감지 홉만 상세 나열 + 핵심 17개 업무 필드만 SystemMessage에 고정 (`cache_control: ephemeral` → 후속 턴 프롬프트 캐시 히트 90% 할인)
   * **Tier 2 (0-토큰 마이크로 검색)**: 나머지 83개 전문 필드(MAC, 차변/대변계정, 원장파티션, 잔여한도, 인증서 등)는 `select_relevant_fields_for_query()`가 질문 키워드와 `FIELD_META`를 코드로 매칭해 **필요한 필드만** User Turn에 동적 주입 → System 캐시를 깨지 않고도 100개 전체 필드 질의 정확도 100% 유지!
3. **슬라이딩 윈도우 히스토리 압축 & 출력 토큰 예산 통제**: 최근 4개 메시지(과거 AI 답변 280자 트림)만 전달하고, 역할별 `max_tokens`(`err_agent` 420 / `Q&A` 550 / `HITL` 450)를 제한해 불필요한 출력 낭비를 막습니다.
4. **동일 세션 새 GUID 리셋 리듀서 (`merge_or_reset_logs`)**: 같은 `thread_id`에서 다른 GUID를 조회하면 `intake_router`가 `[{"__reset__": True}]` 마커를 반환해 기존 `raw_logs`를 초기화합니다 (`src/schemas.py`).
5. **Langfuse 관측 훅 & 실시간 토큰 텔레메트리**:
   * `src/agent/observability.py`의 `build_langfuse_callbacks(session_id=thread_id, ...)`가 `RunnableConfig["callbacks"]`에 자동 연결됩니다.
   * 추후 `.env`에 `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`를 넣고 `pip install langfuse`만 실행하면 코드 수정 없이 Langfuse 대시보드에서 **세션별 트레이스 · 노드별 레이턴시 · 캐시 히트율 · 비용(USD)**을 모니터링할 수 있습니다.
   * Langfuse 미연동 상태에서도 Anthropic 응답의 실제 `usage_metadata`를 추출해 웹 채팅 각 응답 하단에 `in / cache / out` 토큰 수치를 실시간 표시합니다.
6. **도식 iframe 리로드 차단 & 모델 이원화**: 후속 Q&A 시 `report_updated: false`로 우측 도식·인스펙터 상태를 유지하고, 상단 드롭다운에서 **`⚡ Haiku 5.5`**(빠름/저비용) ↔ **`✦ Sonnet 4.6`**(정밀)을 즉시 전환합니다.

---

## 8. 실무 운영 전환 체크리스트

프로토타입을 실제 사내 운영 환경으로 전환할 때 교체할 항목입니다.

1. **`intake_router`**: 사내 표준 타임존(`Asia/Seoul`) 고정 및 공휴일/영업일 예외 규칙이 필요하면 확장
2. **`mcp_channel` ~ `mcp_core_b`**: Mock stdio MCP 대신 각 서버별 실제 운영 MCP 엔드포인트 연결 (`MCP_SERVER_SPECS`에 새 서버 추가 시 자동 확장)
3. **`normalize_node`**: 실제 사내 전문 레이아웃 메타 API 연동 및 EUC-KR/UTF-8 바이트 오프셋 슬라이싱 적용
4. **`err_agent`**: 인메모리 위키 검색 대신 VectorDB(Chroma/FAISS/PGVector) 하이브리드 RAG Retriever 연결
5. **`Checkpointer`**: 프로토타입 `MemorySaver` → 영속 저장소(`SqliteSaver` 또는 `PostgresSaver`)로 교체
6. **보안/권한 고도화**: 계좌번호·고객명 PII 마스킹, 사내 SSO/RBAC, 감사 로그 적재
