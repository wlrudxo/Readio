param([switch]$Headless)
. (Join-Path $PSScriptRoot 'Use-Android.ps1')
$readioAdb = Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'
$readioAvdList = & (Join-Path $env:ANDROID_HOME 'emulator\emulator.exe') -list-avds
if ('Readio_API36' -notin $readioAvdList) { throw 'Readio_API36 가상 기기가 없습니다. mobile/README.md 참고.' }
$readioDeviceLines = & $readioAdb devices
if ($readioDeviceLines -match '^emulator-5554\s') {
    $readioRunningAvd = (& $readioAdb -s emulator-5554 shell getprop ro.boot.qemu.avd_name | Out-String).Trim()
    if ($readioRunningAvd -ne 'Readio_API36') {
        throw '5554 포트를 다른 가상 기기가 사용하고 있습니다. 그 기기를 종료한 뒤 다시 실행하세요.'
    }
    $readioVisibleWindow = Get-Process qemu-system-x86_64 -ErrorAction SilentlyContinue |
        Where-Object { $_.MainWindowHandle -ne 0 -and $_.Path -eq (Join-Path $env:ANDROID_HOME 'emulator\qemu\windows-x86_64\qemu-system-x86_64.exe') } |
        Select-Object -First 1
    if ($Headless -or $readioVisibleWindow) {
        if ($readioVisibleWindow -and -not $Headless) {
            if (-not ('ReadioWindow' -as [type])) {
                Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class ReadioWindow {
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr window, int command);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
}
'@
            }
            [ReadioWindow]::ShowWindowAsync($readioVisibleWindow.MainWindowHandle, 9) | Out-Null
            [ReadioWindow]::SetForegroundWindow($readioVisibleWindow.MainWindowHandle) | Out-Null
        }
        Write-Output '실행 중인 가상 휴대폰을 사용합니다.'
        return
    }
    Write-Output '화면 없이 실행된 테스트 기기를 종료하고 창으로 다시 엽니다. 저장된 책은 유지됩니다.'
    & $readioAdb -s emulator-5554 emu kill
    $readioStopDeadline = (Get-Date).AddSeconds(30)
    do {
        Start-Sleep -Milliseconds 500
        $readioDeviceLines = & $readioAdb devices
        if ((Get-Date) -gt $readioStopDeadline) { throw '기기 종료 시간이 초과되었습니다. 잠시 후 다시 실행하세요.' }
    } while ($readioDeviceLines -match '^emulator-5554\s')
    Start-Sleep -Seconds 2
}
$readioEmulatorArgs = @('-avd', 'Readio_API36', '-port', '5554', '-gpu', 'swiftshader_indirect', '-no-snapshot')
if ($Headless) { $readioEmulatorArgs += @('-no-window', '-no-audio', '-no-boot-anim') }
$readioWindowStyle = if ($Headless) { 'Hidden' } else { 'Normal' }
Start-Process -FilePath (Join-Path $env:ANDROID_HOME 'emulator\emulator.exe') -WindowStyle $readioWindowStyle `
    -ArgumentList $readioEmulatorArgs -RedirectStandardOutput (Join-Path $readioToolchain 'emulator.log') `
    -RedirectStandardError (Join-Path $readioToolchain 'emulator-error.log') | Out-Null
Write-Output '가상 휴대폰을 시작했습니다. 부팅 후 Install.ps1을 실행하세요.'
