"""각 서버(CHANNEL, EAI, CORE_A, CORE_B)의 분산 로그 DB를 모사하는 Mock 데이터 저장소.

실제 사내 환경처럼:
- 각 서버는 자신의 로컬 DB에 700B 표준헤더 + 개별부(JSON / XML / FLAT) 스냅샷을 저장
- 송수신 4단계: 100(수신요청), 200(송신요청), 300(송신응답), 400(수신응답)
- tx_key(앞 33자리) 기준으로 조회하면 해당 서버가 기록한 모든 Row를 UnifiedLog 양식으로 반환
"""

from datetime import datetime
from typing import Literal

from src.schemas import STEP_LABELS, UnifiedLog


def _make_log(
    *,
    tx_key: str,
    seq_no: int,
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
        "step_code": step_code,
        "step_label": STEP_LABELS[step_code],
        "source_system": source_system,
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

    - tx_key 끝자리가 '99'면 정상 거래 시나리오, 그 외에는 CORE_B 타임아웃 장애 시나리오를 반환합니다.
    """
    is_normal = tx_key.endswith("99")

    if is_normal:
        data: dict[str, list[UnifiedLog]] = {
            "CHANNEL": [
                _make_log(
                    tx_key=tx_key, seq_no=1, step_code=200, source_system="CHANNEL",
                    from_system="CHANNEL", to_system="EAI", tx_code="TRX001",
                    sec="01.100", elapsed_ms=12, error_code=None, error_message=None,
                    body_format="JSON",
                    raw_body='{"channel":"SMART_APP","txCode":"TRX001","fromAcct":"110-123-456789","toAcct":"333-987-654321","amount":250000,"currency":"KRW"}',
                ),
                _make_log(
                    tx_key=tx_key, seq_no=1, step_code=300, source_system="CHANNEL",
                    from_system="EAI", to_system="CHANNEL", tx_code="TRX001",
                    sec="01.520", elapsed_ms=420, error_code=None, error_message=None,
                    body_format="JSON",
                    raw_body='{"result":"SUCCESS","txCode":"TRX001","balanceAfter":1750000,"approvalNo":"AP202612120001"}',
                ),
            ],
            "EAI": [
                _make_log(
                    tx_key=tx_key, seq_no=2, step_code=100, source_system="EAI",
                    from_system="CHANNEL", to_system="EAI", tx_code="TRX001",
                    sec="01.125", elapsed_ms=10, error_code=None, error_message=None,
                    body_format="XML",
                    raw_body="<eaiReq><txCode>TRX001</txCode><channel>SMART_APP</channel><amount>250000</amount><currency>KRW</currency></eaiReq>",
                ),
                _make_log(
                    tx_key=tx_key, seq_no=2, step_code=200, source_system="EAI",
                    from_system="EAI", to_system="CORE_A", tx_code="TRX001",
                    sec="01.150", elapsed_ms=15, error_code=None, error_message=None,
                    body_format="XML",
                    raw_body="<eaiOut><target>CORE_A</target><txCode>TRX001</txCode><amount>250000</amount><routeRule>ACCT_TRANSFER</routeRule></eaiOut>",
                ),
                _make_log(
                    tx_key=tx_key, seq_no=2, step_code=300, source_system="EAI",
                    from_system="CORE_A", to_system="EAI", tx_code="TRX001",
                    sec="01.480", elapsed_ms=330, error_code=None, error_message=None,
                    body_format="XML",
                    raw_body="<eaiInRes><status>OK</status><approvalNo>AP202612120001</approvalNo><balanceAfter>1750000</balanceAfter></eaiInRes>",
                ),
                _make_log(
                    tx_key=tx_key, seq_no=2, step_code=400, source_system="EAI",
                    from_system="EAI", to_system="CHANNEL", tx_code="TRX001",
                    sec="01.500", elapsed_ms=375, error_code=None, error_message=None,
                    body_format="XML",
                    raw_body="<eaiReply><status>OK</status><txCode>TRX001</txCode><approvalNo>AP202612120001</approvalNo></eaiReply>",
                ),
            ],
            "CORE_A": [
                _make_log(
                    tx_key=tx_key, seq_no=3, step_code=100, source_system="CORE_A",
                    from_system="EAI", to_system="CORE_A", tx_code="TRX001",
                    sec="01.180", elapsed_ms=18, error_code=None, error_message=None,
                    body_format="FLAT",
                    raw_body="TRX0010000250000KRWREQ_TRANSFER_AUTH   ",
                ),
                _make_log(
                    tx_key=tx_key, seq_no=3, step_code=200, source_system="CORE_A",
                    from_system="CORE_A", to_system="CORE_B", tx_code="TRX001",
                    sec="01.210", elapsed_ms=12, error_code=None, error_message=None,
                    body_format="FLAT",
                    raw_body="TRX0010000250000KRWLEDGER_DEBIT_POST   ",
                ),
                _make_log(
                    tx_key=tx_key, seq_no=3, step_code=300, source_system="CORE_A",
                    from_system="CORE_B", to_system="CORE_A", tx_code="TRX001",
                    sec="01.430", elapsed_ms=220, error_code=None, error_message=None,
                    body_format="FLAT",
                    raw_body="TRX0010000000000OK LEDGER_COMMIT_DONE  ",
                ),
                _make_log(
                    tx_key=tx_key, seq_no=3, step_code=400, source_system="CORE_A",
                    from_system="CORE_A", to_system="EAI", tx_code="TRX001",
                    sec="01.460", elapsed_ms=280, error_code=None, error_message=None,
                    body_format="FLAT",
                    raw_body="TRX0010000000000OK TRANSFER_COMPLETED  ",
                ),
            ],
            "CORE_B": [
                _make_log(
                    tx_key=tx_key, seq_no=4, step_code=100, source_system="CORE_B",
                    from_system="CORE_A", to_system="CORE_B", tx_code="TRX001",
                    sec="01.240", elapsed_ms=10, error_code=None, error_message=None,
                    body_format="FLAT",
                    raw_body="TRX0010000250000KRWLEDGER_ROW_LOCK_OK  ",
                ),
                _make_log(
                    tx_key=tx_key, seq_no=4, step_code=400, source_system="CORE_B",
                    from_system="CORE_B", to_system="CORE_A", tx_code="TRX001",
                    sec="01.400", elapsed_ms=160, error_code=None, error_message=None,
                    body_format="FLAT",
                    raw_body="TRX0010000000000OK LEDGER_UPDATED_OK   ",
                ),
            ],
        }
        return data.get(server_name, [])

    # 기본 시나리오: CORE_B 원장 락 타임아웃(ERR_9001) 발생 → CORE_A → EAI → CHANNEL 전파
    error_data: dict[str, list[UnifiedLog]] = {
        "CHANNEL": [
            _make_log(
                tx_key=tx_key, seq_no=1, step_code=200, source_system="CHANNEL",
                from_system="CHANNEL", to_system="EAI", tx_code="TRX001",
                sec="01.100", elapsed_ms=14, error_code=None, error_message=None,
                body_format="JSON",
                raw_body='{"channel":"SMART_APP","txCode":"TRX001","fromAcct":"110-123-456789","toAcct":"333-987-654321","amount":500000,"currency":"KRW"}',
            ),
            _make_log(
                tx_key=tx_key, seq_no=1, step_code=300, source_system="CHANNEL",
                from_system="EAI", to_system="CHANNEL", tx_code="TRX001",
                sec="02.920", elapsed_ms=1820, error_code="ERR_9001", error_message="계정계 원장 응답 타임아웃(전파)",
                body_format="JSON",
                raw_body='{"result":"FAIL","errCode":"ERR_9001","errMsg":"계정계 원장 응답 타임아웃","retryable":true,"uiNotice":"잠시 후 다시 시도해 주세요"}',
            ),
        ],
        "EAI": [
            _make_log(
                tx_key=tx_key, seq_no=2, step_code=100, source_system="EAI",
                from_system="CHANNEL", to_system="EAI", tx_code="TRX001",
                sec="01.130", elapsed_ms=12, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<eaiReq><txCode>TRX001</txCode><channel>SMART_APP</channel><amount>500000</amount><currency>KRW</currency></eaiReq>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, step_code=200, source_system="EAI",
                from_system="EAI", to_system="CORE_A", tx_code="TRX001",
                sec="01.170", elapsed_ms=18, error_code=None, error_message=None,
                body_format="XML",
                raw_body="<eaiOut><target>CORE_A</target><txCode>TRX001</txCode><amount>500000</amount><timeoutMs>1500</timeoutMs></eaiOut>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, step_code=300, source_system="EAI",
                from_system="CORE_A", to_system="EAI", tx_code="TRX001",
                sec="02.820", elapsed_ms=1650, error_code="ERR_9001", error_message="하위 계정계(CORE_A) 타임아웃 수신",
                body_format="XML",
                raw_body="<eaiInRes><status>FAIL</status><errCode>ERR_9001</errCode><originNode>CORE_A</originNode><elapsedMs>1650</elapsedMs></eaiInRes>",
            ),
            _make_log(
                tx_key=tx_key, seq_no=2, step_code=400, source_system="EAI",
                from_system="EAI", to_system="CHANNEL", tx_code="TRX001",
                sec="02.870", elapsed_ms=1740, error_code="ERR_9001", error_message="채널 오류 응답 송신",
                body_format="XML",
                raw_body="<eaiReply><status>FAIL</status><errCode>ERR_9001</errCode><msg>CORE_TIMEOUT_PROPAGATED</msg></eaiReply>",
            ),
        ],
        "CORE_A": [
            _make_log(
                tx_key=tx_key, seq_no=3, step_code=100, source_system="CORE_A",
                from_system="EAI", to_system="CORE_A", tx_code="TRX001",
                sec="01.210", elapsed_ms=15, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0010000500000KRWREQ_FROM_EAI_AUTH   ",
            ),
            _make_log(
                tx_key=tx_key, seq_no=3, step_code=200, source_system="CORE_A",
                from_system="CORE_A", to_system="CORE_B", tx_code="TRX001",
                sec="01.260", elapsed_ms=22, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0010000500000KRWCALL_CORE_B_LEDGER  ",
            ),
            _make_log(
                tx_key=tx_key, seq_no=3, step_code=300, source_system="CORE_A",
                from_system="CORE_B", to_system="CORE_A", tx_code="TRX001",
                sec="02.710", elapsed_ms=1450, error_code="ERR_9001", error_message="CORE_B 원장 응답 타임아웃 수신",
                body_format="FLAT",
                raw_body="TRX001ERR_9001  NG CORE_B_TIMEOUT_1450 ",
            ),
            _make_log(
                tx_key=tx_key, seq_no=3, step_code=400, source_system="CORE_A",
                from_system="CORE_A", to_system="EAI", tx_code="TRX001",
                sec="02.760", elapsed_ms=1550, error_code="ERR_9001", error_message="EAI로 실패 응답 반환",
                body_format="FLAT",
                raw_body="TRX001ERR_9001  NG RETURN_ERR_TO_EAI   ",
            ),
        ],
        "CORE_B": [
            _make_log(
                tx_key=tx_key, seq_no=4, step_code=100, source_system="CORE_B",
                from_system="CORE_A", to_system="CORE_B", tx_code="TRX001",
                sec="01.300", elapsed_ms=11, error_code=None, error_message=None,
                body_format="FLAT",
                raw_body="TRX0010000500000KRWLEDGER_LOCK_ACQUIRE ",
            ),
            _make_log(
                tx_key=tx_key, seq_no=4, step_code=400, source_system="CORE_B",
                from_system="CORE_B", to_system="CORE_A", tx_code="TRX001",
                sec="02.620", elapsed_ms=1320, error_code="ERR_9001", error_message="원장 계좌 ROW LOCK 대기 시간 초과(최초발생)",
                body_format="FLAT",
                raw_body="TRX001ERR_9001  NG DB_LOCK_WAIT_EXCEED ",
            ),
        ],
    }
    return error_data.get(server_name, [])
