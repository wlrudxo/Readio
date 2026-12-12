param([switch]$Check, [switch]$Release)
. (Join-Path $PSScriptRoot 'Use-Android.ps1')
$readioVariant = if ($Release) { 'Release' } else { 'Debug' }
$readioTasks = @(':app:assemble' + $readioVariant)
if ($Check) { $readioTasks += @((':app:test' + $readioVariant + 'UnitTest'), (':app:lint' + $readioVariant)) }
if ($Check -and -not $Release) { $readioTasks += ':app:assembleDebugAndroidTest' }
& $readioGradle -p (Join-Path $readioRepoRoot 'mobile') @readioTasks --console plain
if ($LASTEXITCODE -ne 0) { throw 'Android build/check failed.' }
$readioOutputDir = Join-Path $readioRepoRoot ("mobile\app\build\outputs\apk\{0}" -f $readioVariant.ToLower())
$readioMetadata = Get-Content -LiteralPath (Join-Path $readioOutputDir 'output-metadata.json') -Raw | ConvertFrom-Json
Write-Output (Join-Path $readioOutputDir $readioMetadata.elements[0].outputFile)
