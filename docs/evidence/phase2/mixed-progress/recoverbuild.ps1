param($v,$tag)
$ErrorActionPreference='Stop'
$d="$PSScriptRoot\$v"
$env:TEMP=$env:TMP="$d\temp"
$cm='C:/Program Files/Microsoft Visual Studio/2022/Community/Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe'
if ((Test-Path "$d\meta\$tag-conf.log")) {throw 'tag'}
& $cm -S "$PSScriptRoot/recovery" -B "$d/recovery-build" -G 'Visual Studio 17 2022' -A x64 "-DROOT:PATH=$d" '-DBOOST_DIR=D:/rf-rc-20261210/offline-package/vendor/boost' *> "$d\meta\$tag-conf.log"
if ($LASTEXITCODE) {throw 'configure'}
foreach ($m in 'Debug','Release') {
 & $cm --build "$d/recovery-build" --config $m --parallel 3 *> "$d\meta\$tag-$m-build.log"
 $LASTEXITCODE | Set-Content "$d\meta\$tag-$m.exit"
 Get-Content "$d\meta\$tag-$m-build.log" -Tail 5
 if ($LASTEXITCODE) {throw 'build'}
}
