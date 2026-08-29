from .server import mcp


def main() -> None:
    """Run the Panorama MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
