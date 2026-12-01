#pragma once

#include "config.hpp"

namespace agent_io::bench_cli {
void CheckRecovery(const Config& config, const std::filesystem::path& expected);
}
