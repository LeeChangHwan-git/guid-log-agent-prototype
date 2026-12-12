"""Mock 사내 주변 인프라 API 서버 (FastAPI):
1. 전문 레이아웃 메타 서버 API (/layouts/{tx_code}/{msg_type}) — FLAT 바이트 오프셋 정의 제공
2. 질문게시판 위키 RAG 검색 API (/wiki/search) — 과거 장애사례 검색
3. 사내 질문게시판 등록 API (/board/posts) — HITL 승인 게시글 등록 & 즉시 위키 재인덱싱(선순환)
"""

from datetime import datetime
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Mock Platform APIs (Layout + Wiki RAG + QnA Board)")

# 1. 거래코드별 FLAT 전문 바이트/문자 레이아웃 정의 (거래코드 + REQ/RES)
FLAT_LAYOUTS: dict[tuple[str, str], list[dict]] = {
    ("TRX001", "REQ"): [
        {"name": "txCode", "start": 0, "length": 6, "type": "str", "desc": "거래코드"},
        {"name": "amount", "start": 6, "length": 10, "type": "int", "desc": "이체금액"},
        {"name": "currency", "start": 16, "length": 3, "type": "str", "desc": "통화코드"},
        {"name": "actionDetail", "start": 19, "length": 20, "type": "str", "desc": "처리액션상세"},
    ],
    ("TRX001", "RES"): [
        {"name": "txCode", "start": 0, "length": 6, "type": "str", "desc": "거래코드"},
        {"name": "resultOrErrCode", "start": 6, "length": 10, "type": "str", "desc": "결과/에러코드"},
        {"name": "statusFlag", "start": 16, "length": 3, "type": "str", "desc": "상태플래그(OK/NG)"},
        {"name": "detailMessage", "start": 19, "length": 20, "type": "str", "desc": "응답상세메시지"},
    ],
    ("TRX002", "REQ"): [
        {"name": "txCode", "start": 0, "length": 6, "type": "str", "desc": "거래코드"},
        {"name": "amount", "start": 6, "length": 10, "type": "int", "desc": "조회대상금액"},
        {"name": "currency", "start": 16, "length": 3, "type": "str", "desc": "통화코드"},
        {"name": "actionDetail", "start": 19, "length": 20, "type": "str", "desc": "한도조회구분"},
    ],
    ("TRX002", "RES"): [
        {"name": "txCode", "start": 0, "length": 6, "type": "str", "desc": "거래코드"},
        {"name": "resultOrErrCode", "start": 6, "length": 10, "type": "str", "desc": "결과/에러코드"},
        {"name": "statusFlag", "start": 16, "length": 3, "type": "str", "desc": "상태플래그(OK/NG)"},
        {"name": "detailMessage", "start": 19, "length": 20, "type": "str", "desc": "한도조회결과"},
    ],
}

# 2. 사내 질문게시판 위키화 지식 베이스 (인메모리 RAG 저장소)
WIKI_DOCS: list[dict] = [
    {
        "id": "WIKI-104",
        "error_code": "ERR_9001",
        "server": "CORE_B",
        "title": "[계정계/EAI] CORE_B 400(본요청 응답) ERR_9001 원장 ROW LOCK 타임아웃 조치 가이드",
        "summary": "CORE_A의 2차 EAI 호출(TRX001)에서 EAI 200↔CORE_B 100 전문 전달 시 락 대기 옵션 또는 원장 ROW LOCK 경합(>1200ms)으로 ERR_9001 발생. CORE_A·EAI·MCI·CHANNEL로 전파되므로 최초 발생지(CORE_B 400)와 직전 EAI 200↔CORE_B 100 전문 비교를 우선 점검.",
        "resolution": "1) EAI 200 ↔ CORE_B 100 구간 Diff로 변환 필드 확인  2) CORE_B DB 락 홀더 세션 확인  3) 중복 출금 방지 거래상태 조회 후 재처리",
    },
    {
        "id": "WIKI-089",
        "error_code": "ERR_5002",
        "server": "EAI",
        "title": "[EAI] XML 전문 변환 파싱 실패 시 확인 체크리스트",
        "summary": "채널에서 내려온 특수문자(&, <) 이스케이프 누락 시 EAI 100→200 구간에서 파싱 에러 발생.",
        "resolution": "채널 인코딩 필터 및 EAI 매핑 테이블 확인",
    },
]

# 3. 사내 질문게시판 등록 글 저장소
BOARD_POSTS: list[dict] = []


class BoardPostRequest(BaseModel):
    title: str
    tx_key: str
    error_summary: dict
    selected_steps: list[str]
    author: str = "guid-log-agent"


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "wiki_count": len(WIKI_DOCS), "board_count": len(BOARD_POSTS)}


@app.get("/layouts/{tx_code}/{msg_type}")
def get_flat_layout(tx_code: str, msg_type: str) -> dict:
    key = (tx_code.upper(), msg_type.upper())
    fields = FLAT_LAYOUTS.get(key)
    if not fields:
        raise HTTPException(status_code=404, detail=f"Layout not found for {key}")
    return {"tx_code": key[0], "msg_type": key[1], "fields": fields}


@app.get("/wiki/search")
def search_wiki(error_code: str = "", server: str = "") -> dict:
    hits = []
    for doc in WIKI_DOCS:
        score = 0
        if error_code and doc["error_code"].upper() == error_code.upper():
            score += 2
        if server and doc["server"].upper() == server.upper():
            score += 1
        if score > 0:
            hits.append({**doc, "relevance_score": score})
    hits.sort(key=lambda x: x["relevance_score"], reverse=True)
    return {"query": {"error_code": error_code, "server": server}, "hits": hits}


@app.post("/board/posts")
def create_board_post(req: BoardPostRequest) -> dict:
    post_id = f"QNA-{len(BOARD_POSTS) + 1:04d}"
    post = {
        "post_id": post_id,
        "url": f"http://intranet.qna.local/posts/{post_id}",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        **req.model_dump(),
    }
    BOARD_POSTS.append(post)

    # 선순환: 질문게시판에 등록된 이슈를 위키 지식 베이스에도 즉시 인덱싱!
    WIKI_DOCS.append({
        "id": f"WIKI-{post_id}",
        "error_code": req.error_summary.get("error_code") or "UNKNOWN",
        "server": req.error_summary.get("error_server") or "UNKNOWN",
        "title": req.title,
        "summary": f"질문게시판 신규 등록 이슈 ({req.tx_key}): {req.error_summary.get('error_message', '')}",
        "resolution": "담당자 답변 대기 중",
    })
    return {"status": "created", "post": post, "wiki_indexed": True}


@app.get("/board/posts")
def list_board_posts() -> dict:
    return {"count": len(BOARD_POSTS), "posts": BOARD_POSTS}
