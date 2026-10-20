"""Owned subprocess: stdin handshake precedes all domain work and descendants."""
import json
from pathlib import Path
import sys
from contextlib import redirect_stdout
import traceback


def main():
    protocol = sys.stdout

    def emit(kind, **payload):
        protocol.write(json.dumps({'type': kind, **payload}, ensure_ascii=False, allow_nan=False) + '\n')
        protocol.flush()

    try:
        packet = json.loads(sys.stdin.readline())
        from cad2gis.mcp.contracts import ToolError
        from cad2gis.mcp.operations import run_operation
        with redirect_stdout(sys.stderr):
            result = run_operation(packet['kind'], packet['request'], Path(packet['output_dir']),
                                   lambda message: emit('progress', message=str(message)))
        emit('result', data=result)
        return 0
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        from cad2gis.mcp.contracts import ToolError
        code = 'REVIEW_FAILED' if locals().get('packet', {}).get('kind') == 'REVIEW' else 'CONVERSION_FAILED'
        error = exc if isinstance(exc, ToolError) else ToolError(code, str(exc))
        emit('error', error=error.record())
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
