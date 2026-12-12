from pathlib import Path

import pytest

from app.utils import files


def test_replace_retries_a_briefly_locked_target(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "REPLACE_RETRY_DELAYS_SECONDS", (0, 0, 0))
    real_replace = Path.replace
    attempts = []

    def locked_twice(self, target):
        attempts.append(target)
        if len(attempts) <= 2:
            raise PermissionError(5, "Access is denied")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked_twice)
    files.write_text_atomic(tmp_path / "cache.json", "{}")
    assert (tmp_path / "cache.json").read_text(encoding="utf-8") == "{}"
    assert len(attempts) == 3


def test_replace_gives_up_on_a_lasting_lock_and_leaves_no_temp_file(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "REPLACE_RETRY_DELAYS_SECONDS", (0, 0))

    def always_locked(self, target):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(Path, "replace", always_locked)
    with pytest.raises(PermissionError):
        files.write_text_atomic(tmp_path / "cache.json", "{}")
    assert list(tmp_path.iterdir()) == []
