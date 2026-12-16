# Readio Android

PC에서 만든 `.abk`를 가져와 본문·루비·삽화를 읽고, 오디오가 있는 챕터는 Opus로 듣는 앱이다. Android 16(API 36) 이상을 지원한다. 책·음성·계정 없이 로컬 패키지 가져오기부터 사용할 수 있다.

## 빌드

JDK 21과 Android SDK platform 36, build-tools 35.0.0, platform-tools를 준비하고 JAVA_HOME·ANDROID_HOME을 설정한다. 단위 테스트와 기기 테스트는 [설치 안내](../README.ko.md#설치)에 따라 backend와 FFmpeg를 준비한 뒤 저장소 루트에서 실행한다. APK만 빌드할 때는 읽기용 ABK를 만들 필요가 없다.

```powershell
backend/.venv/Scripts/python.exe mobile/scripts/make_package_fixtures.py --reading-only
./mobile/gradlew.bat -p mobile :app:assembleDebug :app:testDebugUnitTest :app:lintDebug --console plain
# 전용 테스트 기기 또는 API 36 에뮬레이터를 연결한 뒤
./mobile/gradlew.bat -p mobile :app:connectedDebugAndroidTest --console plain
```

wrapper는 Gradle 8.11.1과 배포 SHA-256을 고정한다. debug APK는 `mobile/app/build/outputs/apk/debug/app-debug.apk`다. `mobile/scripts/Build.ps1 -Check`도 wrapper를 사용한다. 도구/AVD 저장 위치는 READIO_TOOLCHAIN_DIR로 지정할 수 있으며 기본값은 LOCALAPPDATA/Readio/android-toolchain이다. 기존 ANDROID_USER_HOME·ANDROID_AVD_HOME·GRADLE_USER_HOME 설정은 존중한다.

## release 서명

`mobile/signing.properties.example`을 로컬 `mobile/signing.properties`로 복사하고 repo 밖의 키 절대경로·별칭·암호를 설정한다. 키와 실제 설정은 Git에서 제외된다. 키가 없으면 release APK는 **unsigned**이며 debug 키를 자동 대체하지 않는다.

```powershell
./mobile/gradlew.bat -p mobile :app:assembleRelease :app:testReleaseUnitTest :app:lintRelease --console plain
```

서명 키는 별도 백업하고 복구를 검증한다. 기존 개인 설치를 업데이트하려면 기존 서명이 필요하다. 새 공개 키·기존 키 유지·공개 이름은 배포자가 결정한다. package `com.audiobookmaker.player`를 임의로 바꾸면 별도 앱이 되므로 데이터 이전과 OAuth 등록까지 확인한다. 키를 생성하거나 기존 키를 교체하는 자동 단계는 없다.

배포 전 release APK를 전용 기기에 설치한 뒤 `:release-smoke:connectedDebugAndroidTest`를 실행한다. 블루투스·전화 수신·화면 꺼짐·제조사 배터리 제한도 실제 기기에서 확인한다. 키 없는 CI는 debug 빌드만 검사한다.

## 선택 기능: Google Drive

Readio 공개 빌드는 Google Drive 기능이 기본으로 꺼져 있습니다. 전체 Drive 범위는 제한 범위여서 공개 사용자 로그인에는 Google 검증이 필요합니다.
개인 빌드는 Gradle 명령에 `-Preadio.drive=true`를 추가하면 기존 로그인·동기화·클라우드 서재를 사용할 수 있습니다(예: `./mobile/gradlew.bat -p mobile -Preadio.drive=true :app:assembleDebug`). 개인 release 키로 빌드하는 PC는 Git이 무시하는 `mobile/signing.properties`에 `readio.drive=true`를 넣어 두면 매번 켜진다.

로그인 전에는 로컬 재생을 사용할 수 있다. Drive 동기화는 사용자가 연결한 뒤 읽기 위치·재생 위치·북마크·스크랩을 `My Drive/AI_AudioBookMaker_Data/listening_sync`에서 읽고 쓴다. PC data_dir도 같은 Drive 폴더를 가리켜야 한다. 앱은 패키지·표지를 Drive에 업로드하지 않는다.

책장은 로컬 패키지와 `My Drive/AI_AudioBookMaker_Data/readio_library/catalog.json`의 합집합이다. 앱을 열거나 동기화하면 카탈로그와 표지를 `files/cloud-library/`에 캐시하므로 오프라인에서도 목록을 볼 수 있다. 카탈로그 계약은 [클라우드 서재 계약](../docs/PACKAGE_INCREMENTAL_EXPORT_KO.md#클라우드-서재-계약)을 따른다. 클라우드 책을 누르면 진행률·취소가 있는 내려받기를 거쳐 기존 패키지 검증 후 연다. 파일이 아직 Drive에 없으면 `PC 업로드 대기`로 표시한다. 카탈로그 버전이 더 높으면 갱신을 표시하며, 열 때 Wi-Fi면 자동으로 받고 다른 연결에서는 새 버전 받기와 기존 책 열기 중 고른다.

설정의 패키지 저장 한도는 1/2/4/8GB/무제한이며 기본값은 4GB다. 내려받기 후 압축을 푼 패키지의 실제 크기로 한도를 계산해 오래 열지 않은 클라우드 책부터 이 기기 복사본을 지운다. 책 관리의 `기기에 보관`, 현재 연 책, 재생 큐의 책, 카탈로그에 없는 수동 가져온 책은 유지하므로 이 책들만으로 한도를 넘을 수 있다. `이 기기에서 지우기`도 감상 기록을 남기며, 카탈로그 책은 클라우드 상태로 남는다.

UI 모델은 `CatalogBook`(카탈로그 메타데이터), `ShelfEntry`(`local: Book?`, `cloud: CatalogBook?`, `updateAvailable`), `CloudTransfer`(책 ID·진행 바이트·전체 바이트·가져오기 단계)다. `CloudLibrary`는 카탈로그·동기화 상태·내려받기·업로드 대기·고정·저장 한도 흐름을 제공한다. `CloudLibrarySource`가 Drive 읽기의 교체 가능한 경계이며, 테스트 빌드의 가짜 원천은 실제 계정을 사용하지 않는다.

개발자가 자기 Google Cloud 프로젝트에 Drive API와 Android OAuth 클라이언트를 등록해야 한다. 클라이언트는 package와 **실제 서명 인증서 SHA-1**에 연결된다. 소스에는 OAuth 비밀값이나 개인 클라이언트 ID를 넣지 않는다. PC의 Drive for desktop이 만든 파일에 접근하기 때문에 전체 `https://www.googleapis.com/auth/drive` 범위를 사용한다. `drive.file`로 문자열만 바꾸면 기존 동기화가 작동하지 않는다.

외부 사용자에게 배포하려면 동의 화면·개인정보 안내·Google 검증 요건을 확인한다. 개인용 미인증 경고 우회 절차를 일반 배포 방법으로 제공하지 않는다. [Google scope 안내](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)와 [OAuth 검증 안내](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification)를 따른다. 실제 계정 인증/동기화는 CI에서 검사하지 않는다.

## 데이터와 검사

`files/readio/library.sqlite3`는 감상 상태와 패키지 등록을 보관하고 `files/readio/packages/<book_id>/<version>/`에는 가져온 콘텐츠가 있다. 문장 UID로 재개 위치를 해석하며 버전 교체 시 같은 UID가 없으면 다른 문장을 추측하지 않는다. 앱 삭제·새 서명 설치 전에 개인 데이터를 보존한다.

패키지 계약은 [schema 3](../docs/PACKAGE_INCREMENTAL_EXPORT_KO.md#schema-3-계약)을 따른다. `Chapter.audio: ChapterAudio?`는 `file`, `subtitleFile`, `durationMs`를 묶는다. 오디오 없는 문장의 모델 시간은 0이며 재생 여부는 `audio`로 판단한다. schema 2는 모든 챕터에 오디오가 있는 경우로 읽는다. 오디오 챕터 누락 갱신은 거부하고 본문 챕터 증감은 허용한다.

책장은 표지 격자(`ShelfScreen.kt`)이며 제목·저자 검색, 전체·읽는 중·오디오북·내려받음 필터, 최근순·제목순(권 번호는 숫자로 비교) 정렬이 있다. 표지 아래 막대가 진행률, 표지 모서리 표시가 클라우드·내려받는 중·업로드 대기·갱신·보관·오디오북 상태다. 표지 썸네일은 칸 너비로 축소 디코딩해 메모리 캐시에 둔다.

읽기 화면은 기본이 쪽 넘김(`PagedReader.kt`)이고 플레이어 설정의 「넘김 방식」에서 스크롤로 바꿀 수 있다. 같은 원문 블록의 문장은 한 문단으로 이어 그리며, 줄바꿈·루비·금칙은 기존 `ReaderText` 엔진의 실측 줄을 쪽 높이로 나눈 것이다(`ReaderPages.kt`의 `paginate`는 줄 높이만 받는 순수 함수). 좌·우 가장자리 30% 탭과 스와이프로 넘기고, 첫·마지막 쪽에서 앞·뒤 챕터로 이어진다. 볼륨 키 넘김은 선택 설정이다. 가운데 탭은 위(뒤로·제목·챕터·책 관리)와 아래(쪽 슬라이더, `쪽 n/m · 책 xx%`, 목차·북마크·북마크 기록·재생 화면·읽기 설정) 메뉴를 토글한다. 쪽의 저장 문장은 그 쪽에서 시작하는 첫 문장, 없으면 앞 쪽에서 이어지는 문장이며 복원·글자 크기/여백/글꼴 변경 때 그 문장의 쪽으로 간다. 쪽 넘김 북마크는 그 문장 UID에 `offset_ms` 0으로 저장한다. 문장 길게 누르기 메뉴와 스크랩 밑줄은 쪽 화면에서도 같다. 삽화는 쪽 너비에 맞추고 쪽 절반보다 크면 한 쪽 전체에 맞춰 보이며, 이미지뿐인 챕터는 한 장씩 한 쪽이다. 배경은 기본(시스템 밝기 따름)·종이·검정이다. 오디오 책의 「본문 읽기」도 이 화면이며 재생 화면의 자막 목록은 스크롤 그대로다. 삽화를 누르면 책 전체 삽화의 전체 화면 갤러리(`n/m`, 좌우 넘김, 두 손가락·두 번 탭 확대, 확대 중 이동, 한 번 탭 닫기)가 열린다.

오디오 없는 책은 책장에서 바로 읽기 화면을 연다. 읽기 위치는 `reading/current`의 `{segment_uid}`로 저장·동기화하고 갱신 후 다시 연결한다. 다른 기기의 더 새 읽기 기록이 다른 문장이면 책 안에서 위치 선택을 묻고, 같은 문장이면 최신 기록을 따른다. 읽기와 재생 위치는 독립적이다. 읽기 전용 책 진행률은 그 문장 앞의 글자 수 비율, 오디오 책은 기존 재생 시간 비율이다. 재생은 연속된 오디오 챕터까지만 이어지며 다음 텍스트 챕터에서 멈추고 읽기 화면으로 전환한다. 이미지 전용 챕터는 reader 경계 안의 삽화를 표시한다.

`ReaderPagesTest`는 쪽 나눔의 결정성·넘침 없음·저장 문장 복원·글자 크기 변경 뒤 같은 문장 유지·큰 삽화/口絵 쪽·문단 묶기를 검사한다. `ReaderPageFlowTest`는 합성 책에서 쪽을 넘기고 Activity를 다시 만든 뒤 같은 쪽으로 돌아오는지, `ShelfGridFlowTest`는 가짜 카탈로그 250권의 격자·필터·검색을 본다. `CloudLibraryTest`는 250권 카탈로그·오프라인 캐시·취소/누락/불일치 다운로드·버전 갱신·보관 한도·읽기 충돌을 검사한다. `CloudLibraryFlowTest`는 가짜 카탈로그에서 책을 내려받아 읽고, 한도 정리 후 다시 받아 읽기 위치를 복원한다. 실제 Google 로그인·Drive 경로·Wi-Fi 전환은 실기기 확인 대상이다.

문장 반복의 화면·저장 위치는 문장의 `[start_ms, end_ms)` 안에 둔다. 반복 끝과 다음 문장 시작이 붙어 있어도 북마크·재개 UID가 다음 문장으로 넘어가지 않는다. 반복 해제는 끝 위치에서 이어 재생할 수 있다. `PlaybackServiceTest`는 클립 끝과 끝을 지난 시계 값에서도 이 UID 경계를 검사한다.

`SentenceActionsFlowTest`는 중간 문장과 파일 끝 문장이 각각 두 번 실제로 시작점으로 돌아오는지 확인한다. 일시정지는 `isPlaying=false` 하나로 완료를 판정하지 않고 여러 서비스 갱신 주기에 걸쳐 위치가 수렴한 뒤 1초 동안 정확히 고정되는지 본다. Media3는 [앱 스레드의 재생 상태 변경](https://github.com/androidx/media/blob/1.6.1/libraries/exoplayer/src/main/java/androidx/media3/exoplayer/ExoPlayerImpl.java)과 [재생 스레드의 정지·최종 위치 갱신](https://github.com/androidx/media/blob/1.6.1/libraries/exoplayer/src/main/java/androidx/media3/exoplayer/ExoPlayerImplInternal.java)을 비동기로 처리한다. 테스트의 반복 위치 상한이나 정지 위치 오차 허용폭은 늘리지 않는다.

공개 소스의 ABK fixture 두 개에는 합성 문장과 무음 Opus가 들어 있다. 단위 테스트와 기기 테스트에 필요한 읽기용 두 파일은 [fixture 생성 안내](app/src/androidTest/assets/README.md)에 따라 미리 만든다. 라이브러리 고지는 [THIRD_PARTY_NOTICES](../THIRD_PARTY_NOTICES.md)와 `licenses/android/`에 있다.
