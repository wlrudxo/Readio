"""Copy unavailable cumulative audio only when its sentence order still matches."""
from __future__ import annotations

import json
import zipfile
from collections import defaultdict
from pathlib import Path


def plan_preserved_audio(text_segments: list[dict], chapter_uids: list[str], archives: list[Path]) -> dict[str, dict]:
    by_chapter = defaultdict(list)
    for item in text_segments:
        by_chapter[item["chapter_uid"]].append(item["segment_uid"])
    previous = []
    for path in archives:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        previous.append((path, manifest))
    preserved = {}
    for uid in chapter_uids:
        for path, manifest in previous:
            chapter = next((chapter for chapter in manifest["chapters"] if chapter["chapter_uid"] == uid and "audio_file" in chapter), None)
            if chapter is None or by_chapter[uid] != [item["segment_uid"] for item in chapter["items"]]:
                continue
            with zipfile.ZipFile(path) as archive:
                for key in ("audio_file", "subtitle_file"):
                    if archive.getinfo(chapter[key]).file_size == 0:
                        raise ValueError(f"Previous package media is empty: {chapter[key]}")
            preserved[uid] = {"chapter": chapter, "archive": path, "source": manifest.get("export_sources", {}).get(uid)}
            break
        if uid not in preserved:
            raise ValueError(f"Cannot preserve previous audio: no package has matching segment_uid order for chapter: {uid}")
    return preserved
