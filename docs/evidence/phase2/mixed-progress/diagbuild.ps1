param($v,$tag)
$ErrorActionPreference='Stop'
$d="$PSScriptRoot\$v"
$env:TEMP=$env:TMP="$d\temp"
$cm='C:/Program Files/Microsoft Visual Studio/2022/Community/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe'
if ((Get-PSDrive D).Free -lt 43GB -or (Test-Path "$d\meta\$tag-build.log")) {throw 'disk or tag'}
& $cm -S "$d/source" -B "$d/build" -G 'Visual Studio 17 2022' -A x64 '-DAGENT_IO_TEST_PYTHON=D:/rf-rc-20261210/evaluation-env/Scripts/python.exe' '-DAGENT_IO_AGENT_TEST_PYTHON=D:/rf-rc-20261210/agent-env/Scripts/python.exe' '-DAGENT_IO_BOOST_INCLUDE=D:/rf-rc-20261210/offline-package/vendor/boost' *> "$d\meta\$tag-config.log"
if ($LASTEXITCODE) {throw 'configure'}
& $cm --build "$d/build" --config Debug --parallel 5 --target vector_bench vector_build job_runner *> "$d\meta\$tag-build.log"
$LASTEXITCODE | Set-Content "$d\meta\$tag.exit"
Get-Content "$d\meta\$tag-build.log" -Tail 8
if ($LASTEXITCODE) {throw 'build'}
