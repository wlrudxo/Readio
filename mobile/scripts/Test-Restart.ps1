. (Join-Path $PSScriptRoot 'Use-Android.ps1')
$readioAdb = Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'
$readioSerial = 'emulator-5554'
$readioDeviceName = & $readioAdb -s $readioSerial emu avd name
if ('Readio_API36' -notin $readioDeviceName) { throw '앱 전용 테스트 에뮬레이터에서만 실행합니다.' }
& $readioAdb -s $readioSerial shell run-as com.audiobookmaker.player test -f files/readio-restart-expected.json
if ($LASTEXITCODE -ne 0) { throw '먼저 connectedDebugAndroidTest로 패키지 갱신 검사를 완료하세요.' }
# Stop only this app on the dedicated virtual device, then verify in a fresh process.
& $readioAdb -s $readioSerial shell am force-stop com.audiobookmaker.player
& $readioAdb -s $readioSerial shell am instrument -w -r `
    -e class 'com.audiobookmaker.player.PlayerIntegrationTest#restartRestoresPackageAndListeningState' `
    -e verifyRestart true `
    com.audiobookmaker.player.test/androidx.test.runner.AndroidJUnitRunner |
    Tee-Object -FilePath (Join-Path $readioToolchain 'restart-test.log')
if (-not (Select-String -LiteralPath (Join-Path $readioToolchain 'restart-test.log') -SimpleMatch 'OK (1 test)' -Quiet)) {
    throw '프로세스 재시작 후 복원 검사 실패. restart-test.log를 확인하세요.'
}
