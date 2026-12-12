"""개별부(Body) 결정론적 파서:
- JSON: json.loads
- XML: xmltodict.parse → 통일 dict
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
