"""Publish all Studio books, or selected IDs; --dry-run never writes or extracts files."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.readio_library_service import publish_library


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book_ids", nargs="*", help="Omit to publish all Studio books")
    parser.add_argument("--dry-run", action="store_true", help="Read-only source/stamp preflight; no encoding, extraction, or writes")
    args = parser.parse_args()
    for event in publish_library(args.book_ids or None, dry_run=args.dry_run):
        print(json.dumps(event, ensure_ascii=False), flush=True)
    return 1 if event["result"]["counts"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
