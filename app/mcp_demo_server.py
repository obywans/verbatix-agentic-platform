"""Minimal MCP server (stdio) shipped with the repo so the MCP client can be tested without third-party servers.
Run: python -m app.mcp_demo_server"""

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("demo")


@mcp.tool()
def word_count(text: str) -> int:
    """Count the words in a text."""
    return len(text.split())


@mcp.tool()
def reverse(text: str) -> str:
    """Reverse a text."""
    return text[::-1]


if __name__ == "__main__":
    mcp.run()
