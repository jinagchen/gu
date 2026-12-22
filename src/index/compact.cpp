#include "compact.hpp"
#include "digest.hpp"
#include <windows.h>
#include <algorithm>
#include <cstring>

namespace agent_io {
namespace {
using Clock = std::chrono::steady_clock;
struct File {
    HANDLE handle;
    explicit File(const std::filesystem::path& path) : handle(CreateFileW(path.c_str(), GENERIC_READ,
        FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr)) {}
    ~File() { if (handle != INVALID_HANDLE_VALUE) CloseHandle(handle); }
    bool Read(void* dest, DWORD bytes) const noexcept {
        DWORD got = 0;
        return ReadFile(handle, dest, bytes, &got, nullptr) && got == bytes;
    }
};
struct Timer {
    CompactCounters& stats;
    Clock::time_point start = Clock::now();
    ~Timer() { stats.build_ns += static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count()); }
};
struct Release {
    std::shared_ptr<const BudgetReservation> reservation;
    CompactCounters* stats;
    void operator()(CompactRows* rows) noexcept {
        auto bytes = rows->charge;
        rows->~CompactRows();
        VirtualFree(rows, 0, MEM_RELEASE);
        stats->resident -= bytes;
        reservation.reset();
    }
};
}  // namespace

bool CompactKey::Matches(const Manifest& m, const ManifestEntry& entry) const noexcept {
    const auto& b = m.layout;
    return entry.kind != SegmentKind::base && instance == m.instance_id && uuid == entry.uuid &&
        graph == entry.content_sha256 && metadata == entry.metadata.sha256 && rows == entry.node_count &&
        block == m.block_bytes && layout.dimension == m.dimension && layout.dimension == b.dimension &&
        layout.row_bytes == b.row_bytes && layout.max_degree == b.max_degree &&
        layout.vector_offset == b.vector_offset && layout.neighbor_offset == b.neighbor_offset &&
        layout.metadata_offset == b.metadata_offset;
}

std::uint64_t CompactCharge(const CompactKey& key) noexcept {
    // Bound operands before multiplication. At most 4096 * (384 * 4 + 16).
    if (!key.rows || key.rows > 4096 || !key.layout.dimension || key.layout.dimension > 384 ||
        key.layout.row_bytes > 4096 || key.block != 4096) return 0;
    static_assert(sizeof(CompactRows) < 1024 && sizeof(CompactRows::Tag) == 16);
    return 4096 + AlignUp(key.rows * (sizeof(CompactRows::Tag) + 4ULL * key.layout.dimension), 4096);
}

CompactPtr BuildCompact(const CompactKey& key, const std::filesystem::path& directory,
                        ResourceGovernor& governor, CompactCounters& stats,
                        const MaintenanceCancellation& cancel) noexcept try {
    Timer timer{stats};
    const auto bytes = CompactCharge(key);
    if (!bytes) { ++stats.unsupported; return {}; }
    if (cancel.Check()) { ++stats.cancelled; return {}; }
    auto temp = governor.TryReserve({MemoryRegion::delta, kCompactScratch});
    if (std::holds_alternative<Error>(temp)) { ++stats.refused; return {}; }
    auto held = governor.TryReserve({MemoryRegion::delta, bytes});
    if (std::holds_alternative<Error>(held)) { ++stats.refused; return {}; }
    const auto live = stats.resident.load();
    stats.old_peak = (std::max)(stats.old_peak.load(), live);
    stats.peak = (std::max)(stats.peak.load(), live + bytes + kCompactScratch);
    if (compact_test::fail_allocation) throw std::bad_alloc();
    // One committed region; the header shares the first page with the payload.
    // The extra page in the charge also covers the shared_ptr control block.
    void* page = VirtualAlloc(nullptr, bytes - 4096 + sizeof(CompactRows),
                              MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (!page) throw std::bad_alloc();
    auto* header = new (page) CompactRows{};
    header->charge = bytes;
    stats.resident += bytes;
    CompactPtr result(header, Release{std::get<0>(std::move(held)), &stats});
    result->key = key;
    auto* tags = reinterpret_cast<CompactRows::Tag*>(header + 1);
    auto* vectors = reinterpret_cast<float*>(tags + key.rows);
    result->tags = tags;
    result->vectors = vectors;
    const auto bad = [&]() -> CompactPtr {
        if (cancel.Check()) ++stats.cancelled;
        else ++stats.failed;
        return {};
    };
    if (std::holds_alternative<Error>(ValidateLayout(key.layout, key.layout.dimension, key.block)))
        return bad();
    const auto path = directory / "graph.bin";
    const File graph(path), versions(directory / "versions.bin");
    // Keep the exact file pinned against modification while checking and copying.
    const auto digest = HashFile(path, &cancel, 8192);
    if (!std::holds_alternative<Digest>(digest) || std::get<Digest>(digest) != key.graph) return bad();
    std::array<std::byte, 4096> row;
    for (std::size_t i = 0; i < key.rows; ++i) {
        if (cancel.Check() || !graph.Read(row.data(), key.layout.row_bytes)) return bad();
        std::memcpy(tags + i, row.data() + key.layout.metadata_offset, sizeof(*tags));
        std::memcpy(vectors + i * key.layout.dimension, row.data() + key.layout.vector_offset,
                    key.layout.dimension * sizeof(float));
    }
    // Directory order is logical ID order. Its node is the only valid subscript.
    // Strictly increasing IDs and N matches in N slots imply a bijection.
    VectorId last = 0;
    std::array<std::byte, kVersionRecordBytes> record;
    for (std::size_t i = 0; i < key.rows; ++i) {
        if (cancel.Check() || !versions.Read(record.data(), kVersionRecordBytes)) return bad();
        auto decoded = DecodeVersionRecord(record);
        const auto* item = std::get_if<VersionRecord>(&decoded);
        if (!item || item->id <= last || item->node >= key.rows || tags[item->node].id != item->id ||
            tags[item->node].version != item->version) return bad();
        last = item->id;
    }
    ++stats.built;
    return result;
} catch (...) {
    ++stats.failed;
    return {};
}
}  // namespace agent_io
