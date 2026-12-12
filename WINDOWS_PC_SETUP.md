# Windows 설정과 문제 확인

설치 명령과 지원 기준의 정본은 [README](README.md)다. 기존 데이터가 있는 PC에서는 `backend/config/local_config.json`을 덮어쓰지 않는다.

| 증상 | 확인 |
| --- | --- |
| data directory / Irodori path 오류 | 설정의 두 경로가 절대경로이며 외부 checkout에 `irodori_tts`와 `.venv/Scripts/python.exe`가 있는지 확인 |
| torchcodec / FFmpeg DLL 로딩 실패 | `AI_AUDIOBOOK_FFMPEG_SHARED_BIN`에 shared FFmpeg의 bin 폴더 지정. 해당 위치의 ffmpeg.exe와 avcodec DLL을 함께 유지 |
| CUDA 미인식 | backend Python으로 `backend/scripts/check_tts_cuda.py` 실행. 외부 Irodori CUDA wheel·드라이버 확인 |
| VRAM 부족 / 매우 느린 생성 | Small 선택, `local_config.json`의 `tts_batch_size_overrides`에서 해당 checkpoint 배치를 1로 낮추고 다음 실행에서 적용 |
| 모델 다운로드 실패 | Hugging Face 접근·디스크 공간·HF_HOME 확인. 고정 revision을 임의의 최신 main으로 바꾸지 않음 |
| 포트 8710 / 4173 충돌 | 자신이 실행한 이전 backend/dev-server를 종료한 뒤 재실행 |
| Android Java/SDK 경로 오류 | `JAVA_HOME/bin/java.exe`, `ANDROID_HOME/platforms/android-36`, wrapper 사용 여부 확인 |

Python 환경은 backend 3.14와 Irodori 3.12을 분리한다. backend lock에는 테스트 및 일본어 읽기 교정 도구도 들어 있다. 최초 설치 뒤 `npm ci`와 타입 검사를 실행한다.

Android 도구는 `%LOCALAPPDATA%/Readio/android-toolchain`에 지속 설치한다. JDK `21.0.12.1+1`은 `java/jdk-21.0.12.1+1`, Android SDK는 `sdk`에 둔다(platform 36, build-tools 35.0.0, platform-tools). 이 PC의 실제 경로는 해당 폴더 `setup.json`에 기록한다. 다른 PC에서는 같은 버전을 설치한 뒤 `. ./mobile/scripts/Use-Android.ps1`을 실행한다. 사용자 지정 위치는 `READIO_TOOLCHAIN_DIR`로 지정한다. SDK 목록 확인은 `sdkmanager.bat --sdk_root=$env:ANDROID_HOME --list_installed`, 빌드는 `./mobile/gradlew.bat -p mobile assembleDebug`로 실행한다. 옛 `_work`의 도구는 과거 사본이며 실행에 필요하지 않다.

데이터·WAV 백업 범위는 README를 따른다. 런타임을 다시 설치할 때 기존 설정·원본 음원·작품을 지울 필요가 없다. 다른 PC로 옮기면 절대경로 설정만 그 PC에 맞춘다.
