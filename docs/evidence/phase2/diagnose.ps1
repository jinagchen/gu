param([Parameter(Mandatory)][string]$Batch,[Parameter(Mandatory)][string]$Out,[int]$AfterProcess=0)
$ErrorActionPreference='Stop'
if ($Batch -notmatch '^D:\\rf-p0-[0-9A-Za-z-]+$') {throw 'Bad batch'}
$env:TEMP=$env:TMP="$Batch\temp"
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONUTF8='1'
$py='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
if ($AfterProcess) {
    $controller=Get-Process -Id $AfterProcess -ErrorAction Stop
    if ($controller.Name -ne 'python') {throw 'Invalid controller'}
    while (!$controller.WaitForExit(15000)) {
        if (Test-Path "$Batch\STOP") {throw 'Paused'}
    }
    if ($controller.ExitCode -ne 0) {throw 'Review controller exit'}
}
$lock=[IO.File]::Open("$Batch\meta\serial.lock",'OpenOrCreate','ReadWrite','None')
try {
    if (Test-Path "$Batch\STOP") {throw 'Paused'}
    foreach ($case in 'a0','b0','da','db') {
        $review=Get-Content -Raw -Encoding UTF8 "$Batch\evidence\$case\review.json" | ConvertFrom-Json
        if (!$review.integrity -or !(Test-Path "$Batch\evidence\$case\hashes.json")) {throw "Missing audit $case"}
    }
    New-Item -ItemType Directory -Path $Out -ErrorAction Stop
    & $py -B "$PSScriptRoot\export.py" $Batch "$Out\tables"
    if ($LASTEXITCODE) {throw 'Publication replay failed'}
    & $py -B "$PSScriptRoot\quality.py" $Batch b0 "$Out\quality"
    if ($LASTEXITCODE) {throw 'Snapshot validation failed'}
    $q=Get-Content -Raw -Encoding UTF8 "$Out\quality\result.json" | ConvertFrom-Json
    if (!$q.pass) {throw 'Quality veto'}
} finally {$lock.Dispose()}
