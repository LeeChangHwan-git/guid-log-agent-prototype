"""사내 실제 5계층 토폴로지(CHANNEL → MCI → CORE_A → EAI → CORE_B) Mock 로그 DB.

핵심 도메인 규칙 반영:
- 실제 금융권 표준전문과 동일하게 개별부 100개 필드(JSON/XML/FLAT) 직렬화
- 인터페이스 2종 분리:
  * MCI: 채널(단말·무인공과금기·인터넷뱅킹·스마트뱅킹) ↔ 내부 서버
  * EAI: 내부 서버 ↔ 내부 서버, 내부 서버 ↔ 대외기관
- 로그 4단계(100~400) 의미:
  * 100 / 400: 최초 서버로 들어온 본 요청(100)과 최종 응답(400) — 거래당 1세트
  * 200 / 300: 서버가 내보낸 요청(200)과 그 응답(300) — 여러 번 호출 가능(call_seq=1, 2, ...)
- 송수신 홉 짝(hop_id):
  * A의 200 ↔ MCI/EAI/B의 100 (요청 전달 짝 — 장애 시 100개 필드 중 변경·누락 2건 Diff 감지!)
  * B의 400 ↔ EAI/MCI/A의 300 (응답 반환 짝)
"""

from datetime import datetime
from typing import Literal

from src.mocks.telegram_spec import build_body_dict, encode_flat, encode_json, encode_xml
from src.schemas import STEP_LABELS, UnifiedLog

SYSTEM_ROLES: dict[str, Literal["CHANNEL", "MCI", "EAI", "INTERNAL", "EXTERNAL"]] = {
    "CHANNEL": "CHANNEL",
    "MCI": "MCI",
    "CORE_A": "INTERNAL",
    "EAI": "EAI",
    "CORE_B": "INTERNAL",
}


def _make_log(
    *,
    tx_key: str,
    seq_no: int,
    call_seq: int,
    hop_id: str,
    step_code: Literal[100, 200, 300, 400],
    source_system: str,
    from_system: str,
    to_system: str,
    tx_code: str,
    sec: str,
    elapsed_ms: int,
    error_code: str | None,
    error_message: str | None,
    body_format: Literal["FLAT", "XML", "JSON"],
    raw_body: str,
) -> UnifiedLog:
    today_iso = datetime.now().strftime("%Y-%m-%d")
    direction: Literal["INBOUND", "OUTBOUND"] = "INBOUND" if step_code in (100, 400) else "OUTBOUND"
    msg_type: Literal["REQ", "RES"] = "REQ" if step_code in (100, 200) else "RES"
    return {
        "guid": f"{tx_key}{seq_no:03d}",
        "tx_key": tx_key,
        "seq_no": seq_no,
        "call_seq": call_seq,
        "hop_id": hop_id,
        "step_code": step_code,
        "step_label": STEP_LABELS[step_code],
        "source_system": source_system,
        "system_role": SYSTEM_ROLES[source_system],
        "from_system": from_system,
        "to_system": to_system,
        "direction": direction,
        "msg_type": msg_type,
        "tx_code": tx_code,
        "timestamp": f"{today_iso}T10:15:{sec}",
        "elapsed_ms": elapsed_ms,
        "error_code": error_code,
        "error_message": error_message,
        "body_format": body_format,
        "raw_body": raw_body,
        "parsed_body": {},
    }


def query_server_db(server_name: str, tx_key: str) -> list[UnifiedLog]:
    """서버별 DB에서 앞 33자리 tx_key로 100개 필드 표준전문 스냅샷을 조회합니다."""
    is_normal = tx_key.endswith("99")
    today_iso = datetime.now().strftime("%Y-%m-%d")

    err_code = None if is_normal else "ERR_9001"
    err_root_msg = None if is_normal else "원장 계좌 ROW LOCK 대기 시간 초과(최초발생)"
    err_prop_msg = None if is_normal else "하위 원장 응답 타임아웃(전파)"

    common = {"ledgerDate": today_iso, "bizDate": today_iso, "valueDate": today_iso}

    # --- 100개 필드 전문 payload 생성 (모든 홉 일관성 유지, 장애 시 EAI 200→CORE_B 100만 2개 필드 Diff!) ---
    # Hop 1 & 2: CHANNEL → MCI → CORE_A (본요청 TRX001)
    req_main = build_body_dict(**common, txCode="TRX001", actionDetail="REQ_TRANSFER", detailMessage="INIT_TRANSFER_REQ")

    # Hop 3 & 4: CORE_A → EAI → CORE_B (하위호출 #1 한도조회 TRX002)
    req_limit = build_body_dict(**common, txCode="TRX002", actionDetail="CHECK_LIMIT_BEFORE", detailMessage="LIMIT_INQUIRY_REQ")
    res_limit = build_body_dict(
        **common,
        txCode="TRX002",
        actionDetail="CHECK_LIMIT_BEFORE",
        statusFlag="OK",
        resultOrErrCode="OK0000",
        detailMessage="LIMIT_AVAILABLE_OK",
        approvalNo="LM202612120001",
    )

    # Hop 6: CORE_A(200) → EAI(100) (하위호출 #2 원장이체 TRX001)
    req_debit_base = build_body_dict(
        **common,
        txCode="TRX001",
        actionDetail="LEDGER_DEBIT_POST",
        detailMessage="LEDGER_DEBIT_REQ",
    )

    # Hop 7: EAI(200) → CORE_B(100)
    # 정상 시: 100개 필드 100% 동일
    # 장애 시: EAI(200)가 actionDetail='LEDGER_DEBIT_LOCK' + timeoutMs=300으로 송신했으나,
    #          CORE_B(100) FLAT 레이아웃 수신 시 actionDetail='LEDGER_LOCK_300MS'로 변환되고 timeoutMs 누락! (100개 중 2건 Diff!)
    if is_normal:
        eai_out2_dict = req_debit_base
        core_b_in2_dict = req_debit_base
    else:
        eai_out2_dict = build_body_dict(
            **common,
            txCode="TRX001",
            actionDetail="LEDGER_DEBIT_LOCK",
            detailMessage="LEDGER_DEBIT_REQ",
            timeoutMs=300,
        )
        core_b_in2_dict = build_body_dict(
            **common,
            txCode="TRX001",
            actionDetail="LEDGER_LOCK_300MS",
            detailMessage="LEDGER_DEBIT_REQ",
        )

    # 응답 전문 (정상 vs 장애)
    if is_normal:
        res_debit = build_body_dict(
            **common,
            txCode="TRX001",
            actionDetail="LEDGER_DEBIT_POST",
            statusFlag="OK",
            resultOrErrCode="OK0000",
            detailMessage="LEDGER_DEBIT_OK",
            approvalNo="AP202612120099",
            availBalance=12350000,
            ledgerBalance=12350000,
        )
        res_final = build_body_dict(
            **common,
            txCode="TRX001",
            actionDetail="REQ_TRANSFER",
            statusFlag="OK",
            resultOrErrCode="OK0000",
            detailMessage="TRANSFER_DONE_OK",
            approvalNo="AP202612120099",
            availBalance=12350000,
            ledgerBalance=12350000,
        )
    else:
        res_debit = build_body_dict(
            **common,
            txCode="TRX001",
            actionDetail="LEDGER_LOCK_300MS",
            statusFlag="NG",
            resultOrErrCode="ERR_9001",
            detailMessage="DB_LOCK_WAIT_EXCEED",
            retryable="Y",
            retryCount=1,
        )
        res_final = build_body_dict(
            **common,
            txCode="TRX001",
            actionDetail="REQ_TRANSFER",
            statusFlag="NG",
            resultOrErrCode="ERR_9001",
            detailMessage="TIMEOUT_PROPAGATED",
            retryable="Y",
            retryCount=1,
        )

    db: dict[str, list[UnifiedLog]] = {
        "CHANNEL": [
            _make_log(
                tx_key=tx_key, seq_no=1, call_seq=1, hop_id="H01_CH_MCI_REQ",
                step_code=200, source_system="CHANNEL", from_system="CHANNEL", to_system="MCI",
                tx_code="TRX001", sec="01.100", elapsed_ms=10, error_code=None, error_message=None,
                body_format="JSON",
                raw_body=encode_json(req_main),
            ),
            _make_log(
                tx_key=tx_key, seq_no=1, call_seq=1, hop_id="H10_MCI_CH_RES",
                step_code=300, source_system="CHANNEL", from_system="MCI", to_system="CHANNEL",
                tx_code="TRX001", sec="02.920" if not is_normal else "01.620",
                elapsed_ms=1820 if not is_normal else 520,
                error_code=err_code, error_message=err_prop_msg,
                body_format="JSON",
                raw_body=encode_json(res_final),
            ),
        ],
        "MCI": [
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=0, hop_id="H01_CH_MCI_REQ",
                step_code=100, source_system="MCI", from_system="CHANNEL", to_system="MCI",
                tx_code="TRX001", sec="01.120", elapsed_ms=12, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("mciReq", req_main),
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=1, hop_id="H02_MCI_CA_REQ",
                step_code=200, source_system="MCI", from_system="MCI", to_system="CORE_A",
                tx_code="TRX001", sec="01.145", elapsed_ms=14, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("mciOut", req_main),
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=1, hop_id="H09_CA_MCI_RES",
                step_code=300, source_system="MCI", from_system="CORE_A", to_system="MCI",
                tx_code="TRX001", sec="02.840" if not is_normal else "01.560",
                elapsed_ms=1695 if not is_normal else 415,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=encode_xml("mciInRes", res_final),
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=0, hop_id="H10_MCI_CH_RES",
                step_code=400, source_system="MCI", from_system="MCI", to_system="CHANNEL",
                tx_code="TRX001", sec="02.880" if not is_normal else "01.590",
                elapsed_ms=1760 if not is_normal else 470,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=encode_xml("mciReply", res_final),
            ),
        ],
        "CORE_A": [
            # 본요청 100 (1개)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=0, hop_id="H02_MCI_CA_REQ",
                step_code=100, source_system="CORE_A", from_system="MCI", to_system="CORE_A",
                tx_code="TRX001", sec="01.170", elapsed_ms=15, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=encode_flat(req_main),
            ),
            # 하위호출 #1: 200 → 300 (한도조회 TRX002 — 정상)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=1, hop_id="H03_CA_EAI_REQ1",
                step_code=200, source_system="CORE_A", from_system="CORE_A", to_system="EAI",
                tx_code="TRX002", sec="01.200", elapsed_ms=11, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=encode_flat(req_limit),
            ),
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=1, hop_id="H05_EAI_CA_RES1",
                step_code=300, source_system="CORE_A", from_system="EAI", to_system="CORE_A",
                tx_code="TRX002", sec="01.340", elapsed_ms=140, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=encode_flat(res_limit),
            ),
            # 하위호출 #2: 200 → 300 (원장이체 TRX001 — 정상 또는 ERR_9001 전파)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=2, hop_id="H06_CA_EAI_REQ2",
                step_code=200, source_system="CORE_A", from_system="CORE_A", to_system="EAI",
                tx_code="TRX001", sec="01.370", elapsed_ms=16, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=encode_flat(req_debit_base),
            ),
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=2, hop_id="H08_EAI_CA_RES2",
                step_code=300, source_system="CORE_A", from_system="EAI", to_system="CORE_A",
                tx_code="TRX001", sec="02.770" if not is_normal else "01.510",
                elapsed_ms=1400 if not is_normal else 140,
                error_code=err_code, error_message=err_prop_msg,
                body_format="FLAT",
                raw_body=encode_flat(res_debit),
            ),
            # 본요청 응답 400 (1개)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=0, hop_id="H09_CA_MCI_RES",
                step_code=400, source_system="CORE_A", from_system="CORE_A", to_system="MCI",
                tx_code="TRX001", sec="02.810" if not is_normal else "01.535",
                elapsed_ms=1640 if not is_normal else 365,
                error_code=err_code, error_message=err_prop_msg,
                body_format="FLAT",
                raw_body=encode_flat(res_final),
            ),
        ],
        "EAI": [
            # 중계 #1 (TRX002 한도조회)
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H03_CA_EAI_REQ1",
                step_code=100, source_system="EAI", from_system="CORE_A", to_system="EAI",
                tx_code="TRX002", sec="01.220", elapsed_ms=9, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("eaiReq", req_limit),
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H04_EAI_CB_REQ1",
                step_code=200, source_system="EAI", from_system="EAI", to_system="CORE_B",
                tx_code="TRX002", sec="01.240", elapsed_ms=10, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("eaiOut", req_limit),
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H04B_CB_EAI_RES1",
                step_code=300, source_system="EAI", from_system="CORE_B", to_system="EAI",
                tx_code="TRX002", sec="01.300", elapsed_ms=60, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("eaiRes", res_limit),
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H05_EAI_CA_RES1",
                step_code=400, source_system="EAI", from_system="EAI", to_system="CORE_A",
                tx_code="TRX002", sec="01.320", elapsed_ms=100, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("eaiReply", res_limit),
            ),
            # 중계 #2 (TRX001 원장이체)
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H06_CA_EAI_REQ2",
                step_code=100, source_system="EAI", from_system="CORE_A", to_system="EAI",
                tx_code="TRX001", sec="01.390", elapsed_ms=12, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("eaiReq", req_debit_base),
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H07_EAI_CB_REQ2",
                step_code=200, source_system="EAI", from_system="EAI", to_system="CORE_B",
                tx_code="TRX001", sec="01.410", elapsed_ms=14, error_code=None, error_message=None,
                body_format="XML",
                raw_body=encode_xml("eaiOut", eai_out2_dict),
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H07B_CB_EAI_RES2",
                step_code=300, source_system="EAI", from_system="CORE_B", to_system="EAI",
                tx_code="TRX001", sec="02.710" if not is_normal else "01.470",
                elapsed_ms=1300 if not is_normal else 60,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=encode_xml("eaiRes", res_debit),
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H08_EAI_CA_RES2",
                step_code=400, source_system="EAI", from_system="EAI", to_system="CORE_A",
                tx_code="TRX001", sec="02.740" if not is_normal else "01.490",
                elapsed_ms=1350 if not is_normal else 100,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=encode_xml("eaiReply", res_debit),
            ),
        ],
        "CORE_B": [
            # 처리 #1 (TRX002 한도조회 — 정상)
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=1, hop_id="H04_EAI_CB_REQ1",
                step_code=100, source_system="CORE_B", from_system="EAI", to_system="CORE_B",
                tx_code="TRX002", sec="01.255", elapsed_ms=8, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=encode_flat(req_limit),
            ),
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=1, hop_id="H04B_CB_EAI_RES1",
                step_code=400, source_system="CORE_B", from_system="CORE_B", to_system="EAI",
                tx_code="TRX002", sec="01.285", elapsed_ms=30, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=encode_flat(res_limit),
            ),
            # 처리 #2 (TRX001 원장이체 — 장애 시 최초발생!)
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=2, hop_id="H07_EAI_CB_REQ2",
                step_code=100, source_system="CORE_B", from_system="EAI", to_system="CORE_B",
                tx_code="TRX001", sec="01.425", elapsed_ms=11, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=encode_flat(core_b_in2_dict),
            ),
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=2, hop_id="H07B_CB_EAI_RES2",
                step_code=400, source_system="CORE_B", from_system="CORE_B", to_system="EAI",
                tx_code="TRX001", sec="02.680" if not is_normal else "01.455",
                elapsed_ms=1255 if not is_normal else 30,
                error_code=err_code, error_message=err_root_msg,
                body_format="FLAT",
                raw_body=encode_flat(res_debit),
            ),
        ],
    }
    return db.get(server_name, [])
