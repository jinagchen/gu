param(
    [Parameter(Mandatory)][string]$Batch,
    [Parameter(Mandatory)][string]$Diagnosis,
    [ValidateSet('diagnose','resume')][string]$Stage='diagnose',
    [int]$AfterProcess=0
)
$ErrorActionPreference='Stop'
if ($Batch -notmatch '^D:\\rf-p0-\d{8}-\d{6}$') {throw 'Bad batch path'}
$env:TEMP=$env:TMP="$Batch\temp"
$env:OPENBLAS_NUM_THREADS='1'
$env:PYTHONUTF8='1'
$py='D:\rf-rc-20261210\evaluation-env\Scripts\python.exe'
if ($AfterProcess) {
    $controller=Get-Process -Id $AfterProcess -ErrorAction Stop
    if ($controller.Name -ne 'python') {throw 'Invalid controller'}
    # Retain the handle while the external process is still alive. Windows
    # PowerShell can otherwise return a null ExitCode after WaitForExit.
    $null=$controller.Handle
    $info=Get-CimInstance Win32_Process -Filter "ProcessId=$AfterProcess"
    if (!$info.CommandLine.Contains('resume.py') -or !$info.CommandLine.Contains($Batch)) {
        throw 'Not the registered detail controller'
    }
    while (!$controller.WaitForExit(15000)) {
        if (Test-Path -LiteralPath "$Batch\STOP") {throw 'Paused'}
    }
    if ($null -eq $controller.ExitCode -or $controller.ExitCode -ne 0) {
        throw "Review DA/DB exit '$($controller.ExitCode)'. No downstream runs."
    }
}
& $py -B "$PSScriptRoot\continue_ac.py" $Batch $Diagnosis $Stage
if ($LASTEXITCODE) {throw 'Preserve all output. Review the last failed gate before proceeding.'}
