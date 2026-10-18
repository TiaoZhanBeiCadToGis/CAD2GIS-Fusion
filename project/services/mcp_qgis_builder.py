"""Trusted launcher: CAD-derived filenames travel over stdin, never a batch argv."""
import json
from pathlib import Path
import runpy
import sys


def main():
    arguments = json.loads(sys.stdin.readline())
    if not isinstance(arguments, list) or not all(isinstance(value, str) for value in arguments):
        raise ValueError('QGIS arguments must be a string list')
    script = Path(__file__).resolve().parents[1] / 'scripts/build_qgis_project.py'
    sys.argv = [str(script), *arguments]
    runpy.run_path(str(script), run_name='__main__')


if __name__ == '__main__':
    main()
