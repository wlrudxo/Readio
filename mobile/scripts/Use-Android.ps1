$ErrorActionPreference = 'Stop'
$readioRepoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$readioToolchain = if ($env:READIO_TOOLCHAIN_DIR) { $env:READIO_TOOLCHAIN_DIR } else { Join-Path $env:LOCALAPPDATA 'Readio\android-toolchain' }
$readioPortableJava = Join-Path $readioToolchain 'java\jdk-21.0.12.1+1'
if (-not $env:JAVA_HOME -and (Test-Path $readioPortableJava)) { $env:JAVA_HOME = $readioPortableJava }
if (-not $env:ANDROID_HOME -and (Test-Path (Join-Path $readioToolchain 'sdk'))) {
    $env:ANDROID_HOME = Join-Path $readioToolchain 'sdk'
}
if (-not $env:JAVA_HOME -or -not (Test-Path (Join-Path $env:JAVA_HOME 'bin\java.exe'))) {
    throw 'Java 21 이상을 설치하고 JAVA_HOME을 설정하세요. mobile/README.md 참고.'
}
if (-not $env:ANDROID_HOME -or -not (Test-Path (Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe'))) {
    throw 'Android SDK를 설치하고 ANDROID_HOME을 설정하세요. mobile/README.md 참고.'
}
if (-not $env:ANDROID_USER_HOME) { $env:ANDROID_USER_HOME = Join-Path $readioToolchain 'android-user' }
if (-not $env:ANDROID_AVD_HOME) { $env:ANDROID_AVD_HOME = Join-Path $readioToolchain 'avd' }
if (-not $env:GRADLE_USER_HOME) { $env:GRADLE_USER_HOME = Join-Path $readioToolchain 'gradle-user' }
$env:PATH = "$env:JAVA_HOME\bin;$env:ANDROID_HOME\platform-tools;$env:ANDROID_HOME\emulator;$env:PATH"
$readioGradle = Join-Path $readioRepoRoot 'mobile\gradlew.bat'
