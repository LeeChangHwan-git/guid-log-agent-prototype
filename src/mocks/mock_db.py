"""사내 실제 5계층 토폴로지(CHANNEL → MCI → CORE_A → EAI → CORE_B) Mock 로그 DB.

핵심 도메인 규칙 반영:
- 인터페이스 2종 분리:
  * MCI: 채널(단말·무인공과금기·인터넷뱅킹·스마트뱅킹) ↔ 내부 서버
  * EAI: 내부 서버 ↔ 내부 서버, 내부 서버 ↔ 대외기관
- 로그 4단계(100~400) 의미:
  * 100 / 400: 최초 서버로 들어온 본 요청(100)과 최종 응답(400) — 거래당 1세트
  * 200 / 300: 서버가 내보낸 요청(200)과 그 응답(300) — 여러 번 호출 가능(call_seq=1, 2, ...)
- 송수신 홉 짝(hop_id):
  * A의 200 ↔ MCI/EAI/B의 100 (요청 전달 짝 — 장애 시 200과 100 비교 대상!)
  * B의 400 ↔ EAI/MCI/A의 300 (응답 반환 짝)
"""

from datetime import datetime
from typing import Literal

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
    """서버별 DB에서 앞 33자리 tx_key로 로그 스냅샷을 조회합니다.

    시나리오 구조:
    - CHANNEL → MCI → CORE_A (본요청 100/400 1세트)
    - CORE_A가 EAI를 통해 CORE_B로 2번 하위 호출(200/300 2세트!):
      * 호출 #1 (TRX002 한도조회): 정상 완료 (OK)
      * 호출 #2 (TRX001 원장이체):
        - tx_key 끝자리 '99' → 정상 완료
        - 그 외(기본 장애 시나리오) → EAI 변환 시 timeoutMs 매핑 축소(1500→300) + CORE_B 400에서 ERR_9001 타임아웃 최초 발생!
          (200↔100 비교 기능으로 CORE_A 200 vs EAI 100 / EAI 200 vs CORE_B 100 필드 차이를 바로 확인 가능!)
    """
    is_normal = tx_key.endswith("99")

    err_code = None if is_normal else "ERR_9001"
    err_root_msg = None if is_normal else "원장 계좌 ROW LOCK 대기 시간 초과(최초발생)"
    err_prop_msg = None if is_normal else "하위 원장 응답 타임아웃(전파)"

    core_b_res2_body = (
        "TRX0010000000000OK LEDGER_DEBIT_OK     "
        if is_normal
        else "TRX001ERR_9001  NG DB_LOCK_WAIT_EXCEED "
    )
    eai_res2_300_body = (
        "<eaiRes><txCode>TRX001</txCode><status>OK</status><detail>LEDGER_DEBIT_OK</detail></eaiRes>"
        if is_normal
        else "<eaiRes><txCode>TRX001</txCode><status>NG</status><errCode>ERR_9001</errCode><detail>DB_LOCK_WAIT_EXCEED</detail></eaiRes>"
    )
    eai_res2_400_body = (
        "<eaiReply><txCode>TRX001</txCode><status>OK</status><detail>LEDGER_DEBIT_OK</detail></eaiReply>"
        if is_normal
        else "<eaiReply><txCode>TRX001</txCode><status>NG</status><errCode>ERR_9001</errCode><detail>CORE_B_TIMEOUT</detail></eaiReply>"
    )
    core_a_res2_300_body = (
        "TRX0010000000000OK LEDGER_DEBIT_OK     "
        if is_normal
        else "TRX001ERR_9001  NG CORE_B_TIMEOUT_1320 "
    )
    core_a_res_400_body = (
        "TRX0010000000000OK TRANSFER_DONE_OK    "
        if is_normal
        else "TRX001ERR_9001  NG RETURN_ERR_TO_MCI   "
    )
    mci_res_300_body = (
        "<mciInRes><txCode>TRX001</txCode><status>OK</status><approvalNo>AP202612120099</approvalNo></mciInRes>"
        if is_normal
        else "<mciInRes><txCode>TRX001</txCode><status>NG</status><errCode>ERR_9001</errCode><msg>CORE_A_ERR_RETURN</msg></mciInRes>"
    )
    mci_res_400_body = (
        "<mciReply><txCode>TRX001</txCode><status>OK</status><approvalNo>AP202612120099</approvalNo></mciReply>"
        if is_normal
        else "<mciReply><txCode>TRX001</txCode><status>NG</status><errCode>ERR_9001</errCode><msg>TIMEOUT_PROPAGATED</msg></mciReply>"
    )
    channel_res_300_body = (
        '{"result":"SUCCESS","txCode":"TRX001","amount":500000,"approvalNo":"AP202612120099"}'
        if is_normal
        else '{"result":"FAIL","txCode":"TRX001","errCode":"ERR_9001","errMsg":"계정계 타임아웃","retryable":true}'
    )

    # 장애 시나리오에서는 EAI의 200→CORE_B 100 요청 전달 구간에서 timeoutMs/actionDetail 변화를 주어 200↔100 Diff를 체감 가능하게 구성!
    eai_out2_body = (
        "<eaiOut><txCode>TRX001</txCode><amount>500000</amount><currency>KRW</currency><actionDetail>LEDGER_DEBIT_POST</actionDetail></eaiOut>"
        if is_normal
        else "<eaiOut><txCode>TRX001</txCode><amount>500000</amount><currency>KRW</currency><actionDetail>LEDGER_DEBIT_LOCK</actionDetail><timeoutMs>300</timeoutMs></eaiOut>"
    )
    core_b_in2_body = (
        "TRX0010000500000KRWLEDGER_DEBIT_POST   "
        if is_normal
        else "TRX0010000500000KRWLEDGER_LOCK_300MS   "
    )

    db: dict[str, list[UnifiedLog]] = {
        "CHANNEL": [
            _make_log(
                tx_key=tx_key, seq_no=1, call_seq=1, hop_id="H01_CH_MCI_REQ",
                step_code=200, source_system="CHANNEL", from_system="CHANNEL", to_system="MCI",
                tx_code="TRX001", sec="01.100", elapsed_ms=10, error_code=None, error_message=None,
                body_format="JSON",
                raw_body='{"txCode":"TRX001","channel":"SMART_BANKING","amount":500000,"currency":"KRW","actionDetail":"REQ_TRANSFER"}',
            ),
            _make_log(
                tx_key=tx_key, seq_no=1, call_seq=1, hop_id="H10_MCI_CH_RES",
                step_code=300, source_system="CHANNEL", from_system="MCI", to_system="CHANNEL",
                tx_code="TRX001", sec="02.920" if not is_normal else "01.620",
                elapsed_ms=1820 if not is_normal else 520,
                error_code=err_code, error_message=err_prop_msg,
                body_format="JSON",
                raw_body=channel_res_300_body,
            ),
        ],
        "MCI": [
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=0, hop_id="H01_CH_MCI_REQ",
                step_code=100, source_system="MCI", from_system="CHANNEL", to_system="MCI",
                tx_code="TRX001", sec="01.120", elapsed_ms=12, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<mciReq><txCode>TRX001</txCode><channel>SMART_BANKING</channel><amount>500000</amount><currency>KRW</currency><actionDetail>REQ_TRANSFER</actionDetail></mciReq>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=1, hop_id="H02_MCI_CA_REQ",
                step_code=200, source_system="MCI", from_system="MCI", to_system="CORE_A",
                tx_code="TRX001", sec="01.145", elapsed_ms=14, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<mciOut><txCode>TRX001</txCode><amount>500000</amount><currency>KRW</currency><actionDetail>REQ_TRANSFER</actionDetail></mciOut>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=1, hop_id="H09_CA_MCI_RES",
                step_code=300, source_system="MCI", from_system="CORE_A", to_system="MCI",
                tx_code="TRX001", sec="02.840" if not is_normal else "01.560",
                elapsed_ms=1695 if not is_normal else 415,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=mci_res_300_body,
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, call_seq=0, hop_id="H10_MCI_CH_RES",
                step_code=400, source_system="MCI", from_system="MCI", to_system="CHANNEL",
                tx_code="TRX001", sec="02.880" if not is_normal else "01.590",
                elapsed_ms=1760 if not is_normal else 470,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=mci_res_400_body,
            ),
        ],
        "CORE_A": [
            # 본요청 100 (1개)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=0, hop_id="H02_MCI_CA_REQ",
                step_code=100, source_system="CORE_A", from_system="MCI", to_system="CORE_A",
                tx_code="TRX001", sec="01.170", elapsed_ms=15, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0010000500000KRWREQ_TRANSFER        ",
            ),
            # 하위호출 #1: 200 → 300 (한도조회 TRX002 — 정상)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=1, hop_id="H03_CA_EAI_REQ1",
                step_code=200, source_system="CORE_A", from_system="CORE_A", to_system="EAI",
                tx_code="TRX002", sec="01.200", elapsed_ms=11, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0020000500000KRWCHECK_LIMIT_BEFORE  ",
            ),
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=1, hop_id="H05_EAI_CA_RES1",
                step_code=300, source_system="CORE_A", from_system="EAI", to_system="CORE_A",
                tx_code="TRX002", sec="01.340", elapsed_ms=140, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0020000000000OK LIMIT_AVAILABLE_OK  ",
            ),
            # 하위호출 #2: 200 → 300 (원장이체 TRX001 — 정상 또는 ERR_9001 전파)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=2, hop_id="H06_CA_EAI_REQ2",
                step_code=200, source_system="CORE_A", from_system="CORE_A", to_system="EAI",
                tx_code="TRX001", sec="01.370", elapsed_ms=16, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0010000500000KRWLEDGER_DEBIT_POST   ",
            ),
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=2, hop_id="H08_EAI_CA_RES2",
                step_code=300, source_system="CORE_A", from_system="EAI", to_system="CORE_A",
                tx_code="TRX001", sec="02.770" if not is_normal else "01.510",
                elapsed_ms=1400 if not is_normal else 140,
                error_code=err_code, error_message=err_prop_msg,
                body_format="FLAT",
                raw_body=core_a_res2_300_body,
            ),
            # 본요청 응답 400 (1개)
            _make_log(
                tx_key=tx_key, seq_no=3, call_seq=0, hop_id="H09_CA_MCI_RES",
                step_code=400, source_system="CORE_A", from_system="CORE_A", to_system="MCI",
                tx_code="TRX001", sec="02.810" if not is_normal else "01.535",
                elapsed_ms=1640 if not is_normal else 365,
                error_code=err_code, error_message=err_prop_msg,
                body_format="FLAT",
                raw_body=core_a_res_400_body,
            ),
        ],
        "EAI": [
            # 중계 #1 (TRX002 한도조회)
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H03_CA_EAI_REQ1",
                step_code=100, source_system="EAI", from_system="CORE_A", to_system="EAI",
                tx_code="TRX002", sec="01.220", elapsed_ms=9, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<eaiReq><txCode>TRX002</txCode><amount>500000</amount><currency>KRW</currency><actionDetail>CHECK_LIMIT_BEFORE</actionDetail></eaiReq>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H04_EAI_CB_REQ1",
                step_code=200, source_system="EAI", from_system="EAI", to_system="CORE_B",
                tx_code="TRX002", sec="01.240", elapsed_ms=10, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<eaiOut><txCode>TRX002</txCode><amount>500000</amount><currency>KRW</currency><actionDetail>CHECK_LIMIT_BEFORE</actionDetail></eaiOut>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H04B_CB_EAI_RES1",
                step_code=300, source_system="EAI", from_system="CORE_B", to_system="EAI",
                tx_code="TRX002", sec="01.300", elapsed_ms=60, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<eaiRes><txCode>TRX002</txCode><status>OK</status><detail>LIMIT_AVAILABLE_OK</detail></eaiRes>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=1, hop_id="H05_EAI_CA_RES1",
                step_code=400, source_system="EAI", from_system="EAI", to_system="CORE_A",
                tx_code="TRX002", sec="01.320", elapsed_ms=100, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<eaiReply><txCode>TRX002</txCode><status>OK</status><detail>LIMIT_AVAILABLE_OK</detail></eaiReply>",
            ),
            # 중계 #2 (TRX001 원장이체)
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H06_CA_EAI_REQ2",
                step_code=100, source_system="EAI", from_system="CORE_A", to_system="EAI",
                tx_code="TRX001", sec="01.390", elapsed_ms=12, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<eaiReq><txCode>TRX001</txCode><amount>500000</amount><currency>KRW</currency><actionDetail>LEDGER_DEBIT_POST</actionDetail></eaiReq>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H07_EAI_CB_REQ2",
                step_code=200, source_system="EAI", from_system="EAI", to_system="CORE_B",
                tx_code="TRX001", sec="01.410", elapsed_ms=14, error_code=None, error_message=None,
                body_format="XML",
                raw_body=eai_out2_body,
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H07B_CB_EAI_RES2",
                step_code=300, source_system="EAI", from_system="CORE_B", to_system="EAI",
                tx_code="TRX001", sec="02.710" if not is_normal else "01.470",
                elapsed_ms=1300 if not is_normal else 60,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=eai_res2_300_body,
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, call_seq=2, hop_id="H08_EAI_CA_RES2",
                step_code=400, source_system="EAI", from_system="EAI", to_system="CORE_A",
                tx_code="TRX001", sec="02.740" if not is_normal else "01.490",
                elapsed_ms=1350 if not is_normal else 100,
                error_code=err_code, error_message=err_prop_msg,
                body_format="XML",
                raw_body=eai_res2_400_body,
            ),
        ],
        "CORE_B": [
            # 처리 #1 (TRX002 한도조회 — 정상)
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=1, hop_id="H04_EAI_CB_REQ1",
                step_code=100, source_system="CORE_B", from_system="EAI", to_system="CORE_B",
                tx_code="TRX002", sec="01.255", elapsed_ms=8, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0020000500000KRWCHECK_LIMIT_BEFORE  ",
            ),
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=1, hop_id="H04B_CB_EAI_RES1",
                step_code=400, source_system="CORE_B", from_system="CORE_B", to_system="EAI",
                tx_code="TRX002", sec="01.285", elapsed_ms=30, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0020000000000OK LIMIT_AVAILABLE_OK  ",
            ),
            # 처리 #2 (TRX001 원장이체 — 장애 시 최초발생!)
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=2, hop_id="H07_EAI_CB_REQ2",
                step_code=100, source_system="CORE_B", from_system="EAI", to_system="CORE_B",
                tx_code="TRX001", sec="01.425", elapsed_ms=11, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body=core_b_in2_body,
            ),
            _make_log(
                tx_key=tx_key, seq_no=5, call_seq=2, hop_id="H07B_CB_EAI_RES2",
                step_code=400, source_system="CORE_B", from_system="CORE_B", to_system="EAI",
                tx_code="TRX001", sec="02.680" if not is_normal else "01.455",
                elapsed_ms=1255 if not is_normal else 30,
                error_code=err_code, error_message=err_root_msg,
                body_format="FLAT",
                raw_body=core_b_res2_body,
            ),
        ],
    }
    return db.get(server_name, [])
