"""Shared PCM WAV header reader; cache only small frame/rate tuples."""
from functools import lru_cache
from pathlib import Path
import wave


@lru_cache(maxsize=4096)
def _read_frames(path: str, mtime_ns: int, size: int) -> tuple[int, int]:
    with wave.open(path, "rb") as source:
        return source.getnframes(), source.getframerate()


def read_wav_frames(path: Path) -> tuple[int, int]:
    resolved = path.resolve()
    stat = resolved.stat()
    return _read_frames(str(resolved), stat.st_mtime_ns, stat.st_size)
