param(
    [Parameter(Mandatory)][string]$Batch,
    [Parameter(Mandatory)][ValidateSet('build','single','matrix','related','full')][string]$Stage,
    [Parameter(Mandatory)][ValidateSet('Debug','Release')][string]$Mode,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9_-]+$')][string]$Tag,
    [ValidatePattern('^[FK][01][01]$')][string]$Cell='F00'
)
$ErrorActionPreference='Stop'
if ($Batch -cnotmatch '^D:\\rf-wal-cross-[a-zA-Z0-9-]+$') {throw 'Use a fresh ASCII batch'}
$env:PYTHONUTF8='1'
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:TEMP=$env:TMP="$Batch\temp"
$cm='C:/Program Files/Microsoft Visual Studio/2022/Community/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin'
$py='D:/rf-rc-20261210/evaluation-env/Scripts/python.exe'
if ($Stage -eq 'build') {
    if (!(Test-Path $Batch)) {
        New-Item -ItemType Directory -Path $Batch | Out-Null
        foreach ($d in 'meta','source','temp','runs','build') {
            New-Item -ItemType Directory -Path "$Batch\$d" | Out-Null
        }
    }
    $exitLog="$Batch\meta\$Mode-$Tag.exit"
    if (Test-Path $exitLog) {throw 'Use a new build tag'}
    try {
        & "$PSScriptRoot\..\build.ps1" -Batch $Batch -Tag $Tag -Mode $Mode -BuildOnly
    } finally { $LASTEXITCODE | Set-Content $exitLog }
    return
}
if ((Get-PSDrive D).Free -lt (40GB + 2MB + 4128)) {
    throw 'Insufficient space for the default 40 GiB reserve and one checkpoint. Preserve previous runs.'
}
$dest="$Batch\runs\$Tag-$Mode-$Stage"
New-Item -ItemType Directory -Path $dest | Out-Null
$env:RF_WAL_CROSS_OUT=$dest
$filter=switch ($Stage) {
    single {"^wal_cross_$Cell`$"}
    matrix {'^wal_cross_'}
    related {'^(wal|dynamic_engine|compact_barrier|compact_segments|maintenance|synchronous_storage)$'}
    full {'.*'}
}
$flags=@('--test-dir',"$Batch/build",'-C',$Mode,'-j','1','-R',$filter,'--no-tests=error')
& "$cm/ctest.exe" @flags --show-only=json-v1 > "$dest\discovery.json"
if ($LASTEXITCODE) {throw 'Discovery failed'}
& $py -B "$PSScriptRoot\register.py" $Batch $dest $Mode $Stage $Cell
if ($LASTEXITCODE) {throw 'Registration failed'}
& "$cm/ctest.exe" @flags -V --stop-on-failure --output-junit "$dest\tests.xml" --output-log "$dest\ctest.log" *> "$dest\console.log"
$code=$LASTEXITCODE
$code | Set-Content "$dest\exit.txt" -Encoding ascii
Get-Content "$dest\console.log" -Tail 8
if ($code) {throw "STOP: inspect $dest"}
