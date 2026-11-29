param(
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][string]$Output,
    [Parameter(Mandatory=$true)][string]$Cmake,
    [Parameter(Mandatory=$true)][string]$Python
)

$ErrorActionPreference = 'Stop'
$Package = (Resolve-Path -LiteralPath $Package).Path
$Output = [IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $Output) { throw 'Output must be a new directory' }
New-Item -ItemType Directory -Path $Output | Out-Null

function Record {
    param([string]$Log, [string]$Exe, [string[]]$Arguments)
    $Previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $Exe @Arguments 2>&1 | Tee-Object -FilePath $Log -Append
        $Code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $Previous
    }
    if ($Code -ne 0) { throw "Command failed ($Code). See $Log" }
}

$BuildLog = Join-Path $Output 'offline-build.log'
$DemoLog = Join-Path $Output 'offline-demo.log'
$Build = Join-Path $Output 'build'
$DemoEnv = Join-Path $Output 'demo-env'
$Boost = Join-Path $Package 'vendor/boost'

Record $BuildLog $Cmake @('-S', $Package, '-B', $Build, '-G', 'Visual Studio 17 2022',
    '-A', 'x64', "-DAGENT_IO_BOOST_INCLUDE=$Boost", '-DAGENT_IO_DISKANN_ROOT=')
Record $BuildLog $Cmake @('--build', $Build, '--config', 'Release', '--target',
    'vector_build', 'vector_service', '--parallel', '4')

$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
Record $DemoLog $Python @('-m', 'venv', $DemoEnv)
$DemoPython = Join-Path $DemoEnv 'Scripts/python.exe'
Record $DemoLog $DemoPython @('-m', 'pip', 'install', '--no-index', '--only-binary=:all:',
    '--find-links', (Join-Path $Package 'wheelhouse'),
    '-r', (Join-Path $Package 'tools/agent/requirements.txt'))
Record $DemoLog $DemoPython @((Join-Path $Package 'tools/agent/check-http.py'),
    '--binary', (Join-Path $Package 'bin/vector_service.exe'),
    '--build', (Join-Path $Package 'bin/vector_build.exe'),
    '--output-parent', (Join-Path $Output 'demo'), '--langchain')
