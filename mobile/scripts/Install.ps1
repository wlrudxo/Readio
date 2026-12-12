param([string]$Serial = 'emulator-5554', [switch]$Release)
. (Join-Path $PSScriptRoot 'Use-Android.ps1')
if ($Release -and -not (Test-Path (Join-Path $readioRepoRoot 'mobile\signing.properties'))) {
    throw 'release 설치에는 private signing.properties로 서명한 APK가 필요합니다. mobile/README.md 참고.'
}
$readioVariant = if ($Release) { 'release' } else { 'debug' }
$readioApk = Join-Path $readioRepoRoot ("mobile\app\build\outputs\apk\{0}\app-{0}.apk" -f $readioVariant)
if (-not (Test-Path $readioApk)) { throw '먼저 mobile/scripts/Build.ps1을 실행하세요.' }
$readioAdb = Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'
& $readioAdb -s $Serial install -r $readioApk
if ($LASTEXITCODE -ne 0) { throw 'APK 설치 실패. 기기 연결과 잠금 해제를 확인하세요.' }
& $readioAdb -s $Serial shell am start -n 'com.audiobookmaker.player/.MainActivity'
if ($LASTEXITCODE -ne 0) { throw '앱 실행 실패.' }
