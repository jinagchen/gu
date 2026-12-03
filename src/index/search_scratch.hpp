#pragma once

#include "agent_io/index.hpp"

#include <cstddef>

namespace agent_io {

inline constexpr std::uint32_t kSearchEntrySeeds = 32;

inline std::uint64_t SearchVisitedLimit(std::uint32_t candidates, std::uint32_t degree) {
    return static_cast<std::uint64_t>(candidates) * degree + degree + 1;
}

// One entry per exact disk candidate or visible delta row before deduplication.
struct RankedNeighbor {
    Neighbor neighbor;
    SegmentId segment;
    std::size_t order;
};

}  // namespace agent_io
