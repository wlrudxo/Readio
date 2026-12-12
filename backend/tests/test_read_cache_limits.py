from collections import OrderedDict
import gzip
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from app.services import audio_probe_service, project_snapshot_service, reader_cache_service, tts_audio_service
from app.utils import wav
from app.utils.files import ArtifactReadError, write_json
from app.utils.jsonl import read_jsonl
import test_project_snapshot_currentness as snapshot_fixtures
from test_audio_assembly_frames import _items


@pytest.mark.parametrize("compressed", [False, True])
def test_streamed_jsonl_preserves_unicode_and_reports_late_failure(tmp_path, compressed):
    path = tmp_path / ("rows.jsonl.gz" if compressed else "rows.jsonl")
    rows = [{"text": "line\u2028separator", "segment_uid": f"seg_{i:012x}"} for i in range(500)]
    text = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    data = text.encode()
    path.write_bytes(gzip.compress(data) if compressed else data)
    assert read_jsonl(path) == rows
    damaged = data + b'{broken}\n'
    path.write_bytes(gzip.compress(damaged) if compressed else damaged)
    before = path.read_bytes()
    with pytest.raises(ArtifactReadError, match="line 501"):
        read_jsonl(path)
    assert path.read_bytes() == before


def test_reader_cache_evicts_least_recently_used_and_reloads_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(reader_cache_service, "_memory_cache", OrderedDict())
    monkeypatch.setattr(reader_cache_service, "reader_document_cache_path", lambda book, name: tmp_path / book / name)
    limit = reader_cache_service.READER_CACHE_MAX_ENTRIES
    for index in range(limit):
        reader_cache_service.write_reader_cache(str(index), "reader.json", {"uid": f"uid-{index}"})
    assert reader_cache_service.read_reader_cache("0", "reader.json")["uid"] == "uid-0"
    reader_cache_service.write_reader_cache("new", "reader.json", {"uid": "new"})
    assert len(reader_cache_service._memory_cache) == limit
    assert str(tmp_path / "1" / "reader.json") not in reader_cache_service._memory_cache
    assert reader_cache_service.read_reader_cache("1", "reader.json") == {"uid": "uid-1"}
    path = tmp_path / "1" / "reader.json"
    write_json(path, {"uid": "changed"})
    assert reader_cache_service.read_reader_cache("1", "reader.json") == {"uid": "changed"}
    path.unlink()
    assert reader_cache_service.read_reader_cache("1", "reader.json") is None
    assert str(path) not in reader_cache_service._memory_cache


def test_snapshot_cache_evicts_and_rechecks_revision_without_changing_files(monkeypatch):
    monkeypatch.setattr(project_snapshot_service, "_snapshot_cache", OrderedDict())
    fixture = snapshot_fixtures.ProjectSnapshotCurrentnessTests()
    fixture.setUp()
    try:
        root = fixture.paths.project_dir
        files = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
        limit = project_snapshot_service.SNAPSHOT_CACHE_MAX_BOOKS
        for index in range(limit + 1):
            target = root.parent / f"copy-{index}"
            for relative, content in files.items():
                path = target / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            assert project_snapshot_service.inspect_project_snapshot(target.name)["status"]["snapshot_current"]
        assert len(project_snapshot_service._snapshot_cache) == limit
        assert str(root.parent / "copy-0") not in project_snapshot_service._snapshot_cache
        reloaded = project_snapshot_service.inspect_project_snapshot("copy-0")
        assert reloaded["status"]["snapshot_current"]
        assert reloaded["segments"][0]["segment_uid"] == fixture.segments[0]["segment_uid"]
        assert {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()} == files
        state = root.parent / "copy-0" / "project_state.json"
        write_json(state, {"schema_version": 1, "project_revision": 2})
        assert project_snapshot_service.inspect_project_snapshot("copy-0")["status"]["project_revision"] == 2
    finally:
        fixture.doCleanups()


def test_wav_header_is_shared_between_probe_and_timeline_and_invalidated(tmp_path):
    items = _items(tmp_path, 1)
    path = next(tmp_path.glob("*.wav"))
    wav._read_frames.cache_clear()
    with patch.object(wav.wave, "open", wraps=wav.wave.open) as opening:
        audio_probe_service.probe_audio_duration_ms(path)
        tts_audio_service.build_timeline_manifest(project_segments_dir=tmp_path, items=items)
        assert opening.call_count == 1
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        audio_probe_service.probe_audio_duration_ms(path)
        assert opening.call_count == 2
    path.unlink()
    with pytest.raises(FileNotFoundError):
        wav.read_wav_frames(path)


def test_wav_header_cache_has_fixed_bound(tmp_path):
    _items(tmp_path, 1)
    path = next(tmp_path.glob("*.wav"))
    wav._read_frames.cache_clear()
    limit = wav._read_frames.cache_info().maxsize
    for stamp in range(limit + 1):
        wav._read_frames(str(path), stamp, path.stat().st_size)
    assert wav._read_frames.cache_info().currsize == limit
    wav._read_frames.cache_clear()
