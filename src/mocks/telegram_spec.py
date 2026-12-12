"""사내 표준전문 100개 필드 레이아웃 명세 & FLAT/XML/JSON 일관 인코더.

실제 금융권 표준전문(개별부 약 100개 필드)을 재현하여:
- FLAT (CORE_A, CORE_B): 고정 길이 오프셋 기반 100개 필드 직렬화 & 메타 API 제공
- XML  (MCI, EAI): 동일 100개 필드 태그 직렬화 (장애 시나리오에서 EAI 200→CORE_B 100만 2개 필드 차이 발생)
- JSON (CHANNEL): 동일 100개 필드 JSON 직렬화
- UI 인스펙터에서 카테고리 필터 / 실시간 검색 / 빈 값 숨기기 / 차이점만 보기(2/100)를 실전처럼 검증 가능
"""

from __future__ import annotations

import html
import json
from typing import Any

# (필드명, 길이, 타입, 카테고리, 한글설명, 기본값)
# 주의: FLAT/XML/JSON 파싱 결과가 100% 동일하도록 숫자형(int)과 문자열(str)을 명확히 구분합니다.
FIELD_SPECS: list[tuple[str, int, str, str, str, Any]] = [
    # 1. 핵심 / 결과 (10개)
    ("txCode", 8, "str", "핵심", "거래코드", "TRX001"),
    ("amount", 12, "int", "핵심", "거래금액", 500000),
    ("currency", 4, "str", "핵심", "통화코드", "KRW"),
    ("actionDetail", 24, "str", "핵심", "처리액션상세", "REQ_TRANSFER"),
    ("statusFlag", 4, "str", "핵심", "상태플래그", "OK"),
    ("resultOrErrCode", 12, "str", "핵심", "결과/에러코드", "OK0000"),
    ("detailMessage", 28, "str", "핵심", "응답상세메시지", "NORMAL_READY"),
    ("approvalNo", 16, "str", "핵심", "승인번호", ""),
    ("retryable", 4, "str", "핵심", "재시도가능여부", "N"),
    ("txPurposeCd", 8, "str", "핵심", "거래목적코드", "P_TRNS"),
    # 2. 채널 / 단말 (14개)
    ("channelCode", 16, "str", "채널", "채널구분", "SMART_BANKING"),
    ("channelSubType", 10, "str", "채널", "채널세부유형", "APP_IOS"),
    ("deviceType", 10, "str", "채널", "단말유형", "MOBILE"),
    ("appVersion", 10, "str", "채널", "앱버전", "v4.18.2"),
    ("osType", 12, "str", "채널", "OS버전", "iOS-18.3"),
    ("clientIp", 16, "str", "채널", "클라이언트IP", "10.24.118.42"),
    ("macAddr", 18, "str", "채널", "단말MAC", "A4:83:E7:2B:91:0F"),
    ("sessionId", 20, "str", "채널", "세션식별자", "SES-2026-9A8F12C"),
    ("terminalNo", 10, "str", "채널", "단말번호", "TRM-0412"),
    ("branchCode", 8, "str", "채널", "취급점코드", "BR-0102"),
    ("tellerNo", 8, "str", "채널", "취급자번호", "TLR-009"),
    ("screenId", 12, "str", "채널", "화면ID", "SCR_TRF_01"),
    ("mediaCode", 8, "str", "채널", "매체코드", "MED_MB"),
    ("localeCode", 6, "str", "채널", "언어코드", "ko-KR"),
    # 3. 계좌 / 고객 (18개)
    ("custNo", 12, "str", "계좌/고객", "고객번호", "C900182341"),
    ("custType", 8, "str", "계좌/고객", "고객구분", "INDIV"),
    ("custGrade", 8, "str", "계좌/고객", "고객등급", "VIP_A"),
    ("withdrawBankCd", 6, "str", "계좌/고객", "출금은행코드", "BK088"),
    ("withdrawAcctNo", 18, "str", "계좌/고객", "출금계좌번호", "110-345-678901"),
    ("withdrawAcctType", 10, "str", "계좌/고객", "출금계좌종류", "SAVINGS"),
    ("withdrawHolderNm", 12, "str", "계좌/고객", "출금예금주명", "HONG_GD"),
    ("depositBankCd", 6, "str", "계좌/고객", "입금은행코드", "BK004"),
    ("depositAcctNo", 18, "str", "계좌/고객", "입금계좌번호", "204-882-109344"),
    ("depositAcctType", 10, "str", "계좌/고객", "입금계좌종류", "CHECKING"),
    ("depositHolderNm", 12, "str", "계좌/고객", "입금예금주명", "KIM_CS"),
    ("cmsCode", 12, "str", "계좌/고객", "CMS코드", ""),
    ("memoSender", 16, "str", "계좌/고객", "보내는분표시", "HONG_PAY"),
    ("memoReceiver", 16, "str", "계좌/고객", "받는분표시", "RENT_DEC"),
    ("acctStatusCd", 8, "str", "계좌/고객", "계좌상태", "ACTIVE"),
    ("kycLevel", 6, "str", "계좌/고객", "KYC등급", "KYC_3"),
    ("amlRiskGrade", 6, "str", "계좌/고객", "AML위험등급", "LOW"),
    ("dormantYn", 4, "str", "계좌/고객", "휴면계좌여부", "N"),
    # 4. 금액 / 수수료 / 한도 (16개)
    ("feeAmount", 8, "int", "금액/한도", "이체수수료", 0),
    ("feeExemptionCd", 10, "str", "금액/한도", "수수료면제사유", "VIP_FREE"),
    ("taxAmount", 8, "int", "금액/한도", "세금금액", 0),
    ("netAmount", 12, "int", "금액/한도", "실출금금액", 500000),
    ("fxRate", 10, "str", "금액/한도", "적용환율", "1.0000"),
    ("fxApplyDate", 10, "str", "금액/한도", "환율적용일", ""),
    ("dailyLimitAmt", 12, "int", "금액/한도", "1일이체한도", 50000000),
    ("dailyUsedAmt", 12, "int", "금액/한도", "1일기사용액", 1200000),
    ("dailyRemainAmt", 12, "int", "금액/한도", "1일잔여한도", 48800000),
    ("onceLimitAmt", 12, "int", "금액/한도", "1회이체한도", 10000000),
    ("monthlyUsedAmt", 12, "int", "금액/한도", "월누적이체액", 4500000),
    ("availBalance", 12, "int", "금액/한도", "출금가능잔액", 12850000),
    ("ledgerBalance", 12, "int", "금액/한도", "원장잔액", 12850000),
    ("holdAmount", 10, "int", "금액/한도", "지급정지금액", 0),
    ("overdraftLimit", 10, "int", "금액/한도", "마이너스한도", 0),
    ("minBalanceAmt", 10, "int", "금액/한도", "최소유지잔액", 0),
    # 5. 인증 / 보안 / FDS (14개)
    ("authMethod", 12, "str", "인증/FDS", "인증수단", "FIN_CERT"),
    ("otpVerifyYn", 4, "str", "인증/FDS", "OTP검증여부", "Y"),
    ("certType", 12, "str", "인증/FDS", "인증서종류", "CLOUD_CERT"),
    ("certSerialNo", 16, "str", "인증/FDS", "인증서일련번호", "CRT-88412A9C"),
    ("pinRetryCnt", 4, "int", "인증/FDS", "비밀번호오류횟수", 0),
    ("bioAuthYn", 4, "str", "인증/FDS", "생체인증여부", "Y"),
    ("arsAuthYn", 4, "str", "인증/FDS", "ARS추가인증", "N"),
    ("fdsScore", 6, "int", "인증/FDS", "FDS위험점수", 12),
    ("fdsDecisionCd", 8, "str", "인증/FDS", "FDS판정코드", "PASS"),
    ("fdsRuleId", 12, "str", "인증/FDS", "FDS적용룰ID", "FDS-R001"),
    ("e2eEncYn", 4, "str", "인증/FDS", "구간암호화여부", "Y"),
    ("signHashVal", 18, "str", "인증/FDS", "전자서명해시", "SHA256-7F3A19E0B2"),
    ("fraudAlertYn", 4, "str", "인증/FDS", "이상거래경보", "N"),
    ("whitelistYn", 4, "str", "인증/FDS", "지정단말여부", "Y"),
    # 6. 원장 / 회계 / 대외 (14개)
    ("ledgerDate", 10, "str", "원장/회계", "원장기산일", "2026-12-12"),
    ("bizDate", 10, "str", "원장/회계", "영업일자", "2026-12-12"),
    ("valueDate", 10, "str", "원장/회계", "가치일자", "2026-12-12"),
    ("accountingUnit", 8, "str", "원장/회계", "회계단위", "AU-KR01"),
    ("glDebitCd", 10, "str", "원장/회계", "차변계정과목", "GL-110201"),
    ("glCreditCd", 10, "str", "원장/회계", "대변계정과목", "GL-210405"),
    ("journalSeqNo", 12, "str", "원장/회계", "분개일련번호", "JRN-0092184"),
    ("orgTxDate", 10, "str", "원장/회계", "원거래일자", ""),
    ("orgGuidKey", 16, "str", "원장/회계", "원거래GUID", ""),
    ("cancelFlag", 4, "str", "원장/회계", "취소거래구분", "N"),
    ("reconcileKey", 16, "str", "원장/회계", "대사키", "REC-261212-881"),
    ("extInstCd", 10, "str", "원장/회계", "대외기관코드", "KFTC-001"),
    ("kftcMsgNo", 12, "str", "원장/회계", "금결원전문번호", "KF-0200-881"),
    ("settlementCycle", 8, "str", "원장/회계", "정산주기", "T_PLUS_0"),
    # 7. 제어 / 추적 / 예비 (14개)
    ("syncMode", 8, "str", "제어/추적", "동기처리방식", "SYNC"),
    ("priorityCd", 6, "str", "제어/추적", "처리우선순위", "HIGH"),
    ("charsetCd", 8, "str", "제어/추적", "문자셋", "UTF-8"),
    ("compressYn", 4, "str", "제어/추적", "압축여부", "N"),
    ("encryptAlg", 10, "str", "제어/추적", "암호화알고리즘", "AES256GCM"),
    ("routingKey", 14, "str", "제어/추적", "라우팅키", "RT-CORE-B-01"),
    ("partitionId", 8, "str", "제어/추적", "원장파티션ID", "PART-04"),
    ("nodeHostNm", 16, "str", "제어/추적", "처리노드호스트", "was-prod-02a"),
    ("workerThreadId", 12, "str", "제어/추적", "워커스레드", "wrk-pool-17"),
    ("retryCount", 4, "int", "제어/추적", "현재재시도횟수", 0),
    ("maxRetryCnt", 4, "int", "제어/추적", "최대재시도횟수", 3),
    ("slaTargetMs", 6, "int", "제어/추적", "SLA목표(ms)", 1000),
    ("filler01", 8, "str", "제어/추적", "예비필드1", ""),
    ("filler02", 8, "str", "제어/추적", "예비필드2", ""),
]

# 인스펙터 UI에서 필드별 메타(카테고리·한글설명) 조회용 딕셔너리 (timeoutMs 추가 포함)
FIELD_META: dict[str, dict[str, str]] = {
    name: {"category": cat, "desc": desc, "type": ftype}
    for name, _length, ftype, cat, desc, _default in FIELD_SPECS
}
FIELD_META["timeoutMs"] = {"category": "제어/추적", "desc": "EAI 원장 락 타임아웃(ms)", "type": "int"}


def build_flat_layout_fields() -> list[dict]:
    """FIELD_SPECS로부터 시작 오프셋이 자동 계산된 100개 FLAT 레이아웃 정의를 생성합니다."""
    fields: list[dict] = []
    offset = 0
    for name, length, ftype, cat, desc, _default in FIELD_SPECS:
        fields.append({
            "name": name,
            "start": offset,
            "length": length,
            "type": ftype,
            "category": cat,
            "desc": desc,
        })
        offset += length
    return fields


def build_body_dict(**overrides: Any) -> dict[str, Any]:
    """100개 기본 표준전문 필드에 거래/구간별 오버라이드를 적용해 dict를 생성합니다."""
    data: dict[str, Any] = {name: default for name, _l, _t, _c, _d, default in FIELD_SPECS}
    data.update(overrides)
    return data


def encode_flat(values: dict[str, Any]) -> str:
    """100개 필드를 고정 길이 FLAT 문자열로 직렬화합니다."""
    chunks: list[str] = []
    for name, length, ftype, _cat, _desc, default in FIELD_SPECS:
        val = values.get(name, default)
        if ftype == "int":
            num = int(val) if val not in ("", None) else 0
            chunks.append(f"{num:0{length}d}"[-length:])
        else:
            s = "" if val is None else str(val)
            chunks.append(s[:length].ljust(length))
    return "".join(chunks)


def encode_xml(root_tag: str, values: dict[str, Any]) -> str:
    """필드 dict를 XML 전문 문자열로 직렬화합니다 (extra 키 예: timeoutMs도 포함)."""
    tags = []
    for k, v in values.items():
        if v is None:
            continue
        tags.append(f"<{k}>{html.escape(str(v))}</{k}>")
    return f"<{root_tag}>" + "".join(tags) + f"</{root_tag}>"


def encode_json(values: dict[str, Any]) -> str:
    """필드 dict를 JSON 전문 문자열로 직렬화합니다."""
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))
