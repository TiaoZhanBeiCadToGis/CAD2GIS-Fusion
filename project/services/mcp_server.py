"""Local stdio entry point; ordinary CAD conversion does not import the SDK."""
import argparse
import logging
from pathlib import Path
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transport', choices=['stdio'], default='stdio')
    parser.add_argument('--input-root', type=Path, action='append', required=True)
    parser.add_argument('--state-root', type=Path, required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    try:
        import anyio
        from mcp.server.stdio import stdio_server
        from cad2gis.mcp.protocol import create_server
        from cad2gis.mcp.service import LocalToolchain
        from cad2gis.mcp.storage import McpSettings

        async def serve():
            with LocalToolchain(McpSettings(tuple(args.input_root), args.state_root)) as toolchain:
                server = create_server(toolchain)
                async with stdio_server() as (read, write):
                    await server.run(read, write, server.create_initialization_options())
        anyio.run(serve)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        logging.exception('Local MCP server failed; check optional requirements and configured paths')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
