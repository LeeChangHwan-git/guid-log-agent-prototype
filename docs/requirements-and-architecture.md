# 요건 정의 및 시스템 아키텍처 설계서

본 문서는 사내 분산 거래 환경에서 `GUID` 기반으로 당일 거래 여부를 검증한 뒤 로그를 조회·시각화·분석하고, 미해결 이슈를 질문게시판으로 에스컬레이션하는 **LangChain · LangGraph 에이전트 프로토타입**의 현황, 기능 요건, 데이터 스키마, 아키텍처 설계를 정리합니다.

---

## 1. 현재 사내 거래 로그 환경

1. **거래 식별자 (`GUID`, 36자)**
   - 앞 **33자리 (`tx_key`)**: 거래 전체를 관통하는 고유 영문/숫자 식별자
     - `0..5` (6자): 시스템/채널 프리픽스 (예: `SYS001`)
     - **`6..13` (8자, `guid[6:14]`)**: **거래 일자 (`YYYYMMDD`)** — 당일 조회 검증 기준
     - `14..32` (19자): 고유 일련 식별부
   - 뒤 **3자리 (`seq_no`, `guid[33:36]`)**: 거래가 서버·인터페이스를 거치며 증가하는 순번(경로번호)
2. **분산 시스템 토폴로지 & 인터페이스계 2종 분리 (`MCI` vs `EAI`)**
   - **`MCI` (Multi-Channel Integration)**: 최초 **채널**(단말, 무인공과금기, 인터넷뱅킹, 스마트뱅킹 등)에서 **내부 서버로 들어올 때** 경유하는 인터페이스
   - **`EAI` (Enterprise Application Integration)**: **서로 다른 내부 서버 간** (`CORE_A ↔ CORE_B`) 또는 **내부 서버 ↔ 대외기관 간** 통신 시 경유하는 인터페이스
   - 기본 흐름 예: `CHANNEL(스마트뱅킹)` → **`MCI`** → `CORE_A(업무서버)` → **`EAI`** → `CORE_B(계정계 원장)` (각 서버·인터페이스가 자신의 로컬 DB에 로그 개별 저장)
3. **로그 스냅샷 및 표준전문 스펙 (`100~400` 4단계 & `200↔100` 비교 규칙)**
   - **`100` / `400` (본 요청 · 본 응답 — 거래 구간당 항상 1세트)**:
     - `100` (`IN_REQ`): 최초 서버로 들어온 본 요청 (1개)
     - `400` (`IN_RES`): 본 요청에 대한 최종 응답 (1개)
   - **`200` / `300` (외부/하위 요청 · 응답 — 여러 개 존재 가능, `0..N`세트)**:
     - `200` (`OUT_REQ`): 서버에서 다른 서버/인터페이스로 내보낸 요청 (`call_seq = 1, 2, ...`)
     - `300` (`OUT_RES`): 내보낸 요청에 대한 응답 (`call_seq = 1, 2, ...`)
   - **구간 간 송수신 짝 매칭 (`A의 200` = `인터페이스/B의 100`)**:
     - `A → 인터페이스(MCI/EAI) → B` 구조에서 `A`의 `200` 전문이 인터페이스의 `100` 전문이 되며, 요청 구간 장애 시 **`200`과 `100`의 필드를 비교(Diff)**하여 변환 누락·매핑 오류를 추적합니다.
   - 모든 로그는 **700바이트 공통 표준전문 헤더** + **`FLAT` / `XML` / `JSON` 개별부**로 구성되며, `FLAT` 레이아웃 정의는 별도 **레이아웃 저장 서버(API)**에서 조회합니다.

---

## 2. 핵심 기능 요건 (프로토타입 범위)

| 번호 | 기능 영역 | 상세 요건 |
| :--- | :--- | :--- |
| **요건 0** | **자연어 GUID 추출 & 일자 검증 라우터** | 유저는 채팅창에 자연어 문장(`InputState.messages` 단일 입력, 예: `"SYS00120261212... 에러 분석해줘"`)만 입력. `intake_router`가 문장에서 36자 GUID를 자동 추출해 `guid[6:14]`(`YYYYMMDD`)가 **에이전트 서버의 오늘 날짜**인지 검증. 누락·불일치 시 MCP 조회를 차단하고 `invalid_date_node`로 에러 안내 후 즉시 종료(`END`). 오늘 날짜가 맞을 때만 MCP 브로드캐스트로 넘김 |
| **요건 1** | **분산 MCP 브로드캐스트 로그 수집** | 일자 검증을 통과한 GUID에서 앞 **33자리(`tx_key`)**를 추출해 등록된 **모든 서버·인터페이스 MCP**에 병렬 조회 요청을 보내고 통일된 양식으로 수집 *(GUID만으로는 경유 서버를 사전 판단할 수 없으므로 전체 브로드캐스트)* |
| **요건 2** | **개별부 통일 파싱 · 정렬 · `200↔100` 홉 매칭** | `FLAT`(레이아웃 API) · `XML`(파서 루트 평탄화) · `JSON` 개별부를 통일 JSON(`parsed_body`)으로 변환 후, 서버별 `100 / 다중 200·300 / 400` 정렬 + E2E 타임라인 정렬 + **송신 `200` ↔ 수신 `100` (및 `400` ↔ `300`) 홉 매칭 & 필드 Diff 계산** 수행 |
| **요건 3** | **병렬 서브에이전트 (직사각형 도식화 + 에러분석)** | ① **시각화 서브에이전트(`viz_agent`)**: 각 서버/인터페이스(`CHANNEL · MCI · CORE_A · EAI · CORE_B`)를 **직사각형 박스**로 표시하고 내부에 `100 / 다중 200·300 / 400` 블록을 배치, `200→100` 화살표와 `★ROOT`·`DIFF!` 배지를 클릭 가능하게 도식화<br>② **에러분석 서브에이전트(`err_agent`)**: 최초 장애 지점·전파 경로·`200↔100` 차이 구간·**위키 RAG** 검색 결과를 결합해 원인 추론 |
| **요건 4** | **인터랙티브 통합 HTML + 멀티턴 대화 + HITL 게시판 등록** | SVG 시퀀스 도식 + 최초 에러 분석·위키 힌트 + **각 화살표 클릭 시 해당 시점의 700B 헤더·통일 `parsed_body` JSON·원문을 즉시 보여주는 JSON 인스펙터**를 단일 인터랙티브 HTML로 통합 제공. 상태를 유지하며 후속 Q&A 진행, 미해결 시 **HITL(`interrupt`) 승인** 후 사내 질문게시판 등록 |

> **프로토타입 범위 외(고도화 단계 분리)**: 개인정보·계좌번호 마스킹, 세밀한 접근 권한 제어(RBAC) 등은 프로토타입 동작 검증 이후 고도화 단계에서 MCP/게시 게이트 계층에 추가합니다.

---

## 3. 통일 로그 양식 (`UnifiedLog` 스키마)

각 서버·인터페이스 MCP 서버가 공통으로 반환해야 하는 표준 로그 스키마입니다.

```python
from typing import Literal, TypedDict

class UnifiedLog(TypedDict):
    # [700B 표준전문 헤더 필수 필드]
    guid: str                                  # 36자 전체 (0..5 프리픽스 + 6..13 YYYYMMDD + 14..32 키 + 33..35 순번)
    tx_key: str                                # 앞 33자 공통 거래키 (브로드캐스트 조회 키)
    seq_no: int                                # 뒤 3자 경로번호 (구간 순번)
    step_code: Literal[100, 200, 300, 400]     # 100:수신요청, 200:송신요청, 300:송신응답, 400:수신응답
    step_label: str                            # 사람이 읽기 쉬운 단계 라벨
    source_system: str                         # 로그를 기록한 주체 서버/인터페이스명 (예: EAI)
    from_system: str                           # 실제 전문 출발지 (화살표 시작)
    to_system: str                             # 실제 전문 목적지 (화살표 끝)
    direction: Literal["INBOUND", "OUTBOUND"]  # 수신(100,400) / 송신(200,300) 구분
    msg_type: Literal["REQ", "RES"]            # 요청(100,200) / 응답(300,400) 구분
    tx_code: str                               # 거래코드 (FLAT 레이아웃 API 조회 키)
    timestamp: str                             # 처리시각 (ISO-8601)
    elapsed_ms: int | None                     # 처리 소요시간(ms)
    error_code: str | None                     # 표준 에러코드
    error_message: str | None                  # 표준 에러메시지

    # [개별부(Body)]
    body_format: Literal["FLAT", "XML", "JSON"]
    raw_body: str                              # 원문 스냅샷
    parsed_body: dict                          # 정규화 노드가 채우는 통일 JSON 객체
```

---

## 4. 핵심 아키텍처 설계 포인트

### 4.1 단일 채팅 입력(`InputState`) & 진입 일자 검증 가드 (`intake_router` → `invalid_date_node`)
* **단일 입력 원칙**: 외부(사용자)가 넘기는 입력은 오직 자연어 채팅 `messages` 하나뿐입니다(`StateGraph(LogAgentState, input_schema=InputState)`). `intake_router`가 마지막 메시지에서 36자 GUID(정규식/LLM)와 후속 의도("게시판에 올려줘" 등)를 직접 추출해 내부 `LogAgentState` 필드를 채워 나갑니다.
* **조기 차단(Fail-fast)**: 전체 서버 MCP에 브로드캐스트 조회를 날리기 전에 당일 거래가 아닌 요청(과거 일자 DB 미보관 건 또는 GUID 누락)을 입구에서 차단해 불필요한 DB 부하와 LLM 비용을 방지합니다.
* **규칙**: 추출된 `guid[6:14]` (`YYYYMMDD`)를 에이전트 서버 날짜(`datetime.now().strftime("%Y%m%d")`)와 비교하여 일치하지 않으면 `invalid_date_node`로 분기해 명확한 에러 메시지와 함께 `END`합니다. (이미 조회된 세션의 후속 질문은 검증을 생략하고 Q&A로 직행)

### 4.2 개별부 파싱 & 2단계 복합 정렬 (`normalize_node` — 결정론적 코드 노드)
* **개별부 파싱**: 수백 바이트 고정길이(`FLAT`)나 긴 `XML`을 LLM에 맡기지 않고 코드 노드가 처리합니다.
  * `FLAT`: `tx_code`로 **레이아웃 메타 서버 API** 조회(캐싱) → 바이트 오프셋 슬라이싱 → JSON
  * `XML`: `xmltodict` 등 표준 파서로 JSON 변환 / `JSON`: 그대로 파싱
* **왜 경로번호(`seq_no`)만 소팅하면 안 되나요?**
  * 한 거래가 `CHANNEL(1) → EAI(2) → CORE_A(3) → CORE_B(4)`를 왕복할 때, 예를 들어 **EAI(2)**는 `100(수신요청) → 200(송신요청) → [하위 서버 처리] → 300(송신응답) → 400(수신응답)` 4개 스냅샷을 남깁니다.
  * 단순히 `seq_no`로만 정렬하면 어느 서버가 보낸 요청·응답인지와 왕복 호출 스택(Call Stack)이 섞여 시퀀스 그림을 정확히 그릴 수 없습니다.
* **2단계 복합 정렬 설계**:
  1. **서버별(`source_system`) 그룹 정렬 (`logs_by_system`)**: 각 서버 내부를 `(seq_no, step_code, timestamp)` 순으로 묶어 `100 → 200 → 300 → 400` 짝을 추적
  2. **전체 E2E 왕복 시퀀스 정렬 (`normalized_logs`)**:
     * 요청(`100`, `200`): `(0, +seq_no, step_code)` — 진입 방향 (`CHANNEL → EAI → CORE_A → CORE_B`)
     * 응답(`300`, `400`): `(1, -seq_no, step_code)` — 복귀 방향 (`CORE_B → CORE_A → EAI → CHANNEL`)
  * 이 덕분에 시각화 서브에이전트는 정확한 화살표(`from_system → to_system`)를 그릴 수 있고, 에러분석 서브에이전트는 **최초 장애 발생 지점(`CORE_B 400`)**과 **에러 전파 경로(`CORE_B → CORE_A → EAI → CHANNEL`)**를 정확히 구분합니다.

### 4.3 병렬 서브에이전트 (Fan-out / Fan-in) & `create_agent` 하이브리드 전략
* 정규화 완료 직후 **시각화 서브에이전트**(`flow_html`)와 **에러분석 서브에이전트**(`error_analysis`)를 동시에 실행합니다.
* **병렬 서브그래프 2종 & 인터랙티브 통합 뷰어 구성**:
  * **서브에이전트 1 (`viz_agent` 서브그래프)**: `viz_build_diagram`(정상·에러 전 구간을 클릭 가능한 SVG 왕복 시퀀스로 도식화, 최초 에러 `★ROOT`·전파 강조) → `viz_render_html`(서버별 `100→200→300→400` 요약 HTML 생성)
  * **서브에이전트 2 (`err_agent` 서브그래프)**: `err_model ↔ err_wiki_tools` ReAct 루프 (`create_agent`로 교체 가능)로 최초 장애 지점(`first_error_idx`), 전파 경로, 위키 RAG 힌트 도출
  * **Fan-in 통합 (`merge_qa`)**: 다이어그램 상단 에러 원인 배지와 **각 화살표 클릭 시 해당 전문의 700B 헤더 + 통일 `parsed_body` JSON + 원문 + 위키 힌트를 표시하는 인터랙티브 JSON 인스펙터**를 단일 HTML로 결합
  * **고정 구간 (`StateGraph`)**: 당일 GUID 일자 차단, 4개 MCP 동시 브로드캐스트, `100/200/300/400` 복합 정렬, HITL 승인은 100% 결정론적으로 강제합니다.
* 두 서브에이전트는 서로 다른 `State` 키에 결과를 기록하므로 상태 충돌이 없으며, 둘 다 완료되는 시점에 `merge_qa` 노드로 합류(Fan-in)해 단일 통합 HTML을 생성합니다.

### 4.4 질문게시판 위키화(RAG)와 지식 선순환 (Knowledge Flywheel)
1. **분석 시**: 에러분석 서브에이전트가 사내 질문게시판을 위키화한 **Vector DB(RAG)**에서 동일 에러코드·거래코드의 과거 해결 사례를 검색해 분석 정확도를 높입니다.
2. **미해결 시**: LLM이 추려낸 자료(GUID, 장애 구간, 에러 요약, 핵심 전문 스냅샷, 시도한 분석)를 사용자에게 보여주고 **HITL 승인** 후 질문게시판에 등록합니다.
3. **축적**: 게시판에 담당자 답변이 달리면 다시 위키 RAG에 인덱싱되어 다음 장애 대응의 근거가 됩니다.

---

## 5. 시스템 아키텍처 개요

```mermaid
flowchart TB
    User(["운영자 · 개발자"]) -->|"GUID · Q&A · 승인"| UI["채팅 · HTML 뷰어"]

    subgraph Runtime["에이전트 런타임 (LangChain · LangGraph)"]
        UI -->|"실행 · HITL 재개"| Core["LangGraph StateGraph 코어<br/>일자 검증 라우터 · 브로드캐스트 · 정규화 · 병합"]
        Core -.->|"GUID 일자 != 오늘"| DateErr["일자 불일치 에러 응답<br/>invalid_date_node"]
        Core <-->|"세션 · 중단점 저장"| Ckpt[("State Checkpointer")]
        Core -->|"병렬 Fan-out 1"| Viz["시각화 서브에이전트"]
        Core -->|"병렬 Fan-out 2"| Err["에러분석 서브에이전트"]
    end

    subgraph Internal["사내 거래 로그 · 메타 계층 (MCI / EAI 분리)"]
        Core -->|"33자 병렬 Fan-out"| MCP1["mcp_channel (채널 JSON)"]
        Core -->|"33자 병렬 Fan-out"| MCP2["mcp_mci (채널↔내부 MCI XML)"]
        Core -->|"33자 병렬 Fan-out"| MCP3["mcp_core_a (내부서버 A FLAT)"]
        Core -->|"33자 병렬 Fan-out"| MCP4["mcp_eai (내부↔내부·대외 EAI XML)"]
        Core -->|"33자 병렬 Fan-out"| MCP5["mcp_core_b (계정계 B FLAT)"]
        MCP1 --> IfDB[("채널 · MCI/EAI 로그 DB")]
        MCP2 --> IfDB
        MCP4 --> IfDB
        MCP3 --> CoreDB[("업무 서버별 로그 DB")]
        MCP5 --> CoreDB
        Core -->|"FLAT 레이아웃 API"| Layout["전문 레이아웃 서버"]
    end

    subgraph Knowledge["지식화 · 에스컬레이션 계층"]
        Err -.->|"유사 장애 RAG 검색"| Wiki[("질문게시판 위키 RAG")]
        Core -->|"HITL 승인 등록"| Board["사내 질문게시판"]
        Board -.->|"위키화 인덱싱 선순환"| Wiki
    end
```

* 인터랙티브 버전은 [`diagrams/guid-log-agent-arch.html`](../diagrams/guid-log-agent-arch.html)에서 확인하실 수 있습니다.

---

## 6. 표준전문 100개 필드 대응 UI & Web 워크스페이스 설계

금융권 실거래 표준전문(700B 헤더 + 개별부 약 100개 필드)을 쾌적하게 조회·대화하기 위해 아래 UX 구성을 프로토타입(`src/web/`, `src/agent/html_renderer.py`, `src/mocks/telegram_spec.py`)에 반영했습니다.

| 영역 | 구현 내용 |
|---|---|
| **100개 필드 Mock 스펙** | `핵심`(10) · `채널`(14) · `계좌/고객`(18) · `금액/한도`(16) · `인증/FDS`(14) · `원장/회계`(14) · `제어/추적`(14) 총 100개 필드를 `FLAT`(1,018B) · `XML` · `JSON` 3종 포맷으로 무손실 직렬화·파싱 |
| **전체 캔버스 도식화** | 인스펙터를 슬라이드-오버 드로어로 분리해 기본 100% 전체 폭 확보 + 드래그 이동 · `Ctrl+휠` 줌 · `맞춤`/`1:1` · 채팅 접기(`⤢ 도식 크게`, `⌘B`) + 드래그 리사이저 |
| **100필드 전용 인스펙터** | 실시간 검색(필드명·한글설명·값), 7개 카테고리 필터 칩, `빈 값 숨김`, 값 원클릭 복사, `⤢ 넓게` 광폭 테이블, **`200↔100 Diff` 탭 기본 `차이만 보기` ON** (100개 중 변경·누락 필드만 즉시 노출) |
| **실시간 Claude 채팅 & HITL** | `/api/chat/stream` SSE 스트리밍 + Anthropic Prompt Caching + 상단 모델 전환(`⚡ Haiku 5.5` / `✦ Sonnet 4.6`) + 인라인 HITL 승인/수정/취소 카드 + 한글 IME 조합 입력 가드 |
