from app.services.timeline_service import merge_timeline_entries
from app.services.tts_audio_service import annotate_inter_segment_pauses


def test_regenerating_middle_piece_restores_both_normal_pauses():
    items = [dict(segment_uid=str(i), segment_no=i, speaker="s", synthesis_group="run") for i in range(3)]

    def pauses(rows):
        return [
            r["lead_in_ms"]
            for r in annotate_inter_segment_pauses(
                rows, same_speaker_pause_ms=250, paragraph_break_pause_ms=450, speaker_change_pause_ms=500
            )
        ]

    assert pauses(items) == [0, 0, 0]
    merged = merge_timeline_entries(
        dict(items=items, unresolved_items=[]), [dict(segment_uid="1", segment_no=1, speaker="s")]
    )
    assert pauses(merged["items"]) == [0, 250, 250]
