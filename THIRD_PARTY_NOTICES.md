# Third-party notices

앱 자체 코드는 [MIT](LICENSE)다. 아래 구성요소는 각 원저작권·라이선스를 유지한다. 다운로드한 원문은 `licenses/`에 있고 실제 Python·npm 버전 목록은 [licenses/index.json](licenses/index.json)에 있다. Python 테스트/읽기 교정 도구를 포함한 설치 환경 기준으로 수집했다.

| 구성 | 출처와 고지 | 배포 방식 |
| --- | --- | --- |
| Irodori-TTS 코드 / 참고한 runtime 알고리즘 | [MIT 원문](licenses/upstream/Irodori-MIT.txt), Aratako | 외부 checkout; 앱 runtime 최적화도 원저작권 고지 유지 |
| Irodori v5 Small / codec 가중치 | [모델별 조건](docs/TTS_MODELS_KO.md) | 사용자가 고정 revision을 원 배포처에서 다운로드 |
| FastAPI, Pydantic, Pillow, Uvicorn, tinycss2 및 의존성 | `licenses/python/`의 MIT, BSD, MIT-CMU 등 원문 | 별도 pip 설치 |
| Vue, Pinia, Vue Router 등 | `licenses/npm/` | npm lock으로 설치, renderer 번들 포함 |
| Lucide | ISC, `licenses/npm/` | 아이콘 컴포넌트 |
| Electron 45.6.1 | [MIT 원문](licenses/bundled/electron-45.6.1.txt) | 배포할 때 Electron 원본 `LICENSES.chromium.html`도 함께 유지 |
| sharp 0.35.6 | Apache-2.0. Windows x64용 `@img/sharp-win32-x64`는 Apache-2.0 및 LGPL-3.0-or-later | 자체 아이콘 생성에 쓰는 개발 의존성. 각 npm 패키지의 `LICENSE`에 원문 수록 |
| Gradle 8.11.1 wrapper | [Apache 2.0 및 third-party 목록](licenses/upstream/Gradle-Apache-2.0.txt), Gradle contributors | wrapper JAR/스크립트 포함; 배포 ZIP SHA는 wrapper properties에 고정 |
| AndroidX/Compose/Media3, Kotlin/coroutines, jsoup, Google Play services | `licenses/android/`의 해석된 runtime 목록·원문 | APK 배포 전 해당 variant의 고지 확인 |
| FFmpeg | [공식 배포 조건](https://ffmpeg.org/legal.html) | 외부 설치만 지원; EXE/DLL을 앱 소스/배포물에 넣지 않음 |

Google Play services 전체를 Apache 라이선스로 설명하지 않는다. [Android SDK 약관](https://developer.android.com/studio/terms)과 [Google OSS 고지 안내](https://developers.google.com/android/guides/opensource)를 따른다. 전이 의존성의 원래 고지와 라이선스도 보존한다.

FFmpeg는 빌드 옵션에 따라 GPL이 적용될 수 있다. shared라는 이름만으로 LGPL 전용이라고 판단하지 않는다. 외부 Irodori의 torch·torchaudio·torchcodec·dacvae·transformers와 CUDA/native 구성요소를 재포장하려면 별도 대응 소스·고지를 확인한다. 현재 공개 대상은 소스 설치판이며 통합 설치파일 배포는 포함하지 않는다.

아이콘 생성기의 sharp와 네이티브 libvips는 개발 환경에서 사용한다. sharp/libvips나 `lightningcss`를 별도 배포할 때는 해당 바이너리 버전의 고지와 Apache/LGPL/MPL 등 적용 조건을 확인한다.

앱 아이콘은 이 저장소에서 새로 작성한 기하학적 책 모양이다. 원본은 `frontend/icons/app-icon.svg`, PNG/ICO 생성기는 `frontend/scripts/build-icon.mjs`이며 앱 MIT를 적용한다. Android 책 아이콘은 자체 XML 도형이다. 샘플 텍스트에는 [CC0 안내](samples/README.md)를 적용한다. 무음 ABK fixture는 테스트 코드가 생성한다.

`tools/collect_notices.py`는 설치된 Python, npm 런타임 의존성, 번들 Electron의 고지를 수집한다. npm 배포본에서 빠진 구버전 Vue devtools 고지는 공식 버전의 원문을 사용하며 출처 URL은 `licenses/upstream/sources.json`에 기록한다. 배포물의 라이브러리 버전을 바꾸면 고지도 갱신한다.
