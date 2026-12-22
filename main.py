#!/usr/bin/env python3
"""Sandbox entrypoint: copy the bind receipt to the output directory.

The live trading logic lives in bot.py and runs outside the sandbox;
this program is deliberately tiny and deterministic (stdlib only, no
network, no secrets). It validates PREDICTED.json parses and carries a
handle, then writes the exact source bytes to /output/PREDICTED.json
atomically, so repeated runs are byte-identical.
"""
import hashlib
import json
import os
import sys
from pathlib import Path


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    source = bot_dir / "PREDICTED.json"
    if not source.is_file():
        # Fall back to the file beside this script (local runs).
        source = Path(__file__).resolve().parent / "PREDICTED.json"
    if not source.is_file():
        print(f"PREDICTED.json not found in {bot_dir}", file=sys.stderr)
        return 1
    data = source.read_bytes()
    if not data:
        print("PREDICTED.json is empty", file=sys.stderr)
        return 1
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        print(f"PREDICTED.json is not valid UTF-8 JSON: {exc}", file=sys.stderr)
        return 1
    if not isinstance(doc, dict) or not str(doc.get("handle", "")).strip():
        print("PREDICTED.json has no handle", file=sys.stderr)
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    dest = output_dir / "PREDICTED.json"
    tmp = output_dir / ".PREDICTED.json.tmp"
    tmp.write_bytes(data)
    tmp.replace(dest)
    if hashlib.sha256(dest.read_bytes()).digest() != hashlib.sha256(data).digest():
        print("output copy does not match source bytes", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
