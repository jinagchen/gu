param([Parameter(Mandatory)][string]$Batch,[Parameter(Mandatory)][string]$Tag,[ValidateSet('Debug','Release')]$Mode='Debug',[switch]$BuildOnly)
$ErrorActionPreference='Stop'
$env:TEMP=$env:TMP="$Batch/temp"
$env:PYTHONDONTWRITEBYTECODE='1'
$env:OPENBLAS_NUM_THREADS='1'
$cm='C:/Program Files/Microsoft Visual Studio/2022/Community/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin'
$py='D:/rf-rc-20261210/evaluation-env/Scripts/python.exe'
$logs="$Batch/meta/$Mode-$Tag"
if (Test-Path "$logs-conf.log") {throw 'Choose a fresh tag'}
if (Test-Path "$Batch/registration.json") {throw 'Frozen batch'}
& $py -B "$PSScriptRoot/snapshot.py" $Batch $logs
if ($LASTEXITCODE) {throw 'snapshot'}
& "$cm/cmake.exe" -S "$Batch/source" -B "$Batch/build" -G 'Visual Studio 17 2022' -A x64 "-DAGENT_IO_TEST_PYTHON=$py" '-DAGENT_IO_AGENT_TEST_PYTHON=D:/rf-rc-20261210/agent-env/Scripts/python.exe' '-DAGENT_IO_BOOST_INCLUDE=D:/rf-rc-20261210/offline-package/vendor/boost' *> "$logs-conf.log"
if ($LASTEXITCODE) {throw 'configure'}
& "$cm/cmake.exe" --build "$Batch/build" --config $Mode --parallel 5 *> "$logs-build.log"
if ($LASTEXITCODE) {throw 'build'}
if (!$BuildOnly) {
 & "$cm/ctest.exe" --test-dir "$Batch/build" -C $Mode -j 1 -V --output-junit "$logs-tests.xml" --output-log "$logs-ctest.log" *> "$logs-console.log"
 if ($LASTEXITCODE) {throw 'ctest'}
}
