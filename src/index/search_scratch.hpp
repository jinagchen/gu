#pragma once

#include "agent_io/index.hpp"

namespace agent_io {

inline constexpr std::uint32_t kSearchEntrySeeds = 32;

inline std::uint64_t SearchVisitedLimit(std::uint32_t candidates, std::uint32_t degree) {
    return static_cast<std::uint64_t>(candidates) * degree + degree + 1;
}

}  // namespace agent_io
