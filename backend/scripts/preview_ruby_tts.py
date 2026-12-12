"""Read-only ruby impact report; never enables the option or generates audio."""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.ruby_preview_service import preview_book_ruby
from app.services.ruby_settings_service import load_ruby_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book_id")
    parser.add_argument("--disabled", action="store_true", help="Preview disabling instead of enabling")
    args = parser.parse_args()
    settings = {**load_ruby_settings(args.book_id), "enabled": not args.disabled}
    print(json.dumps(preview_book_ruby(args.book_id, settings), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
