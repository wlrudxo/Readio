[English](README.md)

# Readio

Windows용 **Readio Studio**로 EPUB을 일본어 오디오북으로 만들고, PC나 Android용 **Readio**에서 재생 중인 문장을 따라 읽을 수 있다.

**28초짜리 Studio 데모**에서 소리를 켜면 『名探偵が多すぎる』의 내레이션과 대사를 [세 가지 합성 음성](docs/README_MEDIA.md)으로 들을 수 있다.

https://github.com/user-attachments/assets/861a896b-4fb7-4db3-8dc8-8f3eb41ead0f

![Studio에서 EPUB을 정리하고 화자를 배정해 합성한 뒤 ABK를 Android로 복사하는 과정과 개인 빌드의 선택적 Drive 동기화](docs/images/pc-phone-flow.svg)

- **음성 제작**에서 루비와 발음을 확인하고 화자별 목소리를 배정한다. Irodori-TTS로 문장 단위로 합성하고 원하는 구간만 다시 만들 수 있다.
- **패키지 내보내기**로 완성된 챕터를 묶는다. 오디오가 없는 책도 읽기용 패키지로 발행할 수 있다.
- **Android**로 `.abk`를 복사해 열면 인터넷 없이 본문과 루비를 보며 들을 수 있다. 개인 빌드에서는 Google Drive로 서재를 내려받고 읽던 위치를 동기화할 수도 있다.

## 스크린샷

![『名探偵が多すぎる』 재생 중 삽화 위에 강조된 문장과 왼쪽 재생 패널](docs/images/studio-player.png)

| Studio 서재 | 음성 제작 |
| --- | --- |
| ![샘플 두 권의 제작 및 감상 진행률](docs/images/studio-library.png) | ![선택한 문장과 생성 범위를 지정하는 제작 패널](docs/images/studio-production.png) |

[샘플 책](samples/README.md)과 무음 테스트 파일로 촬영했다. 공개 소스로 추리소설 샘플을 만들면 삽화 자리에 단색 이미지가 들어간다.

## 설치

제작 앱은 Electron과 Vue, Python API로 구성하며 음성 합성에는 별도로 설치한 Irodori-TTS를 쓴다. 검증 기준은 Windows, backend CPython **3.14**, Node **24** / npm **11**, 외부 Irodori CPython **3.12**이다. 음성 합성에는 BF16을 지원하는 NVIDIA CUDA GPU가 필요하다. VRAM 사용량은 모델, 배치, 문장 길이에 따라 다르며 8GB에서는 Small부터 시작하고 부족하면 배치 크기를 줄인다. 다른 OS의 제작 앱은 검증하지 않았다. Android는 **16 / API 36 이상**이다.

1. 저장소를 로컬 디스크에 내려받는다. 동기화 폴더 밖에 소스, 가상환경, 모델 캐시를 둔다.
2. Python 3.14, Node 24, [uv](https://docs.astral.sh/uv/getting-started/installation/), FFmpeg/ffprobe를 설치한다. Windows Irodori의 torchcodec에는 **shared FFmpeg DLL**이 필요하다. EXE만 있는 static 배포본으로 대체하지 않는다. FFmpeg는 이 저장소에 번들하지 않는다.
3. 저장소 루트 PowerShell에서 실행한다. **기존 설정이 있으면 마지막 복사 명령은 건너뛴다.**

```powershell
py -3.14 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-lock.txt
npm --prefix frontend ci
Copy-Item backend/config/local_config.example.json backend/config/local_config.json
```

`local_config.json`의 `data_dir`와 `irodori_tts_dir`를 실제 **절대경로**로 바꾼다. 데이터 폴더는 새 폴더여도 된다. `AI_AUDIOBOOK_DATA_DIR`, `AI_AUDIOBOOK_IRODORI_TTS_DIR`로 실행별 재정의도 가능하다. 실제 설정 파일은 Git에서 제외된다.

## Irodori 설치와 모델 다운로드

[Irodori-TTS](https://github.com/Aratako/Irodori-TTS)를 앱 repo 밖에 설치한다. 아래 `C:/tts/Irodori-TTS-v5`는 예시이므로 설정 파일에도 자신이 선택한 경로를 적는다.

```powershell
git clone https://github.com/Aratako/Irodori-TTS.git C:/tts/Irodori-TTS-v5
git -C C:/tts/Irodori-TTS-v5 checkout 2cb61fbec0594815809cb59ed01487b1c7157060
uv sync --project C:/tts/Irodori-TTS-v5 --python 3.12 --frozen --extra cu128 --no-install-package silentcipher
$env:HF_HOME = "$env:LOCALAPPDATA/huggingface"
$env:AI_AUDIOBOOK_FFMPEG_SHARED_BIN = 'C:/tools/ffmpeg-shared/bin'
backend/.venv/Scripts/python.exe backend/scripts/check_tts_cuda.py
```

GPU 패키지는 외부 Irodori `.venv`에만 설치한다. backend에는 torch를 설치하지 않는다. 이 구성은 SilentCipher를 설치하지 않으므로 해당 음성 워터마크를 붙이지 않는다. 합성 음원이라는 사실은 시연하거나 공유할 때 명시한다.

기본 모델은 [Irodori v5 Small MF4](https://huggingface.co/Aratako/Irodori-TTS-v5-Small-MF)이다. 세그먼트마다 4스텝으로 생성하며 기존 RF40 설정은 유지한다. 첫 합성 때 [모델 목록](shared/tts_models.json)에 고정한 model, tokenizer, codec revision을 Hugging Face에서 다운로드하고 로컬 파일 경로로 런타임에 넘긴다. 인터넷과 수 GB 이상의 여유 공간이 필요하며 Python/CUDA 환경은 별도 용량이다. 이후 같은 revision은 `HF_HOME` 캐시를 재사용한다. 가중치를 앱 소스나 APK에 넣지 않는다.

v5 Small 모델 카드는 동의 없는 개인 음성 복제, 사칭, 기만 목적 사용을 제한한다. 상세 설정은 [모델 안내](docs/TTS_MODELS_KO.md)를 따른다.

## 실행과 첫 오디오북

```powershell
npm --prefix frontend run dev
```

Electron이 backend를 함께 실행한다. 웹 개발만 할 때는 별도 터미널에서 `backend/.venv/Scripts/python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8710`과 `npm --prefix frontend run dev:renderer`를 실행한다. 작업 완료 후 앱을 닫고 개발 터미널에서 Ctrl+C로 종료한다.

1. 자신이 사용할 권리가 있는 EPUB을 가져온다. [샘플 생성 안내](samples/README.md)에 따라 자작 단편 『名探偵が多すぎる』과 『風の又三郎』을 EPUB으로 만들어 시험할 수 있다. 자동 테스트는 최소 EPUB을 직접 만든다.
2. 음성함에서 직접 녹음했거나 복제에 동의받은 음성 파일을 등록한다. 현재 앱은 참조 음성 없이 자동 합성하지 않는다.
3. 화자를 등록하고 문장에 배정한다. CLI 라벨링은 [AI_LABELING_WORKFLOW](AI_LABELING_WORKFLOW.md)를 따른다.
4. 짧은 범위를 먼저 생성해 발음, 볼륨, 화자를 확인한다. 완성된 챕터를 `.abk`로 내보내 PC 또는 Readio에서 가져온다.

원본 EPUB, 라벨, 음성함은 `data_dir`, 제작 WAV, 가져온 패키지, 캐시는 `%LOCALAPPDATA%/AI_AudioBookMaker`에 저장한다. 이 로컬 폴더에는 **재생성 불가능할 수 있는 원본 제작 WAV도 있으므로 캐시로 취급해 통째로 지우지 않는다.** 백업은 두 위치를 함께 보존한다. Drive는 선택 사항이며 로컬 폴더만으로 사용할 수 있다.

오디오 없는 책도 Studio의 책 추가 메뉴에서 **Readio 서재 발행**으로 읽기 패키지를 만들 수 있다. 전체 또는 선택한 책 중 바뀐 책만 `data_dir/readio_library/`에 발행한다. 완성된 챕터 음성은 다음 발행에 자동 포함하며, 지금 재생성 대기인 기존 오디오는 문장 순서가 같으면 보존한다. 완성 패키지 내보내기 기록은 바꾸지 않는다. CLI, 읽기 전용 드라이런, 폰용 삽화 정책은 [패키지 생성, 서재 발행](docs/PACKAGE_INCREMENTAL_EXPORT_KO.md#readio-서재-발행)을 따른다. 읽기 문장은 듣던 위치와 별도로 동기화하고, 다른 기기의 더 새 문장과 충돌하면 위치를 선택한다.

## Android

JDK 21과 Android SDK 36을 설치하고 `JAVA_HOME`과 `ANDROID_HOME`을 설정한다. 단위 테스트와 기기 테스트에 필요한 읽기용 ABK 두 개는 위에서 설치한 backend와 FFmpeg로 만든다.

```powershell
backend/.venv/Scripts/python.exe mobile/scripts/make_package_fixtures.py --reading-only
./mobile/gradlew.bat -p mobile :app:assembleDebug :app:testDebugUnitTest :app:lintDebug --console plain
```

Readio 공개 빌드는 Google Drive 기능이 기본으로 꺼져 있다. 전체 Drive 접근 권한은 제한 범위여서 공개 사용자 로그인에는 Google 검증이 필요하다.
개인 빌드는 Gradle 명령에 `-Preadio.drive=true`를 추가하면 기존 로그인, 동기화, 클라우드 서재를 사용할 수 있다. 예시는 `./mobile/gradlew.bat -p mobile -Preadio.drive=true :app:assembleDebug`다.

결과는 `mobile/app/build/outputs/apk/debug/app-debug.apk`다. release 키는 포함하지 않는다. 서명, 기기 검증, 선택적 Drive OAuth 설정은 [mobile/README](mobile/README.md)에 있다. 패키지명 `com.audiobookmaker.player`는 기존 데이터/업데이트 호환을 위해 유지한다.

## 검증과 제한

```powershell
$env:AI_AUDIOBOOK_DATA_DIR = "$env:TEMP/audiobook-test-data"
backend/.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider
npm --prefix frontend run typecheck
node --experimental-strip-types --test frontend/tests/*.test.mjs frontend/scripts/*.test.mjs
```

push 때는 공개 트리를 검사한다. PR과 수동 실행에서는 backend 테스트, frontend 타입 검사와 빌드, Node 테스트, Android debug 빌드와 단위 테스트, lint까지 실행한다. GPU, 개인 책, Drive 계정과 배포 서명은 필요 없다. 실제 음성 합성과 기기 동작은 별도로 확인해야 한다.

이 앱은 신뢰하는 EPUB과 앱에서 만든 ABK를 다루는 로컬 단일 사용자 도구다. 악성 HTML과 압축 폭탄까지 처리하는 공개 업로드 서버로 검증하지 않았다. backend는 `127.0.0.1`에 바인딩한다. `npm run dist`는 frontend 패키지이며 backend/Irodori/FFmpeg를 모두 설치하는 통합 설치파일이 아니다.

DLL 로딩 실패, CUDA 미인식, VRAM 부족 등의 점검은 [Windows 설정](WINDOWS_PC_SETUP.md)을 참고한다.

## 라이선스

무료 비영리 목적으로 개발한다. 앱 코드는 [MIT](LICENSE)이며 다른 사람의 상업 이용도 허용한다. 모델, 폰트, 라이브러리에는 [별도 조건](THIRD_PARTY_NOTICES.md)이 적용된다. 샘플 외 작품, 참조 음성, 모델 가중치, 기존 개인 설정은 제공하지 않는다.
