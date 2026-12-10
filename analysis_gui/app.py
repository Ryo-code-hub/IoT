"""Entry point: ``python -m analysis_gui --db sensor.sqlite3``."""

from __future__ import annotations

import argparse
import sys

from .main_window import run


def main() -> int:
    parser = argparse.ArgumentParser(description="物联网环境数据分析端可视化界面（4 号）")
    parser.add_argument("--db", default=None, help="SQLite 数据库路径，例如 sensor.sqlite3")
    args = parser.parse_args()
    return run(args.db)


if __name__ == "__main__":
    sys.exit(main())
