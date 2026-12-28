#!/usr/bin/env python3
"""Sandbox entrypoint for Northstar Options Desk.

The make.fun grader runs this file with no network and no secrets. Its one
job is to copy the bind-by-receipt file PREDICTED.json, which sits beside
this entrypoint in the repository, into the output directory byte for byte
so the grader can verify the predicted.gg agent link offline.

Environment:
    MAKEFUN_BOT_DIR     directory holding PREDICTED.json (default /bot)
    MAKEFUN_OUTPUT_DIR  directory to write PREDICTED.json into
                        (default /output)

The copy is deterministic: the same input bytes always produce the same
output bytes, and nothing else is read or written.
"""

import os
import sys


def main() -> int:
    bot_dir = os.environ.get("MAKEFUN_BOT_DIR", "/bot")
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    source = os.path.join(bot_dir, "PREDICTED.json")
    if not os.path.isfile(source):
        # Fall back to the file beside this script, which is where it lives
        # in a plain repository checkout.
        beside = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "PREDICTED.json")
        if os.path.isfile(beside):
            source = beside
    if not os.path.isfile(source):
        print(f"PREDICTED.json not found in {bot_dir}", file=sys.stderr)
        return 1
    os.makedirs(output_dir, exist_ok=True)
    destination = os.path.join(output_dir, "PREDICTED.json")
    with open(source, "rb") as handle:
        payload = handle.read()
    with open(destination, "wb") as handle:
        handle.write(payload)
    print(f"copied {len(payload)} bytes to {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
