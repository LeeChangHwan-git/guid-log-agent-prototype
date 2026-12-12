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
│   │   ├── llm.py                         # Anthropic Claude (ChatAnthropic) 연동 + 미설정 시 Mock 폴백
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
* **좌측 AI 채팅 패널**: GUID 입력 → 데이터 기반 후속 Q&A (`200↔100 Diff` 비교, 서버별 상세, 지연 구간, 에러 전파/위키 조치) → 미해결 시 **인라인 HITL 수정·승인·취소 카드**
* **우측 실시간 도식화 캔버스**: **채팅 접기(`⤢ 도식 크게`, `⌘B`)·드래그 리사이저·마우스 줌/팬**으로 도식을 크게 볼 수 있으며, 노드·`DIFF!` 클릭 시 **100개 필드 전용 슬라이드 인스펙터**(실시간 검색 · 7개 카테고리 필터 · 빈 값 숨기기 · 차이만 보기 · 넓게 보기)가 열립니다.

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
