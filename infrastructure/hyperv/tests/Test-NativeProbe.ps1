#Requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.Profile.psm1') -Force
# Real native stderr reproduces the Windows PowerShell failure; Write-Error mocks do not.
$failed=Invoke-SentinelNativeProbe -FilePath $env:ComSpec -Arguments @('/d','/c','echo connection refused 1>&2 & exit /b 7')
if ($failed.ExitCode -ne 7 -or $failed.Output.Count -ne 0) { throw 'Failed probe must return its exit code without stderr' }
$ready=Invoke-SentinelNativeProbe -FilePath $env:ComSpec -Arguments @('/d','/c','echo warning 1>&2 & echo {"ready":true} & exit /b 0')
if ($ready.ExitCode -ne 0 -or -not (($ready.Output -join '') | ConvertFrom-Json).ready) { throw 'Successful retry must preserve clean JSON stdout' }
if ($ErrorActionPreference -ne 'Stop') { throw 'Probe changed caller error handling' }
$missingFailed=$false
try { Invoke-SentinelNativeProbe -FilePath 'sentinel-nonexistent-test-executable' -Arguments @('unused') }
catch { $missingFailed=$true }
if (-not $missingFailed) { throw 'Missing executable must terminate' }
# Two real executables on PATH must resolve to the first, just like a direct invocation.
$fixture=Join-Path ([IO.Path]::GetTempPath()) ('sentinel-probe-'+[guid]::NewGuid().ToString('N'))
$oldPath=$env:PATH
try {
    foreach ($folder in @('first','second')) {
        $destination=New-Item -ItemType Directory -Path (Join-Path $fixture $folder)
        Copy-Item -LiteralPath $env:ComSpec -Destination (Join-Path $destination.FullName 'sentinel-probe.exe')
    }
    $env:PATH=(Join-Path $fixture 'first')+';'+(Join-Path $fixture 'second')+';'+$oldPath
    if (@(Get-Command sentinel-probe.exe -CommandType Application).Count -lt 2) { throw 'Duplicate executable fixture missing' }
    $selected=Invoke-SentinelNativeProbe -FilePath sentinel-probe.exe -Arguments @('/d','/c','echo selected & exit /b 0')
    if ($selected.ExitCode -ne 0 -or ($selected.Output -join '').Trim() -ne 'selected') { throw 'Multiple PATH entries broke executable selection' }
} finally {
    $env:PATH=$oldPath
    # Only delete the uniquely created test directory inside the system temp directory.
    $tempRoot=[IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')+'\'
    if ([IO.Path]::GetFullPath($fixture).StartsWith($tempRoot,[StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $fixture -Recurse -Force
    }
}
Write-Output 'PASS: native failure, successful retry, clean stdout, scoped preferences, missing executable, duplicate PATH entries'
