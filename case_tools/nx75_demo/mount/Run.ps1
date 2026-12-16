[CmdletBinding()]
param(
    [string]$SourceFolder,
    [string]$WorkDir,
    [switch]$ReadOnly,
    [switch]$PreviewOnly
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
if (!$SourceFolder) { $SourceFolder = Join-Path $repo '.pipeline/nx75/in01' }
if (!$WorkDir) { $WorkDir = Join-Path $repo '.pipeline/n75/mount' }
$work = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkDir)
if (!$ReadOnly) {
    $inputPart = (Resolve-Path -LiteralPath (Join-Path $SourceFolder 'Metal case.prt')).Path
}
$runDir = Join-Path $work ('runs/' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
New-Item -ItemType Directory -Path $runDir -Force | Out-Null

$nx = $env:UG75_BASE_DIR
if (!$nx) { $nx = [Environment]::GetEnvironmentVariable('UGII_BASE_DIR', 'Machine') }
if (!$nx) { throw 'UG75_BASE_DIR or machine UGII_BASE_DIR is required.' }
$ugii = Join-Path $nx 'UGII'
$env:UGII_BASE_DIR = $nx
$env:UGII_ROOT_DIR = $ugii + '\'
$env:PATH = "$ugii;$env:PATH"
$env:UGII_TMP_DIR = $runDir
foreach ($key in 'UGS_LICENSE_SERVER','UGII_LICENSE_FILE','SPLM_LICENSE_SERVER') {
    $machineValue = [Environment]::GetEnvironmentVariable($key,'Machine')
    if ($machineValue -and ![Environment]::GetEnvironmentVariable($key,'Process')) {
        [Environment]::SetEnvironmentVariable($key,$machineValue,'Process')
    }
}

$references = foreach ($name in 'NXOpen.dll','NXOpen.UF.dll','NXOpen.Utilities.dll') {
    $dest = Join-Path $runDir $name
    Copy-Item -LiteralPath (Join-Path $ugii "managed/$name") -Destination $dest
    '/reference:' + $dest
}
$exe = Join-Path $runDir 'Mount.exe'
$res = Join-Path $nx 'UGOPEN/NXSigningResource.res'
$csc = Join-Path $env:WINDIR 'Microsoft.NET/Framework/v4.0.30319/csc.exe'
& $csc /nologo /target:exe /platform:x86 "/out:$exe" "/resource:$res,NXSigningResource.res" @references (Join-Path $PSScriptRoot 'Mount.cs')
if ($LASTEXITCODE) { throw "csc exit $LASTEXITCODE" }
$signer = Join-Path $ugii 'SignLibrary.exe'
$hostExe = Join-Path $runDir 'SignX86.exe'
& $csc /nologo /target:exe /platform:x86 "/out:$hostExe" (Join-Path $PSScriptRoot 'SignX86.cs')
if ($LASTEXITCODE) { throw "Signing host compilation exit $LASTEXITCODE" }
& $hostExe $signer $exe
if ($LASTEXITCODE) { throw "SignLibrary exit $LASTEXITCODE" }
$verify = & $hostExe $signer -verify $exe
if ($LASTEXITCODE -or "$verify" -notmatch '(?i)is correctly signed') { throw "Signature verification failed: $verify" }
$verify | Write-Output

$publish = Join-Path $work 'delivery'
$part = Join-Path $runDir 'KP08-02.prt'
if ($ReadOnly) {
    Copy-Item -LiteralPath (Join-Path $publish 'KP08-02.prt') -Destination $part
    $mode = 'read'
} else {
    $sourceHash = (Get-FileHash -LiteralPath $inputPart).Hash
    Copy-Item -LiteralPath $inputPart -Destination (Join-Path $runDir 'Metal case.prt')
    Copy-Item -LiteralPath (Join-Path $runDir 'Metal case.prt') -Destination $part
    $mode = 'draw'
}
Write-Output $runDir
Push-Location -LiteralPath $runDir
try {
    $process = Start-Process -FilePath $exe -ArgumentList $mode -WindowStyle Hidden -Wait -PassThru
} finally {
    Pop-Location
}
$log = Join-Path $runDir 'nx-readback.txt'
if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 32 }
if ($process.ExitCode) { throw "NX worker exit $($process.ExitCode), see $runDir" }
if (!$ReadOnly -and (Get-FileHash -LiteralPath $inputPart).Hash -ne $sourceHash) {
    throw 'Original source hash changed during the run.'
}
if (!(Select-String -LiteralPath $log -Quiet -Pattern '^SUCCESS$')) { throw 'Missing NX success marker.' }
if (!$ReadOnly -and !$PreviewOnly) {
    New-Item -ItemType Directory -Path $publish -Force | Out-Null
    foreach ($name in 'KP08-02.prt','KP08-02.pdf','nx-readback.txt') {
        Copy-Item -LiteralPath (Join-Path $runDir $name) -Destination (Join-Path $publish $name) -Force
    }
}
