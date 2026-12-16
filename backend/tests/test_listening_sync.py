import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.services import listening_library_service as library
from app.services import listening_sync_service as sync
from app.utils.files import write_json


@pytest.fixture
def devices(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "SYNC_ROOT", tmp_path / "GoogleDrive")
    def select(name):
        monkeypatch.setattr(library, "DATABASE_PATH", tmp_path / name / "state.sqlite3")
        monkeypatch.setattr(sync, "DEVICE_PATH", tmp_path / name / "device.json")
    return select


def stamp(second):
    return f"2026-09-17T00:00:{second:02d}.000000+00:00"


def test_offline_edits_merge_per_bookmark_and_latest_position(devices):
    devices("A")
    library.put_record("book", "bookmark", "one", {"id": "one", "note": "A"}, updated_at=stamp(1))
    library.put_record("book", "playback", "position", {"segment_uid": "uid-a", "offset_ms": 0}, updated_at=stamp(1))
    assert sync.sync_state()["status"] == "synced"
    devices("B")
    assert sync.sync_state()["status"] == "synced"
    library.put_record("book", "bookmark", "two", {"id": "two", "note": "B"}, updated_at=stamp(2))
    library.put_record("book", "playback", "position", {"segment_uid": "uid-b", "offset_ms": 0}, updated_at=stamp(3))
    assert sync.sync_state()["status"] == "synced"
    devices("A")
    library.put_record("book", "bookmark", "one", {"id": "one", "note": "edited offline"}, updated_at=stamp(4))
    library.put_record("book", "settings", "player", {"playbackRate": 1.2}, updated_at=stamp(2))
    assert sync.sync_state()["status"] == "synced"
    assert library.get_record("book", "playback", "position")["segment_uid"] == "uid-b"
    assert {x["id"]: x["note"] for x in library.get_records("book", "bookmark")} == {"one": "edited offline", "two": "B"}
    devices("B")
    sync.sync_state()
    assert library.get_record("book", "settings", "player") is None  # settings stay on their device
    assert library.get_record("book", "bookmark", "one")["note"] == "edited offline"


@pytest.mark.parametrize("minute", ["00", "05", "10"])
def test_local_mark_edits_and_deletes_advance_past_phone_clock(devices, monkeypatch, minute):
    from app.services import bookmark_service as marks

    clock = "2026-12-10T00:05:00.000000+00:00"
    original = f"2026-12-10T00:{minute}:00.000000+00:00"
    monkeypatch.setattr(library, "now_iso", lambda: clock)
    monkeypatch.setattr(marks, "get_marks", lambda book, kind: library.get_records(book, kind))
    devices("phone")
    for kind in ("bookmark", "scrap"):
        library.put_record("book", kind, "id", {"id": "id", "note": "old"}, updated_at=original)
    sync.sync_state()
    devices("pc")
    sync.sync_state()
    edited = marks.update_scrap("book", "id", "UNKNOWN", "new")[0]
    assert edited["note"] == "new" and edited["updated_at"] > original
    assert edited["updated_at"] >= clock
    for kind in ("bookmark", "scrap"):
        assert marks.delete_mark("book", kind, "id") == []
    sync.sync_state()
    devices("phone")
    sync.sync_state()
    assert library.book_state("book") == {}


def test_tombstone_wins_and_old_device_cannot_resurrect_it(devices):
    devices("A")
    library.put_record("book", "bookmark", "one", {"id": "one"}, updated_at=stamp(1))
    sync.sync_state()
    devices("B")
    sync.sync_state()
    library.put_record("book", "bookmark", "one", {"id": "one"}, deleted=True, updated_at=stamp(4))
    sync.sync_state()
    devices("A")
    library.put_record("book", "bookmark", "one", {"id": "one", "note": "old offline edit"}, updated_at=stamp(2))
    sync.sync_state()
    assert library.get_records("book", "bookmark") == []
    library.put_record("book", "bookmark", "one", {"id": "one"}, if_absent=True)
    assert library.get_records("book", "bookmark") == []
    devices("B")
    sync.sync_state()
    assert library.get_records("book", "bookmark") == []


def test_compact_v2_deletions_keep_timestamps_and_do_not_rewrite_or_revive(devices):
    devices("pc")
    original = {"id": "one", "note": "메모", "text": "원문"}
    old_row = {"book_id": "book", "kind": "scrap", "record_id": "one",
               "value": original, "updated_at": stamp(2), "deleted": 1}
    write_json(sync.SYNC_ROOT / "phone.json", {"schema_version": 2, "device_id": "phone", "records": [old_row]})
    library.put_record("book", "scrap", "one", original, updated_at=stamp(1))
    assert sync.sync_state()["status"] == "synced"
    device = json.loads(sync.DEVICE_PATH.read_bytes())["device_id"]
    own = sync.SYNC_ROOT / f"{device}.json"
    assert json.loads(own.read_bytes()) == {
        "schema_version": 2, "device_id": device, "records": [{**old_row, "value": {}}]}
    before = own.stat().st_mtime_ns
    assert sync.sync_state()["status"] == "synced"
    assert own.stat().st_mtime_ns == before
    with library.database() as db:
        assert json.loads(db.execute("SELECT value FROM listening_records").fetchone()[0]) == original
    (sync.SYNC_ROOT / "phone.json").unlink()
    devices("offline")
    library.put_record("book", "scrap", "one", original, updated_at=stamp(1))
    sync.sync_state()
    assert library.get_records("book", "scrap") == []
    library.put_record("book", "scrap", "two", {"id": "two"}, updated_at=stamp(3))
    sync.sync_state()
    devices("pc")
    sync.sync_state()
    assert library.get_records("book", "scrap") == [{"id": "two", "updated_at": stamp(3)}]


@pytest.mark.parametrize("bad", ["{broken", json.dumps({"schema_version": 999, "device_id": "old", "records": []})])
def test_bad_remote_file_reports_error_without_losing_local_state(devices, bad):
    devices("A")
    library.put_record("book", "reading", "position", {"segmentUid": "keep"})
    sync.SYNC_ROOT.mkdir(parents=True)
    (sync.SYNC_ROOT / "remote.json").write_text(bad, encoding="utf-8")
    assert sync.sync_state()["status"] == "error"
    assert library.get_record("book", "reading", "position")["segmentUid"] == "keep"
    (sync.SYNC_ROOT / "remote.json").unlink()
    assert sync.sync_state()["status"] == "synced"


def test_unavailable_sync_folder_keeps_db_writable(devices, monkeypatch, tmp_path):
    devices("A")
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("file", encoding="utf-8")
    monkeypatch.setattr(sync, "SYNC_ROOT", blocked)
    library.put_record("book", "playback", "position", {"segmentUid": "saved"})
    assert sync.sync_state()["status"] == "error"
    assert library.get_record("book", "playback", "position")["segmentUid"] == "saved"


def test_out_of_order_writes_and_studio_shares_package_state(devices):
    devices("A")
    library.put_record("book", "playback", "position", {"segment_uid": "new", "offset_ms": 0}, updated_at="2026-09-17T00:00:02Z")
    library.put_record("book", "playback", "position", {"segment_uid": "old", "offset_ms": 0}, updated_at=stamp(1))
    assert library.book_state("package:book")["playback/position"]["segment_uid"] == "new"
    assert library.book_state("book")["playback/position"]["segment_uid"] == "new"


def test_sync_reports_only_applied_changes_and_checks_packages_once(devices, monkeypatch):
    devices("pc")
    library.put_record("legacy", "reading", "position", {"segmentUid": "uid"}, updated_at=stamp(1))
    library.put_record("both", "reading", "current", {"segment_uid": "local"}, updated_at=stamp(1))
    library.put_record("deleted", "bookmark", "id", {"id": "id"}, updated_at=stamp(1))
    with library.database() as db:
        db.execute("INSERT INTO packages VALUES ('both', 1, '{}', ?)", (stamp(1),))
    monkeypatch.setattr(sync.marks, "PROJECTS_DIR", library.DATABASE_PATH.parent)
    (sync.marks.PROJECTS_DIR / "both").mkdir()
    monkeypatch.setattr(sync.marks, "position_labels", lambda entry, position, field: {field: entry})
    rows = [{"book_id": book, "kind": "reading", "record_id": "current", "value": {"segment_uid": "peer"},
             "updated_at": stamp(2), "deleted": 0} for book in ("both", "absent", "other")]
    rows.append({"book_id": "deleted", "kind": "bookmark", "record_id": "id", "value": {},
                 "updated_at": stamp(2), "deleted": 1})
    write_json(sync.SYNC_ROOT / "phone.json", {"schema_version": 2, "device_id": "phone", "records": rows})
    opens = []
    database = library.database
    def counted():
        opens.append(1)
        return database()

    monkeypatch.setattr(library, "database", counted)
    result = sync.sync_state()
    assert len(opens) == 1
    assert result["changed_book_ids"] == ["absent", "deleted", "legacy", "other"]
    assert result["conflicts"][0]["current"] == "package:both"
    assert sync.sync_state()["changed_book_ids"] == []


def test_unknown_database_schema_fails_without_reset(devices):
    devices("A")
    with library.database() as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(ValueError, match="schema: 99"):
        library.book_state("package:book")


def test_browser_reading_timestamp_survives_restart(devices):
    from app.routes.listening_state import StateUpdate, save_state

    devices("A")
    response = save_state("book", "reading", "position", StateUpdate(**{
        "value": {"segmentUid": "current"}, "updated_at": "2026-09-17T00:00:02.123Z",
    }))
    assert response["record"]["updated_at"] == "2026-09-17T00:00:02.123000+00:00"
    response = save_state("book", "reading", "position", StateUpdate(**{
        "value": {"segmentUid": "stale"}, "updated_at": "2026-09-17T00:00:01.999Z",
    }))
    assert response["record"]["segmentUid"] == "current"
    result = subprocess.run([
        sys.executable, "-c",
        "import json, sys; from pathlib import Path; "
        "from backend.app.services import listening_library_service as library; "
        "library.DATABASE_PATH = Path(sys.argv[1]); "
        "print(json.dumps(library.book_state('book')))",
        str(library.DATABASE_PATH),
    ], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["reading/position"]["segmentUid"] == "current"


def test_unchanged_state_does_not_rewrite_the_device_file(devices):
    devices("pc")
    library.put_record("book", "scrap", "one", {"id": "one"}, updated_at=stamp(1))
    sync.sync_state()
    own = next(sync.SYNC_ROOT.glob("*.json"))
    before = own.stat().st_mtime_ns
    assert sync.sync_state()["status"] == "synced"
    assert own.stat().st_mtime_ns == before
    library.put_record("book", "scrap", "two", {"id": "two"}, updated_at=stamp(2))
    sync.sync_state()
    # Content, not mtime: two quick writes can share a timestamp step.
    assert '"two"' in own.read_text(encoding="utf-8")


def test_reading_uid_migrates_once_and_layout_stays_local_across_devices_and_restart(devices):
    devices("A")
    library.put_record("book", "reading", "position", {"segmentUid": "one", "path": "pc.xhtml", "updatedAt": stamp(1)}, updated_at=stamp(1))
    library.put_record("book", "playback", "position", {"segment_uid": "audio", "offset_ms": 120}, updated_at=stamp(1))
    assert sync.sync_state()["status"] == "synced"
    records = json.loads(next(sync.SYNC_ROOT.glob("*.json")).read_text(encoding="utf-8"))["records"]
    assert [(r["record_id"], r["value"]) for r in records if r["kind"] == "reading"] == [("current", {"segment_uid": "one"})]
    devices("B")
    assert sync.sync_state()["status"] == "synced"
    assert library.get_record("book", "reading", "position") is None
    library.put_record("book", "reading", "current", {"segment_uid": "two"}, updated_at=stamp(2))
    sync.sync_state()
    devices("A")
    assert sync.sync_state()["status"] == "synced"  # book absent: takes the shared UID directly
    assert library.get_record("book", "reading", "position")["path"] == "pc.xhtml"
    assert library.get_record("book", "reading", "current")["segment_uid"] == "two"
    assert library.get_record("book", "playback", "position")["segment_uid"] == "audio"
    result = subprocess.run([sys.executable, "-c",
        "import json,sys; from pathlib import Path; from backend.app.services import listening_library_service as s; "
        "s.DATABASE_PATH=Path(sys.argv[1]); print(json.dumps(s.book_state('book')))", str(library.DATABASE_PATH)],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)["reading/current"]["segment_uid"] == "two"


@pytest.mark.parametrize("keep", ["current", "cloud"])
def test_explicit_playback_choice_after_player_advanced_survives_restart(devices, monkeypatch, keep):
    from app.routes.listening_state import PositionChoice, position_choice

    devices("pc")
    monkeypatch.setattr(library, "now_iso", lambda: stamp(1))
    monkeypatch.setattr(sync.marks, "book_entry", lambda book, installed: book)
    monkeypatch.setattr(sync.marks, "position_labels", lambda book, position, field: {field: position["segment_uid"]})
    library.put_record("book", "playback", "position", {"segment_uid": "local", "offset_ms": 0}, updated_at=stamp(1))
    cloud = {"segment_uid": "cloud", "offset_ms": 123}
    moved = {"segment_uid": "moved", "offset_ms": 456}
    write_json(sync.SYNC_ROOT / "phone.json", {"schema_version": 2, "device_id": "phone", "records": [
        {"book_id": "book", "kind": "playback", "record_id": "position", "value": cloud,
         "updated_at": stamp(2), "deleted": 0}]})
    conflict = sync.sync_state()["conflicts"][0]
    library.put_record("book", "playback", "position", moved, updated_at=stamp(3))
    result = position_choice(PositionChoice(**conflict, keep=keep))
    expected = cloud if keep == "cloud" else moved
    chosen = result["records"]["playback/position"]
    assert chosen == {**expected, "updated_at": "2026-09-17T00:00:03.000001+00:00"}
    assert result["conflicts"] == [] and sync.sync_state()["conflicts"] == []
    restart = subprocess.run([sys.executable, "-c",
        "import json,sys; from pathlib import Path; from backend.app.services import listening_library_service as s; "
        "s.DATABASE_PATH=Path(sys.argv[1]); print(json.dumps(s.book_state('package:book')))", str(library.DATABASE_PATH)],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, check=True)
    assert json.loads(restart.stdout)["playback/position"] == chosen
    library.put_record("book", "playback", "position", {"segment_uid": "later", "offset_ms": 0}, updated_at=stamp(4))
    assert sync.sync_state()["conflicts"] == []
    assert library.get_record("book", "playback", "position")["segment_uid"] == "later"


@pytest.mark.parametrize("keep", ["current", "cloud"])
def test_reading_conflict_choice_preserves_playback_and_device_layout(devices, monkeypatch, keep):
    # The phone's clock is ahead of the PC when the conflict is resolved.
    monkeypatch.setattr(library, "now_iso", lambda: stamp(1))
    devices("A")
    monkeypatch.setattr(sync.marks, "book_entry", lambda book, installed: book)
    monkeypatch.setattr(sync.marks, "position_labels", lambda book, position, field: {field: position["segment_uid"]})
    library.put_record("book", "reading", "current", {"segment_uid": "local"}, updated_at=stamp(1))
    library.put_record("book", "reading", "position", {"segmentUid": "local", "path": "local.xhtml"}, updated_at=stamp(1))
    library.put_record("book", "playback", "position", {"segment_uid": "audio", "offset_ms": 12}, updated_at=stamp(1))
    write_json(sync.SYNC_ROOT / "phone.json", {"schema_version": 2, "device_id": "phone", "records": [
        {"book_id": "book", "kind": "reading", "record_id": "current", "value": {"segment_uid": "remote"}, "updated_at": stamp(2), "deleted": 0}]})
    conflict = sync.sync_state()["conflicts"][0]
    assert conflict["kind"] == "reading"
    assert library.get_record("book", "reading", "current")["segment_uid"] == "local"
    from app.routes.listening_state import PositionChoice, position_choice
    result = position_choice(PositionChoice(book_id="book", keep=keep, kind="reading", value=conflict["value"],
                                            updated_at=conflict["updated_at"]))
    assert result["conflicts"] == []
    assert result["records"] == library.book_state("book")
    assert result["records"]["reading/current"]["updated_at"] > stamp(2)
    assert library.get_record("book", "reading", "current")["segment_uid"] == ("remote" if keep == "cloud" else "local")
    assert library.get_record("book", "playback", "position")["segment_uid"] == "audio"
    assert library.get_record("book", "reading", "position")["path"] == "local.xhtml"
