# GUID 거래 로그 대응 에이전트 프로토타입 (LangChain · LangGraph)

사내 분산 거래 환경에서 36자리 `GUID` 식별자로 당일 거래 여부를 검증한 뒤, 여러 서버와 인터페이스계의 로그를 수집·정규화·시각화하고 에러 원인 분석 및 후속 Q&A·질문게시판 에스컬레이션까지 수행하는 **LangGraph `StateGraph` 기반 AI 에이전트 프로토타입** 설계 저장소입니다.

---

## 주요 구성

```text
guid-log-agent-prototype/
├── README.md                              # 프로젝트 개요 및 빠른 시작
├── requirements.txt                       # 로컬 실행 의존성 (langgraph, mcp, fastapi, xmltodict 등)
├── run_demo.py                            # 원클릭 CLI E2E 테스트 (5대 Mock MCP + FastAPI + HTML 생성)
├── run_web.py                             # 모던 2-Pane Agent Web UI 통합 서버 실행기 (기본 :8000)
├── guid_log_agent_langgraph.ipynb         # Google Colab 실행용 LangGraph StateGraph 프로토타입
├── src/
│   ├── schemas.py                         # UnifiedLog, InputState, LogAgentState, merge_or_reset_logs
│   ├── mocks/
│   │   ├── telegram_spec.py               # 실제 표준전문 100개 필드 명세 & FLAT/XML/JSON 일관 인코더
│   │   ├── mock_db.py                     # 5개 서버(CHANNEL/MCI/CORE_A/EAI/CORE_B) 100필드 스냅샷 DB
│   │   ├── mcp_log_server.py              # 공식 MCP SDK 기반 서버별 Mock MCP 서버 (stdio)
│   │   └── mock_platform_api.py           # FastAPI Mock 서버 (FLAT 레이아웃 API · 위키 RAG · 질문게시판)
│   ├── agent/
│   │   ├── llm.py                         # 2-Tier 토큰 최적화 · Prompt Caching · 스트리밍 Claude 연동
│   │   ├── observability.py               # Langfuse CallbackHandler + 실시간 토큰/캐시/비용 계측
│   │   ├── mcp_client.py                  # 공식 MCP ClientSession 비동기 호출기
│   │   ├── parsers.py                     # FLAT(HTTP 레이아웃 API) · XML(xmltodict) · JSON 결정론적 파서
│   │   ├── html_renderer.py               # 직사각형 서버박스 · 200↔100 Diff · JSON 인스펙터 HTML 생성기
│   │   └── graph.py                       # LangGraph StateGraph 오케스트레이터 & 병렬 서브그래프
│   └── web/
│       ├── server.py                      # 통합 FastAPI 서버 (채팅/HITL API + Mock 플랫폼 API 내장)
│       └── index.html                     # 모던 2-Pane AI 워크스페이스 UI (좌: 채팅/HITL · 우: 실시간 HTML 도식화)
├── docs/
│   ├── requirements-and-architecture.md   # 사내 로그 현황 · 기능 요건 · 통일 스키마 · 시스템 아키텍처
│   └── langgraph-stategraph-guide.md      # State · Reducer · Node · Edge · Fan-out · HITL 상세 해설
└── diagrams/
    ├── guid-log-agent-workflow.html       # Archify 인터랙티브 LangGraph StateGraph 워크플로우
    ├── guid-log-agent-workflow.json       # 워크플로우 Archify IR 소스
    ├── guid-log-agent-arch.html           # Archify 인터랙티브 전체 시스템 아키텍처 맵
    └── guid-log-agent-arch.json           # 아키텍처 Archify IR 소스
```

---

## 로컬에서 바로 실행하기

### 1) 모던 2-Pane Agent Web UI (채팅 + 실시간 도식화 HTML + 인라인 HITL)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# (선택) 실제 Claude 연결 시 .env 생성 (미설정 시 규칙 기반 Mock 폴백)
cp .env.example .env
# .env 파일에 ANTHROPIC_API_KEY 입력 후 실행
.venv/bin/python run_web.py
```

브라우저에서 **`http://127.0.0.1:8000`** 으로 접속하면 아래 기능을 바로 체험할 수 있습니다:
* **원클릭 예시 GUID 4종** (오늘 장애 거래 / 오늘 정상 거래 / 어제 날짜 차단 / GUID 누락 테스트)
* **좌측 AI 채팅 패널**: GUID 입력 → 저장된 State 기반 실시간 SSE 스트리밍 후속 Q&A(TTFT ~0.6초, 상단에서 `⚡ Haiku 5.5` / `✦ Sonnet 4.6` 전환) → 미해결 시 **인라인 HITL 인터럽트 승인 카드**(제목·본문 수정 후 승인/취소)
* **우측 실시간 도식화 캔버스**: **채팅 접기(`⤢ 도식 크게`, `⌘B`)·드래그 리사이저·마우스 줌/팬**으로 도식을 크게 볼 수 있으며, 노드·`DIFF!` 클릭 시 **100개 필드 전용 슬라이드 인스펙터**(실시간 검색 · 7개 카테고리 필터 · 빈 값 숨기기 · 차이만 보기 · 넓게 보기)가 열립니다.

---

## 핵심 설계 포인트 (나중에 참고할 아키텍처 요약)

### 1) 실제 LLM 호출 구간 vs 결정론적 코드 구간
실무 금융 에이전트에서는 정확도와 비용·속도를 위해 역할을 명확히 나눕니다:
* **결정론적 코드 (LLM 미사용)**: `intake_router`(일자 검증), 5대 MCP 병렬 조회, `normalize_node`(100개 필드 FLAT/XML/JSON 파싱·100~400 정렬·`200↔100` Diff), `viz_agent`(직사각형 SVG/HTML 렌더링) — 환각 없이 100% 정확·고속 처리
* **실제 Claude LLM (`src/agent/llm.py`)**:
  1. `err_agent`: 최초 장애 + `200↔100` Diff + 위키 RAG를 종합한 근본 원인 진단
  2. `merge_qa` & `/api/chat/stream`: 수집된 24건 로그·100개 전문 필드 기반 자유 멀티턴 Q&A (`.env`에 `ANTHROPIC_API_KEY`가 없으면 Mock 모드로 자동 폴백)
  3. `hitl_gate`: 대화 맥락과 장애 근거를 정리한 질문게시판 제목·본문 초안 작성

### 2) 후속 질문이 빠른 이유 (재조회 없음 + SSE + Prompt Caching)
* **MCP 재호출 0회**: `MemorySaver` 체크포인터가 `thread_id`별로 조회된 `normalized_logs`·`hop_pairs`·`error_analysis`·`report_html`을 유지합니다. 새 36자 GUID가 없는 후속 질문은 5대 MCP와 파싱을 건너뛰고 저장된 State를 그대로 재사용합니다.
* **도식 유지**: 후속 Q&A 응답은 `report_updated: false`로 내려가므로 우측 도식화 iframe과 열어둔 100필드 인스펙터·줌 상태가 리로드되지 않습니다.
* **실시간 SSE 스트리밍 + Anthropic Prompt Caching**: `/api/chat/stream`이 토큰을 실시간 전송(TTFT ~0.6초)하고, 24건 로그 + 기준 100필드 + 최종/장애 차분 필드에 `cache_control: ephemeral`을 적용해 연속 대화 속도와 토큰 비용을 절감합니다.
* **동일 세션 새 GUID 리셋**: 같은 대화방에서 다른 GUID를 조회하면 커스텀 리듀서(`merge_or_reset_logs`)가 이전 로그를 깨끗이 초기화합니다.

### 3) HITL 인터럽트 레이어 (`interrupt()` + `Command(resume=...)`)
* 현재 외부 쓰기(Write) 액션인 **질문게시판 등록 직전(`hitl_gate`)**에 LangGraph 공식 `interrupt()`가 걸려 있습니다.
* 사용자가 `📌 게시판 등록` 요청 → Claude 초안 생성 → **`interrupt()`에서 그래프 일시정지** → 웹 UI에 인라인 수정·승인 카드 표시 → 승인 시 `POST /api/hitl/resume`이 `Command(resume=draft)`로 그래프를 재개해 `qna_board`가 게시글 등록 + 위키 RAG 자동 인덱싱을 완료합니다 (취소 시 `{"cancelled": True}`로 안전 종료).
* 추후 고도화 시 **과거 일자 아카이브 조회 승인**, **개인정보 마스킹 해제 승인**, **자동 재처리 실행 전 승인** 등에도 동일한 `interrupt()` 패턴을 확장할 수 있습니다.

### 4) 토큰 최적화 & Langfuse 관측 설계 (`src/agent/llm.py`, `src/agent/observability.py`)
실무 거래(100~300개 필드 × 다중 서버)에서 토큰 폭발을 막기 위해 4단계 최적화와 Langfuse 즉시 연동 훅을 적용했습니다:
* **2-Tier 컨텍스트 분리 (입력 토큰 대폭 절감)**:
  * **Tier 1 (고정 캐시 Prefix)**: 24건 로그를 초압축 TSV로 변환 + Diff가 있는 홉만 상세 나열 + **핵심 17개 업무 필드**만 기본 포함 (`cache_control: ephemeral`로 매 턴 100% 바이트 동일 → 캐시 히트 극대화)
  * **Tier 2 (0-토큰 마이크로 검색)**: 나머지 83개 필드(예: MAC 주소, 차변계정과목, 원장파티션, 잔여한도 등)는 질문 키워드와 `FIELD_META`를 0-토큰으로 매칭해 **해당 질문에 필요한 소수 필드만** 현재 User Turn에 동적 주입 (System 캐시 무효화 없음!)
* **히스토리 슬라이딩 윈도우 & 역할별 출력 예산**: 최근 4개 메시지만 유지(과거 AI 답변 280자 트림) + `err_agent`(420) / `Q&A`(550) / `HITL`(450) `max_tokens` 통제
* **Langfuse 즉시 연동 + 실시간 토큰 텔레메트리**: `.env`에 `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY`만 넣으면(`pip install langfuse`) 모든 LangGraph 트레이스·노드별 스팬·토큰/비용이 Langfuse로 자동 전송되며, 키가 없어도 채팅 UI 각 응답에 실제 `in / cache / out` 토큰 수가 실시간 표시됩니다.

### 2) 원클릭 CLI E2E 자동 검증 (5대 Mock MCP + FastAPI + HTML 파일 생성)

```bash
.venv/bin/python run_demo.py
```

실행하면 Mock Platform API(`127.0.0.1:18080`)와 **5대 Mock MCP 서버(`CHANNEL`, `MCI`, `CORE_A`, `EAI`, `CORE_B`)**를 실제로 연동해 4개 시나리오(어제 GUID 차단 → 오늘 장애 거래 24건/12홉 · `200↔100` Diff · 직사각형 박스 HTML 생성 → 후속 Q&A & HITL 게시판 등록/위키 재인덱싱 → 오늘 정상 거래 분석)를 검증하고 `output/report_*.html`을 생성합니다.

---

## 핵심 흐름 요약

```mermaid
flowchart LR
    U["사용자 자연어 채팅<br/>InputState: messages"] --> R{"진입 · 일자 라우터<br/>GUID 추출 및 일자==오늘"}
    R -->|"일자 불일치 / 형식오류"| ERR["에러 응답 노드<br/>invalid_date_node → END"]
    R -->|"오늘 GUID 33자"| B0["broadcast_mcp<br/>5대 MCP 정적 Fan-out"]
    B0 --> M1["mcp_channel<br/>채널 JSON"]
    B0 --> M2["mcp_mci<br/>채널↔내부 MCI"]
    B0 --> M3["mcp_core_a<br/>내부서버 A"]
    B0 --> M4["mcp_eai<br/>내부↔내부·대외 EAI"]
    B0 --> M5["mcp_core_b<br/>계정계 B"]
    M1 -->|"operator.add"| N["파싱 · 복합정렬 · 200↔100 Diff<br/>100/400 1세트 · 200/300 다중 · 홉 매칭"]
    M2 -->|"operator.add"| N
    M3 -->|"operator.add"| N
    M4 -->|"operator.add"| N
    M5 -->|"operator.add"| N
    N -->|"병렬 Fan-out 1"| V["시각화 서브그래프<br/>직사각형 서버박스 + 100~400 + 화살표"]
    N -->|"병렬 Fan-out 2"| E["에러분석 서브에이전트<br/>최초에러·전파·위키 RAG"]
    V --> M["인터랙티브 HTML 통합 & Q&A<br/>에러배지 + 200↔100 Diff + JSON 인스펙터"]
    E --> M
    R -->|"후속 질문"| M
    M -->|"해결 완료"| OUT["통합 HTML & 답변"]
    M -->|"미해결 시"| H["HITL 자료승인 게이트<br/>interrupt"]
    H -->|"승인 후 재개"| B["질문게시판 등록"]
```

---

## 문서 바로가기

1. **[요건 및 시스템 아키텍처 설계서](docs/requirements-and-architecture.md)**
   - 사내 거래 로그 환경(GUID 36자 및 `[6:14]` 거래일자 구조, 700B 표준헤더 + 개별부)
   - 최초 요청 GUID 당일 일자 검증 라우터 (`invalid_date_node` 에러 분기)
   - 통일 로그 스키마(`UnifiedLog`) 및 `FLAT` · `XML` · `JSON` 결정론적 정규화 전략
   - 병렬 서브에이전트, 질문게시판 위키 RAG 선순환, HITL 승인 설계
2. **[LangGraph `StateGraph` 핵심 개념 해설서](docs/langgraph-stategraph-guide.md)**
   - **기초 용어 정리**(`InputState` · `StateGraph` · `State` · `Node` · `Edge` · `Conditional Edge` · `Reducer` · `Fan-out/Fan-in` · `Checkpointer` · `HITL`)
   - **`create_agent` vs 직접 조립 `StateGraph` 비교** 및 **하이브리드 패턴(`get_graph(xray=True)`)** 상세 해설
3. **[Google Colab 실행 노트북](guid_log_agent_langgraph.ipynb)**
   - API 키 없이 바로 `get_graph(xray=True).draw_mermaid_png()`, **정상·에러 전 구간 클릭 시 JSON/에러분석 인스펙터가 열리는 인터랙티브 SVG HTML**, 4단계 채팅 테스트 실행 가능

---

## Archify 인터랙티브 다이어그램 보기

`diagrams/` 폴더의 `.html` 파일은 별도 서버 없이 브라우저에서 바로 열 수 있습니다.
* **`diagrams/guid-log-agent-workflow.html`**: LangGraph `StateGraph` 노드·엣지·일자 검증 예외 분기·서브에이전트 워크플로우
* **`diagrams/guid-log-agent-arch.html`**: 전체 시스템 컴포넌트(MCP, 레이아웃 서버, 위키 RAG, 질문게시판) 구성도
* 각 노드를 클릭하면 LangGraph 역할 설명과 상·하류 경로 추적(Trace)을 확인할 수 있습니다.
