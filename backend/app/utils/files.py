from __future__ import annotations

import gzip
import json
import shutil
import time
import uuid
import zlib
from pathlib import Path
from typing import Any


class ArtifactReadError(ValueError):
    """Raised when an existing persisted artifact cannot be read safely."""


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def file_stat_signature(path: Path) -> tuple[int, int] | None:
    try:
        file_stat = path.stat()
    except OSError:
        return None
    return (file_stat.st_mtime_ns, file_stat.st_size)


def read_artifact_text(path: Path) -> str:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as source:
            return source.read()
    return path.read_text(encoding="utf-8")


def read_json(path: Path, default: Any | None = None) -> Any:
    try:
        raw = read_artifact_text(path)
    except FileNotFoundError:
        return default
    except (OSError, UnicodeError, EOFError, zlib.error) as exc:
        raise ArtifactReadError(f"Unable to read JSON artifact {path}: {exc}") from exc

    if not raw.strip():
        raise ArtifactReadError(f"JSON artifact is empty: {path}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ArtifactReadError(
            f"Malformed JSON artifact at {path} "
            f"(line {exc.lineno}, column {exc.colno}): {exc.msg}"
        ) from exc


REPLACE_RETRY_DELAYS_SECONDS = (0.05, 0.1, 0.2, 0.4, 0.8)


def replace_with_retry(source: Path, target: Path) -> None:
    """os.replace fails with PermissionError while another handle holds the target on Windows:
    a concurrent request reading the same cache, antivirus or indexing, or the Google Drive client.
    Those holds are brief, so retry before giving up."""
    for delay in REPLACE_RETRY_DELAYS_SECONDS:
        try:
            source.replace(target)
            return
        except PermissionError:
            time.sleep(delay)
    source.replace(target)


def restore_backup_file(backup: Path, target: Path) -> None:
    ensure_dir(target.parent)
    restore_tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex}.restore.tmp")
    try:
        shutil.copy2(backup, restore_tmp)
        replace_with_retry(restore_tmp, target)
    finally:
        restore_tmp.unlink(missing_ok=True)


def write_text_atomic(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    ensure_dir(path.parent)
    tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        if path.suffix == ".gz":
            # Level 1 keeps synchronous imports/rebuilds responsive. The stream
            # records neither a temporary filename nor a changing timestamp.
            with tmp_path.open("wb") as destination:
                with gzip.GzipFile(filename="", mode="wb", fileobj=destination,
                                   compresslevel=1, mtime=0) as compressed:
                    compressed.write(text.encode(encoding))
        else:
            tmp_path.write_text(text, encoding=encoding)
        replace_with_retry(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_json(path: Path, data: Any) -> None:
    write_text_atomic(
        path,
        json.dumps(data, ensure_ascii=False, **(
            {"separators": (",", ":")} if path.suffix == ".gz" else {"indent": 2}
        )) + "\n",
        encoding="utf-8",
    )


def copy_if_present(src: Path | None, dst: Path) -> bool:
    if src is None or not src.exists():
        return False
    ensure_dir(dst.parent)
    shutil.copy2(src, dst)
    return True
