param(
    [string]$Batch = ('D:\rf-p1-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
    [switch]$Resume,
    [string]$Python = 'D:\rf-rc-20261210\evaluation-env\Scripts\python.exe',
    [string]$Agent = 'D:\rf-rc-20261210\agent-env\Scripts\python.exe',
    [string]$Boost = 'D:\rf-rc-20261210\offline-package\vendor\boost',
    [string]$CMakeBin = 'C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin'
)
$ErrorActionPreference = 'Stop'
$Repo = (Resolve-Path "$PSScriptRoot\..\..\..").Path
$Batch = [IO.Path]::GetFullPath($Batch)
if ($Batch -notmatch '^D:\\[a-zA-Z0-9_-]+$') { throw 'Use a new ASCII directory on D:' }
$Source = "$Batch\source"
$Driver = "$Repo\tools\benchmark\phase1.py"
function Run([string]$Program, [string[]]$Options, [string]$Log) {
    if (Test-Path -LiteralPath $Log) { throw "Log already exists: $Log" }
    # Windows PowerShell converts redirected native stderr into ErrorRecords.
    # Git may warn about CRLF on stderr with exit status 0.
    $ErrorActionPreference = 'Continue'
    & $Program @Options *> $Log
    if (!$? -or $LASTEXITCODE) { throw "Exit $LASTEXITCODE. See $Log" }
}
$env:TEMP = $env:TMP = "$Batch\temp"
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:OPENBLAS_NUM_THREADS = '1'
if (!$Resume) {
    if (Test-Path -LiteralPath $Batch) { throw 'Use a new directory' }
    if ((Get-PSDrive D).Free -lt 110GB) { throw 'Reserve 110 GiB on D:' }
    foreach ($dir in 'temp','meta','evidence','runs','preflight') {
        New-Item -ItemType Directory -Path "$Batch\$dir" | Out-Null
    }
    Run git @('clone','--quiet','--local','--no-hardlinks','-c','core.autocrlf=false',$Repo,$Source) "$Batch\meta\clone.log"
    $changes = @(git -C $Repo diff --name-only HEAD -- src tools include configs evaluation CMakeLists.txt)
    if ($LASTEXITCODE) { throw 'git diff failed' }
    $changes += @(git -C $Repo ls-files --others --exclude-standard -- src tools include configs evaluation)
    if ($LASTEXITCODE) { throw 'git ls-files failed' }
    foreach ($path in $changes) {
        if ($path -notmatch '\.(cpp|hpp|py|json|txt)$') { throw "Review other changes: $path" }
        $text = [IO.File]::ReadAllText("$Repo\$path")
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName("$Source\$path")) | Out-Null
        [IO.File]::WriteAllText("$Source\$path", $text.Replace("`r`n","`n"), [Text.UTF8Encoding]::new($false))
    }
    Run $Python @('-B',$Driver,'prepare',$Batch) "$Batch\meta\prepare.log"
    Run "$CMakeBin\cmake.exe" @('-S',$Source,'-B',"$Batch\build",'-G','Visual Studio 17 2022','-A','x64',
        "-DAGENT_IO_TEST_PYTHON=$Python","-DAGENT_IO_AGENT_TEST_PYTHON=$Agent",
        "-DAGENT_IO_BOOST_INCLUDE=$Boost") "$Batch\meta\build-conf.log"
    foreach ($config in 'Debug','Release') {
        $base = "$Batch\meta\$config-01"
        Run "$CMakeBin\cmake.exe" @('--build',"$Batch\build",'--config',$config,'--parallel','5') "$base-build.log"
        Run "$CMakeBin\ctest.exe" @('--test-dir',"$Batch\build",'-C',$config,'-j','1','-V',
            '--output-junit',"$base-tests.xml",'--output-log',"$base-ctest.log") "$base-console.log"
    }
    Run $Python @('-B',$Driver,'seed',$Batch) "$Batch\meta\prepare-seed.log"
    Run $Python @('-B',"$Repo\tools\benchmark\check-phase1.py",$Batch,'integration01') "$Batch\meta\integration01.log"
    Run $Python @('-B',$Driver,'register',$Batch) "$Batch\meta\register.log"
}
if ($Resume -and $Batch -eq 'D:\rf-p1-1216-1549') {
    $Driver = "$PSScriptRoot\resume.py"
}
Run $Python @('-B',$Driver,'run',$Batch) "$Batch\meta\batch-$(Get-Date -Format 'yyyyMMdd-HHmmss').log"
