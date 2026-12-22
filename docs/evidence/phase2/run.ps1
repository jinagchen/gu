param([Parameter(Mandatory)][string]$Batch,[ValidateSet('new','freeze','primary','stable','sensitivity','audit','stop')][string]$Action='primary',[string]$Case,[string]$Out)
$ErrorActionPreference='Stop'
if ($Batch -notmatch '^D:\\rf-p0-[0-9A-Za-z-]+$') {throw 'Use a new D:\rf-p0-ASCII batch name'}
$env:TEMP=$env:TMP="$Batch\temp"
$env:PYTHONDONTWRITEBYTECODE='1'
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONUTF8='1'
$py='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
if ($Action -eq 'stop') {
    New-Item -ItemType File -Path "$Batch\STOP"
    return
}
if ($Action -eq 'new') {
    New-Item -ItemType Directory -Path $Batch
    foreach ($d in 'source','build','temp','preflight','runs','meta','evidence') {
        New-Item -ItemType Directory -Path "$Batch\$d"
    }
    foreach ($m in 'Debug','Release') {
        & "$PSScriptRoot\build.ps1" -Batch $Batch -Mode $m -Tag full01
    }
    & $PSCommandPath -Batch $Batch -Action freeze
    $Action='primary'
}
$extra=@()
if ($Case) {$extra+=@('--case',$Case)}
if ($Out) {$extra+=@('--out',$Out)}
$lock=[IO.File]::Open("$Batch\meta\serial.lock",'OpenOrCreate','ReadWrite','None')
try {
    & $py -B "$Batch\source\tools\benchmark\phase2.py" $Batch $Action @extra
    if ($LASTEXITCODE) {throw "Stopped in $Action. Preserve this batch and inspect meta and evidence."}
} finally {$lock.Dispose()}
