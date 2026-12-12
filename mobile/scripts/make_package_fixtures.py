"""Build tiny mobile interoperability fixtures with the real desktop package exporter.

Run from the checkout root with backend/.venv/Scripts/python.exe.
All source documents and silent WAVs live in a TemporaryDirectory, never live projects.
"""

import argparse
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import wave

sys.path.insert(0, str(Path("backend").resolve()))

from pytest import MonkeyPatch
from app.services import audiobook_package_service as packages, project_service


def write_silence(path: Path, seconds: int) -> None:
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 48_000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 48_000 * seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reading-only", action="store_true", help="Keep the bundled audio fixtures unchanged")
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location(
        "package_fixtures", "backend/tests/test_audiobook_packages.py"
    )
    fixtures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixtures)
    render_opus = packages._render_opus
    assets = Path("mobile/app/src/androidTest/assets")
    with tempfile.TemporaryDirectory(prefix="readio-fixture-") as directory, MonkeyPatch.context() as patch:
        root = Path(directory)
        fixtures.library_home.__wrapped__(root, patch)
        if not args.reading_only:
            project = fixtures.project.__wrapped__(root, patch)
            # The backend test fixture stubs encoding; mobile needs real decodable Opus.
            patch.setattr(packages, "_render_opus", render_opus)
            patch.setattr(project_service, "load_book", lambda *args, **kwargs: {
                "id": "readio-fixture", "title": "Readio 패키지 검증", "metadata": {"author": "Fixture"}
            })
            for path in project.paths.audio_segments_dir.glob("*.wav"):
                write_silence(path, 20)
            first = packages.export_package("readio-fixture", ["chapter-0"], project.output)
            shutil.copy2(first["path"], assets / "readio-v1.abk")
            write_silence(project.paths.audio_segments_dir / "seg_000000000001_narrator.wav", 25)
            second = packages.export_package("readio-fixture", ["chapter-0", "chapter-1"], project.output)
            shutil.copy2(second["path"], assets / "readio-v2.abk")
            print("Created Readio v1/v2 package fixtures with a 5-second sentence shift and an added chapter.")
        reading = fixtures.project.__wrapped__(root / "reading", patch)
        patch.setattr(packages, "_render_opus", render_opus)
        patch.setattr(project_service, "load_book", lambda *args, **kwargs: {
            "id": "readio-reading-fixture", "title": "Readio 읽기 검증", "metadata": {"author": "Fixture"}
        })
        for path in reading.paths.audio_segments_dir.glob("*.wav"):
            write_silence(path, 2)
        first = packages.export_package("readio-reading-fixture", [], reading.output)
        shutil.copy2(first["path"], assets / "readio-reading-v1.abk")
        second = packages.export_package("readio-reading-fixture", ["chapter-0"], reading.output)
        shutil.copy2(second["path"], assets / "readio-reading-v2.abk")
        print("Created schema 3 reading v1 -> chapter audio v2 fixtures.")


if __name__ == "__main__":
    main()
