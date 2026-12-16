"""A tiny MCP server used by the test suite.

stdio: ``python notes_server.py``; HTTP: ``python notes_server.py --http PORT``
"""

from mcp.server.mcpserver import MCPServer

server = MCPServer("notes-test", version="1.2.3")


@server.tool()
def add_note(title: str, body: str = "") -> str:
    """Save a note with a title and an optional body."""
    return f"saved {title}"


@server.tool()
def search_notes(query: str, limit: int = 10) -> list[str]:
    """Find notes whose title contains the query."""
    return []


@server.tool()
def delete_note(title: str) -> str:
    return f"deleted {title}"


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "--http":
        server.run("streamable-http", host="127.0.0.1", port=int(sys.argv[2]))
    else:
        server.run()
