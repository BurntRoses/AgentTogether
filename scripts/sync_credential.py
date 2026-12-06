#!/usr/bin/env python3
"""Desktop main-process helper. Input for put is a single bearer on a private pipe; no secret output."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "clients"))
from sync_vault import access, account


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["put", "remove"])
    parser.add_argument("--server", required=True)
    parser.add_argument("--installation", required=True)
    parser.add_argument("--credential-dir")
    args = parser.parse_args()
    try:
        key = account(args.installation, args.server)
        token = None
        if args.action == "put":
            data = sys.stdin.buffer.read(259)
            if len(data) > 258:
                return 1
            token = data.decode("ascii").rstrip("\r\n")
        access(args.action, key, token, args.credential_dir)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
