param([Parameter(Mandatory)][string]$Batch,[Parameter(Mandatory)][string]$Diagnosis,[int]$AfterProcess=0)
$ErrorActionPreference='Stop'
if ($Batch -ne 'D:\rf-p0-1219-172247') {throw 'Use normal run.ps1 in other batches'}
$env:TEMP=$env:TMP="$Batch\temp"
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONUTF8='1'
$py='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
if ($AfterProcess) {
    $diagnostic=Get-Process -Id $AfterProcess -ErrorAction Stop
    if ($diagnostic.Name -ne 'powershell') {throw 'Invalid diagnostic'}
    while (!$diagnostic.WaitForExit(15000)) {
        if (Test-Path "$Batch\STOP") {throw 'Paused'}
    }
    if ($diagnostic.ExitCode -ne 0) {throw 'Inspect diagnostic exit'}
}
function Step([string]$ScriptPath,[string[]]$Arguments) {
    if (Test-Path "$Batch\STOP") {throw 'Paused'}
    & $py -B $ScriptPath $Batch @Arguments
    if ($LASTEXITCODE) {throw "Review $ScriptPath and its artifacts"}
}
$q=Get-Content -Encoding UTF8 -Raw "$Diagnosis\quality\result.json" | ConvertFrom-Json
if (!$q.pass) {throw 'Quality veto'}
$screen=Get-Content -Encoding UTF8 -Raw "$Batch\evidence\b0\review.json" | ConvertFrom-Json
Step "$PSScriptRoot\audit_faults.py" @("$Diagnosis\faults")
if ($screen.long -eq 'pass') {
    Step "$PSScriptRoot\stability.py" @($Diagnosis)
    Step "$Batch\meta\advance.py" @('stable')
} elseif ($screen.long -ne 'fail') {throw 'Missing verdict'}
Step "$PSScriptRoot\register16.py" @()
Step "$Batch\meta\advance.py" @('sensitivity')
Step "$PSScriptRoot\export.py" @("$Diagnosis\final-tables")
