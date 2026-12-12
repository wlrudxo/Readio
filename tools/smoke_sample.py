"""Opt-in real GPU pipeline smoke using only the original sample and a supplied reference.

Creates an isolated data/runtime directory and never operates on existing books.
Run with backend/.venv Python; all arguments are required except the FFmpeg bin.
"""
from pathlib import Path
import argparse
import json
import os
import sys

parser=argparse.ArgumentParser()
parser.add_argument('--work-dir', type=Path, required=True)
parser.add_argument('--reference', type=Path, required=True, help='Your own, consented, or synthetic reference WAV')
parser.add_argument('--irodori-dir', type=Path, required=True)
parser.add_argument('--ffmpeg-bin', type=Path)
args=parser.parse_args()
work=args.work_dir.resolve()
work.mkdir(parents=True,exist_ok=False)
os.environ['AI_AUDIOBOOK_DATA_DIR']=str(work/'data')
os.environ['LOCALAPPDATA']=str(work/'local')
os.environ['AI_AUDIOBOOK_TTS_WORK_DIR']=str(work/'tts_jobs')
os.environ['AI_AUDIOBOOK_IRODORI_TTS_DIR']=str(args.irodori_dir.resolve())
if args.ffmpeg_bin: os.environ['AI_AUDIOBOOK_FFMPEG_SHARED_BIN']=str(args.ffmpeg_bin.resolve())
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root),str(root/'backend')]
from samples.make_epub import build
from app.services import project_service, character_cast_service, label_service, segment_service
from app.services import reference_voice_service, tts_service, audiobook_package_service as packages
from app.services.document_v2_bootstrap_service import bootstrap_document_v2
from app.services.tts_generation_settings_service import DEFAULT_CHECKPOINT
from app.services.tts_model_service import get_tts_model
from app.services.tts_runtime_service import PARALLEL_WORKER_MANAGER

epub=work/'morning.epub'
build(epub)
book='original-morning-fixture'
project_service.create_book(book_id=book,title='朝のサンプル',source_epub=str(epub))
bootstrap_document_v2(book)
reference_voice_service.import_reference_voice_files(file_paths=[str(args.reference.resolve())], voice_key='synthetic-fixture',display_name='Fixture reference')
character_cast_service.save_character_cast(book,{'items':[{'speaker_key':'narrator','name':'Narrator','ref_audio':'voice:synthetic-fixture'}]})
segments=segment_service.get_segments(book)
label_service.apply_speaker_labels(book,[{'segment_no':s['segment_no'],'speaker':'narrator'} for s in segments if s.get('content_kind')=='text'])
events=[]
try:
    for line in tts_service.stream_synthesize_selection(book,precision_mode='bf16',irodori_worker_count=1):
        event=json.loads(line)
        events.append(event)
        print(event['type'],flush=True)
        if event['type']=='error': raise RuntimeError(event['message'])
    assert any(e['type']=='complete' for e in events)
    package=packages.export_package(book,None,work/'exports')
    imported=packages.import_package(Path(package['path']))
    reader=packages.get_package_reader(imported['book']['id'])
    result={'status':'ok','segment_count':len(reader['segment_uid_index']),'package':package['path'],'reference':'supplied local reference','model':get_tts_model(DEFAULT_CHECKPOINT)['label'] + ' BF16'}
    (work/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))
finally:
    PARALLEL_WORKER_MANAGER.shutdown()
