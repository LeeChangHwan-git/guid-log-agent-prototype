"""개별부(Body) 결정론적 파서 + 200↔100 / 400↔300 필드 Diff 비교기:
- JSON: json.loads
- XML: xmltodict.parse → 루트 태그 평탄화 + 숫자 타입 정규화 → 통일 dict (FLAT/JSON과 1:1 필드 Diff 가능!)
- FLAT: 레이아웃 메타 서버 HTTP API(/layouts/{tx_code}/{msg_type}) 호출(캐싱) → 오프셋 슬라이싱 → dict
"""

import json
import httpx
import xmltodict

from src.schemas import UnifiedLog

_LAYOUT_CACHE: dict[tuple[str, str], list[dict]] = {}


async def fetch_flat_layout(api_base: str, tx_code: str, msg_type: str) -> list[dict]:
    key = (tx_code.upper(), msg_type.upper())
    if key in _LAYOUT_CACHE:
        return _LAYOUT_CACHE[key]

    async with httpx.AsyncClient(timeout=5.0) as client:
        resp = await client.get(f"{api_base}/layouts/{key[0]}/{key[1]}")
        resp.raise_for_status()
        fields = resp.json()["fields"]
        _LAYOUT_CACHE[key] = fields
        return fields


async def parse_body_to_unified_json(api_base: str, log: UnifiedLog) -> dict:
    fmt = log["body_format"]
    raw = log["raw_body"]

    if fmt == "JSON":
        return {"_parser": "json_native", **json.loads(raw)}

    if fmt == "XML":
        parsed_xml = xmltodict.parse(raw)
        # 단일 루트 태그를 1레벨 펼쳐서 JSON/FLAT과 동일 키로 200↔100 비교가 가능하도록 정규화
        if isinstance(parsed_xml, dict) and len(parsed_xml) == 1:
            root_tag, body = next(iter(parsed_xml.items()))
            if isinstance(body, dict):
                norm = {}
                for k, v in body.items():
                    if v is None:
                        norm[k] = ""
                    elif isinstance(v, str) and v.isdigit():
                        norm[k] = int(v)
                    else:
                        norm[k] = v
                return {"_parser": f"xmltodict({root_tag})", **norm}
        return {"_parser": "xmltodict", **parsed_xml}

    # FLAT: 실제 HTTP API에서 레이아웃 정의를 받아와 고정길이 오프셋 파싱
    fields = await fetch_flat_layout(api_base, log["tx_code"], log["msg_type"])
    parsed: dict = {"_parser": f"flat_layout_api({log['tx_code']}/{log['msg_type']})"}
    for f in fields:
        start = f["start"]
        end = start + f["length"]
        val = raw[start:end].strip()
        if f["type"] == "int":
            try:
                parsed[f["name"]] = int(val)
            except ValueError:
                parsed[f["name"]] = val
        else:
            parsed[f["name"]] = val
    return parsed


def compute_body_diff(sender_body: dict, receiver_body: dict) -> list[dict]:
    """송신(200/400)과 수신(100/300)의 parsed_body를 필드 단위로 비교해 Diff 목록을 반환합니다."""
    s_clean = {k: v for k, v in sender_body.items() if not k.startswith("_")}
    r_clean = {k: v for k, v in receiver_body.items() if not k.startswith("_")}
    all_keys = sorted(set(s_clean.keys()) | set(r_clean.keys()))
    diffs: list[dict] = []
    for k in all_keys:
        in_s = k in s_clean
        in_r = k in r_clean
        sv = s_clean.get(k)
        rv = r_clean.get(k)
        if in_s and in_r and sv == rv:
            status = "SAME"
        elif in_s and not in_r:
            status = "DROPPED_AT_RECEIVER"
        elif not in_s and in_r:
            status = "ADDED_AT_RECEIVER"
        else:
            status = "CHANGED"
        diffs.append({"field": k, "sender": sv, "receiver": rv, "status": status})
    return diffs
