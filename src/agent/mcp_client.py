"""공식 MCP Python SDK(stdio_client + ClientSession)로 서버별 Mock MCP 프로세스를 호출하는 클라이언트."""

import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src.schemas import UnifiedLog

PROJECT_ROOT = Path(__file__).resolve().parents[2]


async def call_mcp_log_server(server_name: str, tx_key: str) -> list[UnifiedLog]:
    """지정된 서버(CHANNEL/EAI/CORE_A/CORE_B)의 MCP 서버에 연결해 query_logs_by_tx_key 도구를 호출합니다."""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "src.mocks.mcp_log_server", "--server", server_name],
        cwd=str(PROJECT_ROOT),
    )

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("query_logs_by_tx_key", {"tx_key": tx_key})

            # MCP tool 반환 텍스트(JSON 문자열) 파싱
            raw_text = ""
            for block in result.content:
                if hasattr(block, "text"):
                    raw_text += block.text
            payload = json.loads(raw_text)
            return payload.get("logs", [])
