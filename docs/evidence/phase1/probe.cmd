@echo off
setlocal
call "%ProgramFiles%\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
if errorlevel 1 exit /b 1
cl.exe /nologo /O2 /std:c++20 /MD /permissive- /W4 /WX /EHsc /DNDEBUG /DNOMINMAX /DWIN32_LEAN_AND_MEAN /D_WIN32_WINNT=0x0A00 /DBOOST_JSON_NO_LIB /DBOOST_CONTAINER_NO_LIB ^
 /I"%~1\source\include" /I"%~1\source\tools\benchmark" /external:W0 /external:I "%~2" ^
 verify_latest.cpp "%~1\build\vector_bench.dir\Release\config.obj" "%~1\build\vector_bench.dir\Release\engine-target.obj" /link /LIBPATH:"%~1\build\Release" ^
 agent_io_engine.lib agent_io_benchmark.lib agent_io_benchmark_json.lib agent_io_index.lib agent_io_storage.lib bcrypt.lib ole32.lib psapi.lib
exit /b %errorlevel%
