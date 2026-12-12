# 패키지 생성·갱신

제작패널의 **패키지 생성·갱신**은 모든 본문 챕터를 담는다. 체크박스로 추가할 오디오 챕터를 선택하고, 오디오를 선택하지 않으면 **읽기 패키지 생성**으로 저장한다. 읽기 패키지는 라벨·음성 생성이 필요 없다. 기존 오디오 챕터는 유지하며 같은 책의 다음 버전으로 갱신한다.

## 비교와 재사용

- 기본 기준은 직전 내보내기다. 다른 위치의 `.abk` 파일을 기준으로 삼으려면 파일을 선택하거나 경로를 입력한다.
- 미리보기에서 챕터별 **재사용 / 새 조립 / 변경 조립 / 미완성 / 본문**을 확인한다. 미완성 챕터도 본문은 포함하며, 오디오 선택은 완성된 챕터에만 허용한다. 이미 내보낸 오디오 챕터는 누적 버전에서 빠지지 않도록 포함을 고정한다.
- 비교 기준은 버전 번호 자체가 아니라 원본 WAV의 파일명·수정 시각·크기, 문장 순서와 시간표, 조립 간격, Opus 인코딩 설정이다. 변경 없는 챕터는 기존 Opus를 복사한다.
- 변경된 챕터만 원본 WAV에서 조립하고 인코딩한다. 표시 텍스트·화자 이름·순번 등만 바뀌면 음원을 재사용하면서 본문과 자막은 갱신한다. 패키지 생성은 TTS 재합성을 실행하지 않는다.
- 새 패키지에는 비교 정보를 함께 넣으므로 파일을 옮기거나 내보내기 기록이 없는 환경에서도 명시적으로 선택하여 비교할 수 있다. 다른 PC에서 WAV 수정 시각이 달라졌다면 안전하게 다시 조립할 수 있다.
- 이전 패키지에 비교 정보가 없으면 안내 후 다시 조립한다. 단, 직전 패키지는 프로젝트에 저장된 기존 내보내기 기록으로도 비교할 수 있다. 없는 음원이나 다른 책의 패키지를 임의로 대체하지 않는다.

결과는 완전한 독립 패키지다. 변경 없는 챕터도 새 파일에 포함되지만 WAV 조립과 Opus 인코딩을 반복하지 않는다. 버전은 내보내기 이력과 선택한 기준 패키지보다 높게 정한다. 기존 파일을 덮어쓰지 않는다.

**책장에 적용**하면 같은 책장 항목을 새 버전으로 확장한다. 북마크·메모·재생 위치·설정은 콘텐츠와 별도로 보존한다.

## 본문과 이미지

패키지 본문은 프로젝트의 모든 reader 챕터 경계를 사용한다. 이미지뿐인 장표지와 중간 도면, 오디오를 선택하지 않은 챕터도 포함한다. 이미지 장표지로 이동하는 목차의 위치도 유지한다.

## schema 3 계약

- `manifest.json`의 `schema_version`은 3이다. `chapters`와 `reader.json`의 챕터 목록은 같으며, 표시 범위는 reader의 `(path, block_index)`부터 다음 챕터 경계까지다. 이미지 전용 챕터는 `items: []`를 허용한다. 제작 UID가 없는 단일 표지·앞부분 이미지 그룹은 패키지 UID `visual_frontmatter`를 쓴다.
- 오디오 챕터만 `audio_file`, `subtitle_file`, `duration_ms`를 가진다. 오디오 없는 챕터의 문장은 `start_ms`, `end_ms`, `duration_ms`를 가지지 않는다. `text_kind`와 `skip_tts`는 원문 계약 그대로 유지하며 장면 구분자도 읽기에 포함한다.
- `chapter_uids` 입력과 미리보기의 `included`는 **오디오 선택**이다. 빈 목록도 본문 전체를 내보낸다. 내보내기 이력의 `chapter_uids`도 누적 오디오 목록이다.
- `package_version`은 책마다 텍스트·오디오가 함께 쓰는 증가 순서다. 더 높은 버전으로 교체하며 본문 챕터 증감은 허용한다. 기존 오디오 챕터 누락, 낮은 버전, 같은 버전의 다른 내용은 거부한다. 위치·북마크·스크랩은 문장 UID로 다시 연결하며 사라진 UID의 기록은 유지한다.
- schema 2는 모든 챕터에 오디오가 있는 패키지로 읽고 갱신 기준으로 사용할 수 있다.

일반 내보내기의 표지는 `manifest.json`의 `cover_file`이 `assets/` 안의 원본 이미지 경로를 직접 가리킨다. 책장용 표지를 패키지 루트에 중복 복사하지 않으며, 이미지·폰트·CSS 바이트와 패키지의 독립성은 유지한다. 제작 프로젝트의 gzip 저장 형식과 달리 패키지 안의 `reader.json`은 기존 JSON을 유지하고 `.abk` ZIP 자체가 압축한다.

## Readio 서재 발행

라이브러리 Studio의 책 추가 메뉴에서 **Readio 서재 발행**을 누르면 전체 책을 발행한다. 책을 선택한 상태면 선택한 책만 발행한다. 진행창과 결과에 발행·건너뜀·실패 수를 표시하고, 실패한 책의 이유를 남긴다. 한 책이 실패해도 다른 책은 계속한다.

결과는 `<data_dir>/readio_library/`에 저장한다. 파일명과 카탈로그 형식은 [클라우드 서재 계약](#클라우드-서재-계약)을 따른다. 패키지·표지·카탈로그는 로컬 캐시에서 완성한 뒤 옮긴다. `catalog.json`은 새 패키지와 긴 변 480px JPEG 표지를 기록한 뒤 원자적으로 교체하고, 교체 뒤 같은 책의 이전 패키지를 지운다. 문서·라벨·음원·완성 패키지의 stat 서명과 이미지 정책이 같으면 새 버전을 만들지 않는다.

지금 `export_ready`이고 재생성 필요 문장이 없는 챕터는 현재 WAV로 조립한다. 아직 완성 패키지를 내보내지 않은 챕터도 포함한다. 직전 배포판과 음원 서명이 같으면 Opus를 재사용한다.

직전 배포판·완성 패키지에 있던 오디오 챕터가 지금 조립 불가하면(WAV 없음·재생성 대기) 이전 Opus·SRT·문장 시간표를 보존한다. 직전 배포판, 최신 완성 패키지 순으로 **현재 챕터의 문장 UID 순서와 items의 UID 순서가 완전히 같은** 오디오를 찾는다. 일치하는 오디오가 없으면 해당 책의 실패로 보고하고 기존 배포판을 유지한다. 음성을 다시 생성해 내보낼 수 있는 상태가 되면 현재 문서로 조립한다.

완성 패키지는 프로젝트 내보내기 기록이 가리키는 `.abk`를 사용하고, 파일이 없으면 데이터 루트 바로 아래 `<book_id>-v*.abk` 중 최고 버전을 찾는다. 서재 발행은 `package_exports.json`·`package_export_location.json`을 쓰지 않는다. 배포판 버전은 `max(이전 카탈로그 버전, 최신 완성 버전)+1`이며, 다음 완성 내보내기도 카탈로그 버전보다 크게 정한다. 발행 중 카탈로그 기록만 실패했다면 같은 입력으로 재시도할 때 이미 완성한 배포판을 재사용하며 같은 Drive 파일명을 지웠다가 다시 만들지 않는다.

서재 발행의 삽화만 WebP q90·긴 변 2048px로 바꾼다. 긴 변 200px 미만, 변환 결과가 원본 이상인 파일, CSS·독립 SVG가 참조하는 이미지는 원본을 유지한다. `reader.json`의 img/image 경로와 `cover_file`도 함께 바꾼다. 제작 프로젝트와 일반 `.abk` 내보내기는 원본 이미지 바이트를 유지한다.

```powershell
# 전체 발행 / 선택 발행
backend/.venv/Scripts/python.exe backend/scripts/publish_readio_library.py
backend/.venv/Scripts/python.exe backend/scripts/publish_readio_library.py <book_id> <book_id>

# 원본·문서 스탬프·독서 진입점·누적 오디오 재사용 조건만 읽기 전용 검사
backend/.venv/Scripts/python.exe backend/scripts/publish_readio_library.py --dry-run
```

CLI는 진행과 최종 집계를 NDJSON으로 출력하고 실패가 있으면 종료 코드 1을 반환한다. `preserved_audio_chapters`는 현재 조립 불가하여 이전 패키지 오디오를 보존하는 챕터 수다. 드라이런은 추출·캐시 작성·인코딩·발행을 실행하지 않는다. 실제 인코딩과 출력 폴더 쓰기 가능 여부는 발행 시 확인한다.

## 클라우드 서재 계약

PC가 쓰고 Readio가 Drive API로 읽는다. 위치는 `<data_root>/readio_library/`(Drive `내 드라이브/AI_AudioBookMaker_Data/readio_library`).

- `<book_id>-v<package_version>.abk`: 책별 최신 schema 3 패키지 하나. 새 버전을 올린 뒤 이전 버전 파일을 지운다(같은 이름을 지웠다 다시 만들지 않는다).
- `covers/<book_id>.jpg`: 긴 변 480px JPEG 표지 썸네일. 표지가 없으면 `cover_file`은 `null`이다.
- `catalog.json`: 패키지·표지를 모두 쓴 뒤 마지막에 원자적으로 교체한다.

```json
{"schema_version": 1, "updated_at": "<UTC ISO>",
 "books": [{"book_id": "...", "title": "...", "author": "..." | null,
            "package_version": 3, "package_file": "<book_id>-v3.abk", "package_bytes": 12345,
            "cover_file": "covers/<book_id>.jpg" | null,
            "chapter_count": 12, "audio_chapter_count": 0, "character_count": 123456,
            "source_signature": "<PC 재발행 판정용, Readio는 쓰지 않음>"}]}
```

- 서재 발행은 **폰 배포판**을 만든다. 완성 내보내기(PC Audiobooks용 `.abk`)와 별개이며, 책 전체가 완성되기 전에도 다 만든 챕터는 폰에서 듣는다.
  - 본문: 현재 프로젝트 문서의 모든 챕터.
  - 오디오: 지금 내보낼 수 있는 챕터(라벨·음성 생성이 끝나 재생성 필요 문장이 없는 챕터, 일반 내보내기의 `export_ready`)는 현재 WAV에서 조립한다. 직전 배포판과 음원 서명이 같으면 그 Opus를 재사용한다.
  - 직전 배포판·완성 패키지에 오디오가 있던 챕터가 지금 조립할 수 없으면(이 PC에 WAV가 없음, 다시 라벨링해 재생성 대기) 그 패키지의 Opus·자막·시간표를 그대로 쓴다. 단 그 챕터의 문장 UID 순서가 현재 문서와 같을 때만이다.
  - 그래도 이전 오디오 챕터를 채울 수 없으면(문서 재구성으로 문장이 바뀜) 그 책은 실패로 보고하고 기존 배포판을 유지한다. 그 챕터 음성을 다시 생성하면 풀린다.
  - 발행은 프로젝트의 내보내기 기록(`package_exports.json`·`package_export_location.json`)을 쓰지 않는다. 쓰기는 `readio_library/`뿐이다.
- 버전: 배포판 `package_version` = max(카탈로그의 이전 배포판 버전, 최신 완성 버전) + 1. 완성 내보내기의 다음 버전도 카탈로그 배포판 버전보다 크게 정해 한 책의 버전 순서가 하나로 유지된다. 바뀐 책(문서 입력 스탬프·조립 대상 챕터의 음원 서명·완성 패키지 식별·삽화 정책)만 새 배포판을 만든다.
- Readio는 `catalog.json`의 버전이 로컬보다 높으면 갱신 가능으로 표시한다. 카탈로그에 있는데 Drive에 패키지 파일이 아직 없으면(Drive 업로드 지연) "PC 업로드 대기"로 표시하고 추측하지 않는다.
- 내려받은 패키지는 기존 가져오기 경로(검증·해시·버전 규칙)를 그대로 통과한다.

## 구현과 확인

- 미리보기: `POST /books/{book_id}/package/preview`
- 생성: `POST /books/{book_id}/package/export`
- 서재 발행: `POST /readio-library/publish/stream` (`book_ids` 생략 시 전체, 선택적 `dry_run`)
- 공통 입력: `chapter_uids`, 선택적 `base_package_path`. 생성에는 선택적 `output_dir`도 사용한다.
- 생성 응답의 `chapter_count`는 전체 본문 챕터 수, `audio_chapter_count`는 오디오 챕터 수다. `reused_chapter_count`, `rendered_chapter_count`로 실제 작업량을 확인한다.
- 회귀 검사: `backend/tests/test_audiobook_packages.py`, `backend/tests/test_package_reader_media.py`, `backend/tests/test_readio_library.py`.
