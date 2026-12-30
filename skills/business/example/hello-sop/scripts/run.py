#!/usr/bin/env python3
"""Example SOP step script: prints a JSON result for the given topic."""
import argparse
import json
import sys


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--topic", required=True)
    args = parser.parse_args()
    print(json.dumps({
        "topic": args.topic,
        "steps": ["prepare", "execute", "verify", "keep-evidence"],
        "ok": True,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
