#pragma once

#include "format.hpp"
#include "maintenance_cancellation.hpp"
#include "agent_io/storage.hpp"

namespace agent_io {

// Engine lifetime encloses every adapter. The charge, unlike these counters,
// belongs to the allocation and survives all copies of the adapter reference.
struct CompactCounters {
    std::atomic_uint64_t resident{}, peak{}, old_peak{}, built{}, build_ns{}, refused{},
        unsupported{}, failed{}, cancelled{}, mismatch{}, bound{}, cold_rows{};
};

struct CompactKey {
    InstanceId instance{}, uuid{};
    Digest graph{}, metadata{};
    NodeRecordLayout layout{};
    std::uint64_t rows{};
    std::uint32_t block{};
    bool Matches(const Manifest& m, const ManifestEntry& entry) const noexcept;
};

struct CompactRows {
    CompactKey key;
    SegmentId segment{};
    Generation generation{};
    struct Tag { VectorId id; Sequence version; };
    const Tag* tags{};
    const float* vectors{};
    std::uint64_t charge{};
};
using CompactPtr = std::shared_ptr<CompactRows>;
inline constexpr std::uint64_t kCompactScratch = 65536;
std::uint64_t CompactCharge(const CompactKey& key) noexcept;
CompactPtr BuildCompact(const CompactKey& key, const std::filesystem::path& directory,
                        ResourceGovernor& governor, CompactCounters& counters,
                        const MaintenanceCancellation& cancel) noexcept;
// Called only after validating CURRENT and all leases. No disk reads here.
void BindCompact(IndexAdapter& adapter, const Manifest& manifest, const ManifestEntry& entry,
                 CompactPtr rows, CompactCounters& counters) noexcept;
namespace compact_test {
inline thread_local bool fail_allocation = false;
}
}  // namespace agent_io
