"""서버별 Mock MCP 로그 조회 서버 (공식 MCP Python SDK FastMCP 기반).

실행 예:
    python -m src.mocks.mcp_log_server --server EAI
"""

import argparse
import json
import sys
from pathlib import Path

# 프로젝트 루트를 import 경로에 보장
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from mcp.server.mcpserver import MCPServer  # mcp 2.x  # noqa: E402
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer  # mcp 1.x  # noqa: E402
from src.mocks.mock_db import query_server_db  # noqa: E402


def create_server(server_name: str) -> MCPServer:
    mcp = MCPServer(f"guid-log-mcp-{server_name.lower()}")

    @mcp.tool()
    def query_logs_by_tx_key(tx_key: str) -> str:
        """앞 33자리 공통 거래키(tx_key)로 이 서버 DB의 100/200/300/400 로그 스냅샷을 조회해 JSON으로 반환합니다."""
        rows = query_server_db(server_name, tx_key)
        return json.dumps({"server": server_name, "count": len(rows), "logs": rows}, ensure_ascii=False)

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Mock MCP Log Server")
    parser.add_argument("--server", required=True, choices=["CHANNEL", "MCI", "CORE_A", "EAI", "CORE_B"])
    args = parser.parse_args()
    server = create_server(args.server)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
