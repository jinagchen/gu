cmake_minimum_required(VERSION 3.24)
project(mixed_verify LANGUAGES CXX)
add_executable(check_latest latest.cpp "${ROOT}/source/tools/benchmark/config.cpp"
    "${ROOT}/source/tools/benchmark/engine-target.cpp")
target_include_directories(check_latest PRIVATE "${ROOT}/source/include" "${ROOT}/source/tools/benchmark" "${BOOST_DIR}")
target_compile_features(check_latest PRIVATE cxx_std_20)
target_compile_definitions(check_latest PRIVATE BOOST_JSON_NO_LIB BOOST_CONTAINER_NO_LIB WIN32_LEAN_AND_MEAN NOMINMAX _WIN32_WINNT=0x0A00)
target_link_directories(check_latest PRIVATE "${ROOT}/build/$<CONFIG>")
target_link_libraries(check_latest PRIVATE agent_io_benchmark_json agent_io_engine agent_io_index agent_io_storage agent_io_benchmark bcrypt ole32 psapi)
