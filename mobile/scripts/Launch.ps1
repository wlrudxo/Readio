. (Join-Path $PSScriptRoot 'Use-Android.ps1')
& (Join-Path $PSScriptRoot 'Start-Emulator.ps1')
$readioAdb = Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'
$readioDeadline = (Get-Date).AddMinutes(3)
do {
    $readioBooted = $null
    $readioConnectedDevices = & $readioAdb devices
    if ($readioConnectedDevices -match '^emulator-5554\s+device$') {
        $readioBooted = & $readioAdb -s emulator-5554 shell getprop sys.boot_completed
    }
    if ($readioBooted -eq '1') { break }
    if ((Get-Date) -gt $readioDeadline) { throw '가상 휴대폰 부팅 시간이 초과되었습니다.' }
    Start-Sleep -Seconds 1
} while ($true)
& (Join-Path $PSScriptRoot 'Install.ps1')
