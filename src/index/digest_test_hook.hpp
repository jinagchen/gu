#pragma once

#include <filesystem>

namespace agent_io::digest_test {

// Installed on the calling thread to observe the paths passed to HashFile.
inline thread_local void (*on_hash)(const std::filesystem::path&) = nullptr;

}  // namespace agent_io::digest_test
