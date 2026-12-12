# GUID 거래 로그 대응 에이전트 프로토타입 (LangChain · LangGraph)

사내 분산 거래 환경에서 36자리 `GUID` 식별자로 당일 거래 여부를 검증한 뒤, 여러 서버와 인터페이스계의 로그를 수집·정규화·시각화하고 에러 원인 분석 및 후속 Q&A·질문게시판 에스컬레이션까지 수행하는 **LangGraph `StateGraph` 기반 AI 에이전트 프로토타입** 설계 저장소입니다.

---

## 주요 구성

```text
guid-log-agent-prototype/
├── README.md                              # 프로젝트 개요 및 빠른 시작
├── guid_log_agent_langgraph.ipynb         # Google Colab 실행용 LangGraph StateGraph 프로토타입
├── docs/
│   ├── requirements-and-architecture.md   # 사내 로그 현황 · 기능 요건 · 통일 스키마 · 시스템 아키텍처
│   └── langgraph-stategraph-guide.md      # State · Reducer · Node · Edge · Send · HITL 상세 해설
└── diagrams/
    ├── guid-log-agent-workflow.html       # Archify 인터랙티브 LangGraph StateGraph 워크플로우
    ├── guid-log-agent-workflow.json       # 워크플로우 Archify IR 소스
    ├── guid-log-agent-arch.html           # Archify 인터랙티브 전체 시스템 아키텍처 맵
    └── guid-log-agent-arch.json           # 아키텍처 Archify IR 소스
```

---

## 핵심 흐름 요약

```mermaid
flowchart LR
    U["사용자 자연어 채팅<br/>InputState: messages"] --> R{"진입 · 일자 라우터<br/>GUID 추출 및 일자==오늘"}
    R -->|"일자 불일치 / 형식오류"| ERR["에러 응답 노드<br/>invalid_date_node → END"]
    R -->|"오늘 GUID 33자"| B0["broadcast_mcp<br/>정적 병렬 Fan-out"]
    B0 --> M1["mcp_channel<br/>JSON"]
    B0 --> M2["mcp_interface<br/>XML"]
    B0 --> M3["mcp_core_a<br/>FLAT"]
    B0 --> M4["mcp_core_b<br/>FLAT"]
    M1 -->|"operator.add"| N["파싱 · 복합정렬 코드 노드<br/>FLAT/XML/JSON + 서버별 100·200·300·400 + E2E 왕복정렬"]
    M2 -->|"operator.add"| N
    M3 -->|"operator.add"| N
    M4 -->|"operator.add"| N
    N -->|"병렬 Fan-out 1"| V["시각화 서브그래프<br/>SVG 시퀀스 도식화 → HTML 조립"]
    N -->|"병렬 Fan-out 2"| E["에러분석 서브에이전트<br/>표준에러 + 위키 RAG"]
    V --> M["통합 HTML 빌더 & Q&A<br/>Fan-in / add_messages"]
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
   - API 키 없이 바로 `get_graph(xray=True).draw_mermaid_png()`(바깥 `StateGraph` + 안쪽 `viz_agent` SVG·HTML 서브그래프 + `err_agent` ReAct 서브그래프 전개) 및 4단계 채팅 테스트 실행 가능

---

## Archify 인터랙티브 다이어그램 보기

`diagrams/` 폴더의 `.html` 파일은 별도 서버 없이 브라우저에서 바로 열 수 있습니다.
* **`diagrams/guid-log-agent-workflow.html`**: LangGraph `StateGraph` 노드·엣지·일자 검증 예외 분기·서브에이전트 워크플로우
* **`diagrams/guid-log-agent-arch.html`**: 전체 시스템 컴포넌트(MCP, 레이아웃 서버, 위키 RAG, 질문게시판) 구성도
* 각 노드를 클릭하면 LangGraph 역할 설명과 상·하류 경로 추적(Trace)을 확인할 수 있습니다.
