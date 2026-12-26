#include "agent_io/engine.hpp"
#include "../index/compact.hpp"
#include "../benchmark/observation.hpp"
#include "agent_io/optimized_storage.hpp"
#include "agent_io/storage.hpp"

#include "maintenance_test_hook.hpp"
#include "query_test_hook.hpp"
#include "shutdown_test_hook.hpp"
#include "../index/delta.hpp"
#include "../index/digest.hpp"
#include "../index/graph.hpp"
#include "../index/maintenance_cancellation.hpp"
#include "../index/publish.hpp"
#include "../index/reader.hpp"
#include "../index/recovery.hpp"
#include "../index/search_scratch.hpp"
#include "../index/segment_writer.hpp"

#include <windows.h>

#include <algorithm>
#include <atomic>
#include <bit>
#include <condition_variable>
#include <cstring>
#include <limits>
#include <mutex>
#include <new>
#include <shared_mutex>
#include <system_error>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace agent_io {
namespace {

Error Failure(ErrorCode code, std::string message) {
    return Error{code, std::move(message)};
}

// Used from a catch block. Returning an error must work even after allocation fails.
Error CaughtError() noexcept {
    try {
        throw;
    } catch (const std::bad_alloc&) {
        return Error{ErrorCode::resource_exhausted, {}};
    } catch (const std::system_error& error) {
        return Error{ErrorCode::io_error, {}, error.code().value()};
    } catch (...) {
        return Error{ErrorCode::io_error, {}};
    }
}

using MaintenanceClock = MaintenanceCancellation::Clock;

MaintenanceClock::time_point AbsoluteDeadline(
    MaintenanceClock::time_point start, std::chrono::milliseconds timeout) {
    const auto latest = (MaintenanceClock::time_point::max)();
    if (timeout > std::chrono::duration_cast<std::chrono::milliseconds>(latest - start))
        return latest;
    return start + timeout;
}

class StaticLifetime final : public ReadViewLifetime {};

class ViewMutex {
public:
    using Deadline = std::chrono::steady_clock::time_point;

    void lock() {
        const std::lock_guard gate(admission_);
        view_.lock();
    }

    void lock_shared() {
        const std::lock_guard gate(admission_);
        view_.lock_shared();
    }

    bool try_lock_until(Deadline deadline) {
        const std::unique_lock gate(admission_, deadline);
        return gate.owns_lock() && view_.try_lock_until(deadline);
    }

    bool try_lock_shared_until(Deadline deadline) {
        const std::unique_lock gate(admission_, deadline);
        return gate.owns_lock() && view_.try_lock_shared_until(deadline);
    }

    bool try_lock_shared() {
        const std::unique_lock gate(admission_, std::try_to_lock);
        return gate.owns_lock() && view_.try_lock_shared();
    }

    void unlock() { view_.unlock(); }
    void unlock_shared() { view_.unlock_shared(); }

private:
    // An exclusive waiter holding the gate lets existing readers drain
    // without admitting another reader ahead of it.
    std::timed_mutex admission_;
    std::shared_timed_mutex view_;
};

struct QuerySlot {
    std::atomic<std::uint32_t>* count = nullptr;
    ~QuerySlot() { if (count) --*count; }
};

constexpr auto kQueryStateBytes = sizeof(QueryReadState) + sizeof(QuerySlot) + 256;

std::uint32_t BlocksPerRow(const NodeRecordLayout& layout, std::uint32_t block_bytes) {
    if (block_bytes == 0) return 1;
    return (std::max)(1u, layout.row_bytes / block_bytes);
}

double SquaredL2(const float* left, const float* right, std::uint32_t dimension) {
    double total = 0.0;
    for (std::uint32_t index = 0; index < dimension; ++index) {
        const double delta = static_cast<double>(left[index]) - static_cast<double>(right[index]);
        total += delta * delta;
    }
    return total;
}

bool AllFinite(std::span<const float> values) {
    for (const auto value : values) {
        const auto bits = std::bit_cast<std::uint32_t>(value);
        if ((bits & 0x7f800000u) == 0x7f800000u) return false;
    }
    return true;
}

std::optional<InstanceId> GeneratedUuid(std::wstring_view name) {
    std::array<char, 36> ascii{};
    if (name.size() != ascii.size()) return std::nullopt;
    for (std::size_t index = 0; index < ascii.size(); ++index) {
        if (name[index] > 127) return std::nullopt;
        ascii[index] = static_cast<char>(name[index]);
    }
    auto parsed = ParseUuid(std::string_view(ascii.data(), ascii.size()));
    if (const auto* uuid = std::get_if<InstanceId>(&parsed)) return *uuid;
    return std::nullopt;
}

Result<bool> RemoveSegmentDirectory(const std::filesystem::path& path) {
    constexpr DWORD non_regular = FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT;
    const auto attributes = GetFileAttributesW(path.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        const auto error = static_cast<int>(GetLastError());
        if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) return true;
        return Error{ErrorCode::io_error, "Cannot inspect a retired segment", error};
    }
    if ((attributes & non_regular) != FILE_ATTRIBUTE_DIRECTORY) return false;

    constexpr std::array files{L"graph.bin", L"versions.bin", L"segment.json"};
    std::error_code error;
    std::filesystem::directory_iterator entry(path, error), end;
    for (; !error && entry != end; entry.increment(error)) {
        const auto name = entry->path().filename().native();
        if (std::find(files.begin(), files.end(), name) == files.end()) return false;
        const auto child = GetFileAttributesW(entry->path().c_str());
        if (child == INVALID_FILE_ATTRIBUTES)
            return Error{ErrorCode::io_error, "Cannot inspect a retired segment file",
                         static_cast<int>(GetLastError())};
        if (child & non_regular) return false;
    }
    if (error)
        return Error{ErrorCode::io_error, "Cannot list a retired segment", error.value()};

    // Delete only the known files so unknown contents and junctions survive.
    for (const auto* name : files) {
        std::filesystem::remove(path / name, error);
        if (error)
            return Error{ErrorCode::io_error, "Cannot delete a retired segment file", error.value()};
    }
    std::filesystem::remove(path, error);
    if (error)
        return Error{ErrorCode::io_error, "Cannot delete a retired segment directory", error.value()};
    return true;
}

}  // namespace

struct Engine::Impl {
    EngineOptions options;
    std::filesystem::path directory;
    HANDLE lock = INVALID_HANDLE_VALUE;
    Manifest manifest;
    std::shared_ptr<ResourceGovernor> governor;
    std::shared_ptr<FileRegistry> registry;
    std::shared_ptr<MeteredReadBackend> backend;
    std::shared_ptr<OptimizedBlockReader> reader;
    CompactCounters compact;
    std::unique_ptr<IndexAdapter> adapter;
    VectorAccess* access = nullptr;
    ReadView view;
    std::shared_ptr<const ReadViewLifetime> lifetime = std::make_shared<StaticLifetime>();
    std::uint64_t unbudgeted_metadata_bytes = 0;
    std::uint64_t manifest_generation = 0;
    std::uint64_t live_count = 0;
    std::atomic<std::uint32_t> active_queries{0};
    mutable ViewMutex mutex;

    // An admitted foreground call holds a shared lock until it has finished
    // using the engine. Shutdown takes the exclusive lock after closing admission.
    std::shared_mutex operations_mutex;
    std::atomic<bool> stopping{false};
    std::once_flag shutdown_once;
    Result<Success> shutdown_result{Success{}};

    // --- stage 6: durable writes ---------------------------------------
    std::filesystem::path wal_directory;
    std::unique_ptr<DeltaLayer> delta;
    std::unique_ptr<WalWriter> wal;
    // Serialises publication: a write reserves a slot, appends, syncs, and only
    // then moves the prefix. One coordinator keeps the prefix and the WAL in
    // the same order without a second protocol.
    std::mutex publication_mutex;
    Sequence published_sequence = 0;
    std::mutex write_admission_mutex;
    std::condition_variable write_admission_cv;
    std::atomic<std::uint32_t> pending_writes{0};
    std::uint64_t wal_file_bytes = 0;
    std::uint64_t wal_bytes_written = 0;
    std::uint64_t logical_update_bytes = 0;
    std::uint64_t delta_resident_bytes = 0;
    std::uint64_t frame_bytes = 0;
    // Set when a sync failed after bytes may have reached the file. The engine
    // then refuses further writes rather than guess what the file contains.
    bool recovery_required = false;
    std::string recovery_message;

    // Recovery facts, kept for Stats and for the run artifacts.
    std::uint64_t replayed_records = 0;
    std::uint64_t discarded_tail_bytes = 0;
    std::uint64_t wal_files_scanned = 0;

    // --- stage 7: checkpoint, compaction and reclamation ---------------
    // One checkpoint or compaction at a time; the writer path is serialised by
    // publication_mutex, and this lock keeps the two maintenance shapes apart.
    std::timed_mutex maintenance_mutex;
    std::mutex maintenance_wait_mutex;
    std::condition_variable_any maintenance_cv;
    std::thread maintenance;
    std::uint64_t checkpoint_bytes_written = 0;
    std::uint64_t merge_bytes_written = 0;
    std::uint64_t checkpoints_completed = 0;
    std::uint64_t last_checkpoint_captured_rows = 0;
    std::uint64_t last_checkpoint_output_rows = 0;
    std::uint64_t last_merge_input_rows = 0;
    std::uint64_t last_merge_output_rows = 0;
    std::uint64_t last_merge_input_graph_bytes = 0;
    std::uint64_t last_checkpoint_stage_ns = 0;
    std::uint64_t last_merge_stage_ns = 0;
    // Visible IDs that no segment holds yet. The manifest may only count what
    // is stored, so this is what a publish adds to manifest.live_count.
    std::uint32_t pending_new_ids = 0;
    std::uint64_t compactions_completed = 0;
    std::uint64_t wal_files_reclaimed = 0;
    std::uint64_t segments_reclaimed = 0;
    mutable std::mutex maintenance_stats_mutex;
    std::uint64_t maintenance_errors = 0;
    std::string last_maintenance_error;
    int last_maintenance_system_error = 0;
    std::atomic<std::uint64_t> small_merges_skipped{0};
    std::atomic<std::uint64_t> maintenance_peak{0};
    std::atomic<std::uint64_t> recycle_pending{0};
    std::atomic<std::uint64_t> recycle_graph_bytes{0};
    struct RecycleEntry {
        std::filesystem::path path;
        std::uint64_t graph_bytes = 0;
    };
    bool reclamation_scan_complete = true;
    // Superseded segment directories. A generation is published before its
    // predecessor is dropped, so a deletion failure only costs disk, never
    // correctness; the queue is retried on every maintenance tick.
    std::vector<RecycleEntry> recycle_queue;

    ~Impl() noexcept {
        try {
            static_cast<void>(Shutdown());
        } catch (...) {
            // Best effort if shutdown coordination itself fails during destruction.
            if (lock != INVALID_HANDLE_VALUE) CloseHandle(lock);
        }
    }

    std::shared_lock<std::shared_mutex> AdmitOperation() {
        if (stopping.load()) return {};
        std::shared_lock guard(operations_mutex);
        if (stopping.load()) return {};
        return guard;
    }

    Result<std::shared_ptr<QueryReadState>> AdmitQuery() {
        auto active = active_queries.load();
        do {
            if (active >= options.max_queries)
                return Failure(ErrorCode::resource_exhausted, "Query admission capacity exhausted");
        } while (!active_queries.compare_exchange_weak(active, active + 1));

        QuerySlot rollback{&active_queries};
        auto slot = std::make_shared<QuerySlot>();
        slot->count = std::exchange(rollback.count, nullptr);
        auto reads = std::make_shared<QueryReadState>();
        reads->admission = std::move(slot);
        return reads;
    }

    std::uint64_t QueryWorkspaceLimit() const {
        return options.memory.workspace_bytes / options.max_queries;
    }

    Result<Success> ReserveQueryWorkspace(QueryReadState& reads, std::uint64_t scratch_bytes) {
        const auto limit = QueryWorkspaceLimit();
        if (limit < kQueryStateBytes || scratch_bytes > limit - kQueryStateBytes)
            return Failure(ErrorCode::resource_exhausted, "Query scratch exceeds per-query workspace");
        auto reservation = governor->TryReserve(
            {MemoryRegion::workspace, scratch_bytes + kQueryStateBytes});
        if (const auto* error = std::get_if<Error>(&reservation)) return *error;
        reads.workspace = std::get<std::shared_ptr<const BudgetReservation>>(std::move(reservation));
        return Success{};
    }

    void RequestStop() {
        {
            std::scoped_lock guard(write_admission_mutex, maintenance_wait_mutex);
            stopping.store(true);
        }
        write_admission_cv.notify_all();
        maintenance_cv.notify_all();
        maintenance_test::Observe(maintenance_test::Event::stop_requested);
    }

    const Result<Success>& Shutdown() {
        std::call_once(shutdown_once, [this] { shutdown_result = ShutdownOnce(); });
        return shutdown_result;
    }

    Result<Success> ShutdownOnce() {
        RequestStop();
        // The worker may be waiting for the view or maintenance lock. Join it
        // without holding either, so work already in progress can finish.
        if (maintenance.joinable()) maintenance.join();
        {
            // Every admitted operation has finished once this lock is acquired.
            const std::unique_lock drained(operations_mutex);
        }

        Result<Success> first_result{Success{}};
        const auto finish_step = [&](const auto& step) noexcept {
            Result<Success> outcome{Success{}};
            try {
                outcome = step();
            } catch (...) {
                outcome = CaughtError();
            }
            if (std::holds_alternative<Success>(first_result) &&
                std::holds_alternative<Error>(outcome))
                first_result = std::move(outcome);
        };

        if (wal) finish_step([&] {
            return shutdown_test::Report(shutdown_test::Step::wal_close, wal->Close());
        });
        wal.reset();
        delta.reset();
        if (reader) finish_step([&] {
            return shutdown_test::Report(shutdown_test::Step::reader_drain, reader->Drain());
        });
        access = nullptr;
        adapter.reset();
        reader.reset();
        backend.reset();
        registry.reset();
        governor.reset();
        if (lock != INVALID_HANDLE_VALUE) finish_step([&]() -> Result<Success> {
            const auto handle = std::exchange(lock, INVALID_HANDLE_VALUE);
            if (!CloseHandle(handle)) {
                const auto code = static_cast<int>(GetLastError());
                return Error{ErrorCode::io_error, "Cannot release the index lock", code};
            }
            return Success{};
        });
        return first_result;
    }

    // Rebuilds the snapshot the readers see. Called under the publication lock
    // so a captured view never mixes a new prefix with an old delta pin.
    void PublishView() {
        view.snapshot_sequence = published_sequence;
        view.live_count = live_count;
        view.delta_count = 0;
        if (delta && delta->CommittedCount() > 0 && view.delta_count < kMaxDeltaPins) {
            view.deltas[view.delta_count] = delta->CapturePin();
            ++view.delta_count;
        }
    }

    DeltaPin VisibleDeltaPrefix(const ReadView& snapshot) const {
        if (!delta) return {};
        for (std::uint32_t index = 0; index < snapshot.delta_count; ++index) {
            auto pin = snapshot.deltas[index];
            if (pin.segment != delta->CurrentSegmentId()) continue;
            // The single active layer stores WAL sequences in ascending order.
            pin.committed_prefix = (std::min)(pin.committed_prefix, delta->CommittedCount());
            while (pin.committed_prefix &&
                   delta->VersionAt(pin.committed_prefix - 1) > snapshot.snapshot_sequence)
                --pin.committed_prefix;
            return pin;
        }
        return {};
    }

    // True when the ID already has a row in a published segment, i.e. the
    // manifest's live count already includes it. Recovery needs this to tell a
    // genuinely new ID from an overwrite of a vector that was there all along.
    Result<bool> ExistsInBase(VectorId id) {
        for (std::uint32_t index = 0; index < view.segment_count; ++index) {
            const auto found = access->FindId(view.segments[index].id, id);
            if (const auto* error = std::get_if<Error>(&found)) return *error;
            if (std::get<std::optional<VersionDirectoryEntry>>(found).has_value()) return true;
        }
        return false;
    }

    // Highest version of `id` visible at `snapshot`, across the delta and every
    // segment. Existence questions must consult both, otherwise a fresh insert
    // would look absent to a duplicate check while a reader already sees it.
    Result<std::optional<Sequence>> VisibleVersion(VectorId id, Sequence snapshot,
                                                   std::chrono::steady_clock::time_point deadline) {
        std::optional<Sequence> best;
        if (delta) {
            const auto committed = delta->CommittedCount();
            for (std::uint32_t index = 0; index < committed; ++index) {
                if (index % 256 == 0 && std::chrono::steady_clock::now() >= deadline)
                    return Failure(ErrorCode::deadline_exceeded, "Write admission deadline expired");
                if (delta->IdAt(index) != id) continue;
                const auto version = delta->VersionAt(index);
                if (version > snapshot) continue;
                if (!best.has_value() || *best < version) best = version;
            }
        }
        for (std::uint32_t index = 0; index < view.segment_count; ++index) {
            if (std::chrono::steady_clock::now() >= deadline)
                return Failure(ErrorCode::deadline_exceeded, "Write admission deadline expired");
            const auto found = access->FindId(view.segments[index].id, id, deadline);
            if (const auto* error = std::get_if<Error>(&found)) return *error;
            const auto& entry = std::get<std::optional<VersionDirectoryEntry>>(found);
            if (!entry.has_value() || entry->version > snapshot) continue;
            if (!best.has_value() || *best < entry->version) best = entry->version;
        }
        return best;
    }

    // The single write path. Insert and Upsert differ only in whether an
    // existing ID is a conflict, so the durability protocol lives here once.
    Result<WriteReceipt> ApplyWrite(WalOperation operation, VectorId id,
                                    std::span<const float> values,
                                    const WriteOptions& write_options);

    // --- stage 7: checkpoint, compaction, reclamation -------------------
    bool MaintenanceEnabled() const noexcept {
        return options.rebuild_memory.has_value() && options.resources.max_disk_segments > 0;
    }
    bool CheckpointNeedsMerge(std::uint32_t active_segments) const {
        const auto on_disk = active_segments + recycle_pending.load();
        return active_segments >= kMaxManifestSegments ||
               on_disk + 2 > options.resources.max_disk_segments;
    }
    void ObserveSegments(std::uint64_t rows) const noexcept {
        if (auto* event = observation::active) {
            event->seq = published_sequence;
            event->checkpoint = manifest.checkpoint_sequence;
            event->pending = recycle_pending.load();
            event->input = rows;
            event->count = manifest.segment_count;
            for (unsigned i = 0; i < manifest.segment_count; ++i)
                event->rows[i] = manifest.segments[i].node_count;
        }
    }
    // Flushes the published delta prefix into a new segment and switches the
    // generation. Safe to call concurrently with readers; writers wait.
    Result<CheckpointReceipt> RunCheckpoint(MaintenanceClock::time_point deadline);
    // Rewrites an eligible set of immutable segments through the publish path.
    Result<Success> RunCompaction(MaintenanceClock::time_point deadline);
    Result<CheckpointReceipt> RunCheckpointLocked(const MaintenanceCancellation& cancellation);
    Result<Success> RunCompactionLocked(const MaintenanceCancellation& cancellation);
    Result<Success> RotateWalAfter(Sequence sequence);
    Result<Success> AdoptPublished(OpenedIndex&& opened);
    Result<Success> PublishAndAdopt(const Manifest& next, CompactPtr replica,
                                  const std::filesystem::path& staged_segment,
                                  const MaintenanceCancellation& cancellation);
    // Reads every row of every segment, keeping the newest version per ID.
    Result<std::vector<SegmentRecord>> ReadAllRows(
        VectorAccess& source, const ReadView& source_view, Sequence snapshot,
        std::uint64_t byte_budget, const MaintenanceCancellation& cancellation);
    void RecycleWalUpTo(Sequence target);
    void RecordMaintenanceFailure(const Error& error);
    void RecycleDue(std::size_t limit);
    void QueueRecycle(const std::filesystem::path& path, std::uint64_t graph_bytes = 0);
    void DiscardStaging(const std::filesystem::path& path);
    void ReclaimAfterOpen();
    Result<Success> SwitchMaintenanceBudget(BudgetMode mode);
    struct RestoreQueryBudget {
        Impl& engine;
        ~RestoreQueryBudget() noexcept;
    };
    std::uint64_t MaintenanceRowLimit() const noexcept;
    Result<std::shared_ptr<const BudgetReservation>> ReserveMaintenance(std::uint64_t rows);
    void RebuildCompact() noexcept;
    void MaintenanceLoop();
};


Engine::Engine(std::unique_ptr<Impl> impl) : impl_(std::move(impl)) {}

Engine::~Engine() = default;

Result<Success> Engine::Impl::RotateWalAfter(Sequence sequence) {
    if (!wal) return Success{};
    // An empty file has no synced group to close, and the writer refuses to
    // rotate one. Nothing to do: the next write simply continues in it.
    if (wal_file_bytes <= wal_detail::kWalHeaderBytes) return Success{};
    WalFileHeader header{};
    header.instance_id = manifest.instance_id;
    header.start_sequence = sequence + 1;
    Result<Success> rotated;
    try {
        rotated = wal->Rotate(header);
    } catch (...) {
        recovery_required = true;
        auto error = CaughtError();
        error.code = ErrorCode::recovery_required;
        return error;
    }
    if (const auto* error = std::get_if<Error>(&rotated)) {
        // The writer may already have created the next file; further writes
        // would guess which file the engine is on.
        recovery_required = true;
        recovery_message = error->message;
        return *error;
    }
    wal_file_bytes = wal_detail::kWalHeaderBytes;
    return Success{};
}

Result<std::vector<SegmentRecord>> Engine::Impl::ReadAllRows(
    VectorAccess& source, const ReadView& source_view, Sequence snapshot,
    std::uint64_t byte_budget, const MaintenanceCancellation& cancellation) {
    std::vector<SegmentRecord> rows;
    std::unordered_map<VectorId, std::size_t> position;
    std::uint64_t bytes = 0;
    for (std::uint32_t segment_index = 0; segment_index < source_view.segment_count;
         ++segment_index) {
        const auto segment = source_view.segments[segment_index].id;
        const auto nodes = source_view.segments[segment_index].node_count;
        for (std::uint64_t node = 0; node < nodes; ++node) {
            if (auto error = cancellation.Check()) return *error;
            auto stored = source.ReadVector(segment, static_cast<NativeNodeId>(node), snapshot,
                BlockReadOptions{ReadPriority::background, cancellation.deadline});
            if (const auto* error = std::get_if<Error>(&stored)) {
                if (error->code == ErrorCode::not_found) continue;
                return *error;
            }
            auto vector = std::get<StoredVector>(std::move(stored));
            bytes += vector.values.size() * sizeof(float) + sizeof(SegmentRecord);
            if (byte_budget != 0 && bytes > byte_budget)
                return Failure(ErrorCode::resource_exhausted,
                               "Compaction exceeds its reserved workspace");
            const auto found = position.find(vector.id);
            if (found == position.end()) {
                position.emplace(vector.id, rows.size());
                SegmentRecord record;
                record.id = vector.id;
                record.version = vector.version;
                record.values = std::move(vector.values);
                rows.push_back(std::move(record));
            } else if (rows[found->second].version < vector.version) {
                // A newer version in another segment wins; the version rule is
                // the same one queries use, so a merge cannot change results.
                rows[found->second].version = vector.version;
                rows[found->second].values = std::move(vector.values);
            }
        }
    }
    return rows;
}

Result<Success> Engine::Impl::AdoptPublished(OpenedIndex&& opened) {
    if (opened.manifest.segment_count > kMaxSegmentRefs)
        return Failure(ErrorCode::corruption, "Published manifest exceeds the view capacity");
    auto* next_access = dynamic_cast<VectorAccess*>(opened.adapter.get());
    if (next_access == nullptr)
        return Failure(ErrorCode::unsupported, "Adapter does not expose point reads");
    adapter = std::move(opened.adapter);
    access = next_access;
    manifest = opened.manifest;
    manifest_generation = manifest.generation;
    unbudgeted_metadata_bytes = opened.unbudgeted_metadata_bytes;
    view.instance_id = manifest.instance_id;
    view.manifest_generation = manifest.generation;
    view.view_generation = view.view_generation + 1;
    view.snapshot_sequence = published_sequence;
    view.live_count = live_count;
    view.segment_count = manifest.segment_count;
    for (std::uint32_t index = 0; index < manifest.segment_count; ++index) {
        const auto& entry = manifest.segments[index];
        SegmentDescriptor& descriptor = view.segments[index];
        descriptor.id = entry.id;
        descriptor.generation = entry.generation;
        descriptor.kind = entry.kind;
        descriptor.covered_sequence = entry.covered_sequence;
        descriptor.node_count = entry.node_count;
        descriptor.file_bytes = entry.file_bytes;
        descriptor.block_bytes = manifest.block_bytes;
        descriptor.layout = manifest.layout;
        descriptor.has_version_directory = true;
        descriptor.content_sha256 = entry.content_sha256;
    }
    return Success{};
}

Result<Success> Engine::Impl::PublishAndAdopt(const Manifest& next, CompactPtr replica,
                                            const std::filesystem::path& staged_segment,
                                            const MaintenanceCancellation& cancellation) {
    const auto stop_for_recovery = [this, &next](const Error& error) {
        recovery_required = true;
        recovery_message = "Cannot adopt generation " + std::to_string(next.generation) +
                           ": " + error.message;
        return Error{ErrorCode::recovery_required, recovery_message, error.system_error};
    };
    bool replacement_attempted = false;
    try {
        const auto published = PublishManifest(directory, next, cancellation, &replacement_attempted);
        observation::Step(observation::versions);  // Reopen/adopt for maintenance.
        if (const auto* error = std::get_if<Error>(&published)) {
            if (error->code == ErrorCode::recovery_required) return stop_for_recovery(*error);
            replacement_attempted = false; // The previous CURRENT was verified or never replaced.
            QueueRecycle(staged_segment);
            return *error;
        }
        // CURRENT already names this generation. Finish adoption despite expiry or shutdown.
        maintenance_test::Observe(maintenance_test::Event::current_replaced, cancellation.deadline);
        const PriorGeneration previous{manifest, *adapter};
        auto opened = OpenIndexDirectory(directory, reader, registry, options.block_bytes,
                                         options.max_inflight_reads, &previous);
        if (const auto* error = std::get_if<Error>(&opened)) return stop_for_recovery(*error);
        if (replica) {
            auto& verified = std::get<OpenedIndex>(opened);
            const auto& expected = next.segments[next.segment_count - 1];
            replica->segment = expected.id;
            replica->generation = expected.generation;
            if (verified.manifest.generation == next.generation && verified.manifest.segment_count)
                BindCompact(*verified.adapter, verified.manifest,
                            verified.manifest.segments[verified.manifest.segment_count - 1],
                            std::move(replica), compact);
            else ++compact.mismatch;
        }
        const auto adopted = AdoptPublished(std::get<OpenedIndex>(std::move(opened)));
        if (const auto* error = std::get_if<Error>(&adopted)) return stop_for_recovery(*error);
        return Success{};
    } catch (...) {
        auto error = CaughtError();
        if (replacement_attempted || recovery_required) {
            recovery_required = true;
            error.code = ErrorCode::recovery_required;
        } else {
            try {
                QueueRecycle(staged_segment);
            } catch (...) {
                // Open scans for unpublished segments if queuing fails here.
            }
        }
        return error;
    }
}

void Engine::Impl::RecycleWalUpTo(Sequence target) {
    std::uint64_t failed = 0;
    auto removed = RecycleWalFiles(wal_directory, manifest.instance_id, target, &failed);
    if (const auto* error = std::get_if<Error>(&removed)) {
        RecordMaintenanceFailure(*error);
        return;
    }
    wal_files_reclaimed += std::get<std::uint64_t>(removed);
}

void Engine::Impl::RecordMaintenanceFailure(const Error& error) {
    std::lock_guard stats(maintenance_stats_mutex);
    ++maintenance_errors;
    last_maintenance_error = error.message;
    last_maintenance_system_error = error.system_error;
}

void Engine::Impl::QueueRecycle(const std::filesystem::path& path, std::uint64_t graph_bytes) {
    recycle_queue.push_back({path, graph_bytes});
    recycle_graph_bytes.fetch_add(graph_bytes);
    recycle_pending.store(recycle_queue.size());
}

void Engine::Impl::DiscardStaging(const std::filesystem::path& path) {
    if (std::holds_alternative<Error>(RemoveSegmentDirectory(path))) QueueRecycle(path);
}

void Engine::Impl::ReclaimAfterOpen() {
    constexpr std::size_t scan_limit = 4096;
    const auto collect = [this](const std::filesystem::path& parent, bool staged) {
        const auto attributes = GetFileAttributesW(parent.c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES) {
            const auto error = static_cast<int>(GetLastError());
            if (error != ERROR_FILE_NOT_FOUND && error != ERROR_PATH_NOT_FOUND) {
                reclamation_scan_complete = false;
                RecordMaintenanceFailure(
                    {ErrorCode::io_error, "Cannot inspect the reclamation directory", error});
            }
            return;
        }
        if ((attributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) !=
            FILE_ATTRIBUTE_DIRECTORY) {
            reclamation_scan_complete = false;
            RecordMaintenanceFailure(
                Failure(ErrorCode::io_error, "The reclamation directory is not a regular directory"));
            return;
        }

        std::error_code error;
        std::size_t scanned = 0;
        std::filesystem::directory_iterator entry(parent, error), end;
        for (; !error && entry != end && scanned < scan_limit; entry.increment(error), ++scanned) {
            const auto path = entry->path();
            const auto filename = path.filename().native();
            std::wstring_view uuid_text(filename);
            if (staged) {
                if (uuid_text.starts_with(L"checkpoint-"))
                    uuid_text.remove_prefix(std::wstring_view(L"checkpoint-").size());
                else if (uuid_text.starts_with(L"merge-"))
                    uuid_text.remove_prefix(std::wstring_view(L"merge-").size());
                else
                    continue;
            }
            const auto id = GeneratedUuid(uuid_text);
            if (!id) continue;
            if (!staged &&
                std::any_of(manifest.segments.begin(),
                            manifest.segments.begin() + manifest.segment_count,
                            [&id](const ManifestEntry& segment) { return segment.uuid == *id; }))
                continue;
            QueueRecycle(path);
        }
        if (error) {
            reclamation_scan_complete = false;
            RecordMaintenanceFailure(
                {ErrorCode::io_error, "Cannot list the reclamation directory", error.value()});
        } else if (entry != end) {
            reclamation_scan_complete = false;
            RecordMaintenanceFailure(
                Failure(ErrorCode::resource_exhausted, "Reclamation directory scan reached its limit"));
        }
    };
    // The validated CURRENT is the only live generation when the instance
    // lock is held during Open. Earlier or abandoned segments have no leases.
    collect(directory / "segments", false);
    collect(directory, true);
    RecycleDue(recycle_queue.size());
}

Result<Success> Engine::Impl::SwitchMaintenanceBudget(BudgetMode mode) {
    const auto current = governor->Mode();
    if (current == mode) return Success{};
    const auto& target = mode == BudgetMode::query ? options.memory : *options.rebuild_memory;
    auto switched = governor->TrySwitchMode(mode);
    const auto& source = current == BudgetMode::query ? options.memory : *options.rebuild_memory;
    if (std::holds_alternative<Error>(switched) && target.cache_bytes < source.cache_bytes) {
        reader->EvictUnpinnedCache();
        switched = governor->TrySwitchMode(mode);
    }
    if (std::holds_alternative<Error>(switched))
        return Failure(ErrorCode::resource_exhausted, mode == BudgetMode::query
            ? "Live reservations prevent restoring the query budget"
            : "Live reservations do not fit the rebuild budget");
    return Success{};
}

Engine::Impl::RestoreQueryBudget::~RestoreQueryBudget() noexcept {
    // The task's locals are gone and the maintenance lock is still held.
    try {
        const auto restored = engine.SwitchMaintenanceBudget(BudgetMode::query);
        if (const auto* error = std::get_if<Error>(&restored))
            engine.RecordMaintenanceFailure(*error);
    } catch (...) {
        // A failed restore leaves the governor in rebuild. The next tick retries.
    }
}

constexpr auto kMaintenanceFixedBytes = std::uint64_t{2} << 20;

std::uint64_t MaintenanceBytesPerRow(const Manifest& manifest) noexcept {
    return std::uint64_t{manifest.layout.row_bytes} +
           2 * std::uint64_t{manifest.dimension} * sizeof(float) +
           5 * std::uint64_t{manifest.layout.max_degree} * sizeof(GraphEdge) + 512;
}

std::uint64_t Engine::Impl::MaintenanceRowLimit() const noexcept {
    const auto limit = options.rebuild_memory
        ? (std::min)(options.rebuild_memory->workspace_bytes, options.resources.background_workspace_bytes)
        : options.memory.workspace_bytes;
    return limit < kMaintenanceFixedBytes ? 0 :
        (limit - kMaintenanceFixedBytes) / MaintenanceBytesPerRow(manifest);
}

Result<std::shared_ptr<const BudgetReservation>> Engine::Impl::ReserveMaintenance(
    std::uint64_t rows) {
    if (!reclamation_scan_complete)
        return Failure(ErrorCode::resource_exhausted,
                       "Maintenance requires a complete segment directory scan");
    if (rows > MaintenanceRowLimit())
        return Failure(ErrorCode::resource_exhausted,
                       "Maintenance output exceeds the configured workspace budget");
    const auto estimate = kMaintenanceFixedBytes + rows * MaintenanceBytesPerRow(manifest);
    if (observation::active) observation::active->requested = estimate;
    const auto disk_per_row = std::uint64_t{manifest.layout.row_bytes} + kVersionRecordBytes;
    const auto disk_bytes = kMaintenanceFixedBytes + rows * disk_per_row;
    std::error_code disk_error;
    const auto disk = std::filesystem::space(directory, disk_error);
    if (disk_error)
        return Error{ErrorCode::io_error, "Cannot measure free space before maintenance",
                     disk_error.value()};
    if (disk.available < options.resources.min_free_disk_bytes ||
        disk_bytes > disk.available - options.resources.min_free_disk_bytes)
        return Failure(ErrorCode::resource_exhausted,
                       "Maintenance would exceed the available staging disk budget");
    if (options.rebuild_memory) {
        const auto switched = SwitchMaintenanceBudget(BudgetMode::rebuild);
        if (const auto* error = std::get_if<Error>(&switched)) return *error;
    }
    auto reservation = governor->TryReserve({MemoryRegion::workspace, estimate});
    if (std::holds_alternative<Error>(reservation))
        return Failure(ErrorCode::resource_exhausted,
                       "Maintenance workspace is unavailable under the active budget");
    maintenance_peak.store((std::max)(maintenance_peak.load(), estimate));
    if (observation::active) observation::active->granted = estimate;
    return reservation;
}

void Engine::Impl::RecycleDue(std::size_t limit) {
    static_cast<void>(registry->CollectRetired());
    std::size_t attempted = 0;
    auto item = recycle_queue.begin();
    while (item != recycle_queue.end() && attempted < limit) {
        ++attempted;
        const auto removed = RemoveSegmentDirectory(item->path);
        if (std::holds_alternative<Error>(removed)) {
            // A reader may still hold a handle. Retry on the next tick.
            ++item;
            continue;
        }
        recycle_graph_bytes.fetch_sub(item->graph_bytes);
        item = recycle_queue.erase(item);
        recycle_pending.store(recycle_queue.size());
        if (std::get<bool>(removed)) ++segments_reclaimed;
    }
    // Rotate attempted failures behind untouched entries so blocked cleanup
    // does not starve later directories.
    if (item != recycle_queue.end())
        std::rotate(recycle_queue.begin(), item, recycle_queue.end());
}

Result<CheckpointReceipt> Engine::Impl::RunCheckpoint(MaintenanceClock::time_point deadline) {
    const MaintenanceCancellation cancellation{deadline, stopping};
    constexpr auto waiting = "Checkpoint timed out waiting for maintenance";
    if (auto error = cancellation.Check(waiting)) return *error;
    const std::unique_lock maintenance_guard(maintenance_mutex, deadline);
    if (auto error = cancellation.Check(waiting)) return *error;
    if (!maintenance_guard.owns_lock()) return Failure(ErrorCode::deadline_exceeded, waiting);
    maintenance_test::Observe(maintenance_test::Event::checkpoint_started, deadline);
    std::optional<observation::Scope> observed;
    if (observation::enabled) observed.emplace("checkpoint");
    RecycleDue(4);
    if (auto error = cancellation.Check()) return *error;
    const auto restored = SwitchMaintenanceBudget(BudgetMode::query);
    if (const auto* error = std::get_if<Error>(&restored)) return *error;
    const RestoreQueryBudget restore{*this};
    auto result = [&]() -> Result<CheckpointReceipt> {
        try {
            return RunCheckpointLocked(cancellation);
        } catch (...) {
            return CaughtError();
        }
    }();
    if (const auto* error = std::get_if<Error>(&result); error && error->code != ErrorCode::closed)
        RecordMaintenanceFailure(*error);
    RecycleDue(4);
    if (observed) {
        if (auto* issue = std::get_if<Error>(&result)) {
            if (issue->code == ErrorCode::closed && stopping.load()) observed->event.reason = "closed";
            else observed->Failure(issue->message);
        }
        observed->event.retired = recycle_pending.load();
        observed->event.reclaimed = segments_reclaimed;
    }
    return result;
}

Result<CheckpointReceipt> Engine::Impl::RunCheckpointLocked(
    const MaintenanceCancellation& cancellation) {
    std::shared_ptr<const BudgetReservation> workspace;
    std::vector<SegmentRecord> records;
    Sequence target = 0;
    std::uint32_t frozen = 0;
    std::uint32_t captured_new = 0;
    std::uint32_t dimension = 0;
    std::uint32_t block_bytes = 0;
    NodeRecordLayout layout;
    std::string builder_name;
    std::string builder_parameters;
    {
        constexpr auto waiting = "Checkpoint timed out waiting for the view";
        std::unique_lock guard(mutex, cancellation.deadline);
        if (auto error = cancellation.Check(waiting)) return *error;
        if (!guard.owns_lock()) return Failure(ErrorCode::deadline_exceeded, waiting);
        if (recovery_required) return Error{ErrorCode::recovery_required, recovery_message};
        if (!delta)
            return Failure(ErrorCode::unsupported,
                           "This index has no delta budget; there is nothing to checkpoint");
        target = published_sequence;
        frozen = delta->CommittedCount();
        ObserveSegments(frozen);
        captured_new = pending_new_ids;
        if (frozen == 0) {
            CheckpointReceipt receipt;
            receipt.target_sequence = target;
            receipt.checkpoint_sequence = manifest.checkpoint_sequence;
            receipt.manifest_generation = manifest.generation;
            return receipt;
        }
        if (manifest.segment_count >= kMaxManifestSegments)
            return Failure(ErrorCode::resource_exhausted,
                           "The manifest segment budget is full; compaction is required");
        if (CheckpointNeedsMerge(manifest.segment_count))
            return Failure(ErrorCode::resource_exhausted,
                           "The disk segment budget needs a slot reserved for compaction");
        auto reserved = ReserveMaintenance(frozen);
        if (const auto* error = std::get_if<Error>(&reserved)) return *error;
        workspace = std::get<std::shared_ptr<const BudgetReservation>>(std::move(reserved));
        if (auto error = cancellation.Check()) return *error;
        dimension = manifest.dimension;
        block_bytes = manifest.block_bytes;
        layout = manifest.layout;
        builder_name = std::string(ManifestTextView(manifest.adapter.name));
        builder_parameters = std::string(ManifestTextView(manifest.adapter.parameters));
        // One directory row per ID: an older version is already hidden by the
        // version rule and would only make the directory ambiguous.
        std::unordered_map<VectorId, std::uint32_t> newest;
        newest.reserve(frozen);
        for (std::uint32_t index = 0; index < frozen; ++index) {
            if (auto error = cancellation.Check()) return *error;
            const auto id = delta->IdAt(index);
            const auto found = newest.find(id);
            if (found == newest.end())
                newest.emplace(id, index);
            else if (delta->VersionAt(found->second) < delta->VersionAt(index))
                found->second = index;
        }
        records.reserve(newest.size());
        for (const auto& item : newest) {
            if (auto error = cancellation.Check()) return *error;
            SegmentRecord record;
            record.id = item.first;
            record.version = delta->VersionAt(item.second);
            const auto values = delta->ValuesAt(item.second);
            record.values.assign(values.begin(), values.end());
            records.push_back(std::move(record));
        }
        // Close the WAL epoch here: everything up to the target is now in a
        // file nothing will append to, so the publish below may reclaim it
        // without touching a byte written afterwards.
        if (auto error = cancellation.Check()) return *error;
        const auto rotated = RotateWalAfter(target);
        if (const auto* error = std::get_if<Error>(&rotated)) return *error;
    }

    // The segment is built outside the view lock: queries keep running against
    // the old generation while it is staged. Only the switch is exclusive.
    const auto staging = directory / ("checkpoint-" + FormatUuid(NewInstanceId()));
    SegmentWriteRequest request;
    request.staging_directory = staging;
    request.dimension = dimension;
    request.block_bytes = block_bytes;
    request.layout = layout;
    request.records = std::move(records);
    request.builder = builder_name;
    request.builder_version = "1.0.0";
    request.parameters = builder_parameters;
    const auto stage_started = MaintenanceClock::now();
    auto written = WriteSegment(request, cancellation);
    const auto stage_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        MaintenanceClock::now() - stage_started).count();
    if (const auto* error = std::get_if<Error>(&written)) {
        DiscardStaging(staging);
        return *error;
    }
    const auto artifact = std::get<SegmentArtifact>(std::move(written));
    maintenance_test::Observe(maintenance_test::Event::checkpoint_staged, cancellation.deadline);
    if (auto error = cancellation.Check()) {
        DiscardStaging(staging);
        return *error;
    }

    std::error_code path_error;
    const auto segments_directory = directory / "segments";
    std::filesystem::create_directories(segments_directory, path_error);
    if (path_error) {
        DiscardStaging(staging);
        return Failure(ErrorCode::io_error, "Cannot create the segments directory");
    }
    CompactPtr replica;
    if (options.compact_delta) {
        const CompactKey key{manifest.instance_id, artifact.uuid, artifact.graph_sha256,
                             artifact.metadata_sha256, layout, artifact.node_count, block_bytes};
        replica = BuildCompact(key, staging, *governor, compact, cancellation);
    }
    const auto segment_directory = segments_directory / FormatUuid(artifact.uuid);
    if (auto error = cancellation.Check()) {
        DiscardStaging(staging);
        return *error;
    }
    if (!SegmentRename()(staging.c_str(), segment_directory.c_str(), MOVEFILE_WRITE_THROUGH)) {
        const auto code = static_cast<int>(GetLastError());
        DiscardStaging(staging);
        return Error{ErrorCode::io_error, "Cannot move the segment into place", code};
    }

    constexpr auto waiting = "Checkpoint timed out waiting to publish";
    observation::Step(observation::lock);
    if (auto error = cancellation.Check(waiting)) {
        DiscardStaging(segment_directory);
        return *error;
    }
    std::unique_lock guard(mutex, cancellation.deadline);
    if (auto error = cancellation.Check(waiting)) {
        QueueRecycle(segment_directory);
        return *error;
    }
    if (!guard.owns_lock()) {
        QueueRecycle(segment_directory);
        return Failure(ErrorCode::deadline_exceeded, waiting);
    }
    std::lock_guard<std::mutex> publication(publication_mutex);
    if (recovery_required) {
        QueueRecycle(segment_directory);
        return Error{ErrorCode::recovery_required, recovery_message};
    }
    Manifest next = manifest;
    const auto generation = NextManifestGeneration(directory, manifest.generation, cancellation);
    if (const auto* error = std::get_if<Error>(&generation)) {
        QueueRecycle(segment_directory);
        return *error;
    }
    next.generation = std::get<Generation>(generation);
    next.checkpoint_sequence = target;
    next.wal_replay_after = target;
    // live_count counts what segments store. Writes that arrived while this
    // segment was being built are still only in the delta, so they are not part
    // of it yet -- the counter carries them to the next publish.
    const std::uint32_t stored_after = static_cast<std::uint32_t>(
        manifest.live_count + captured_new);
    next.live_count = stored_after;
    SegmentId highest = 0;
    for (std::uint32_t index = 0; index < next.segment_count; ++index)
        highest = (std::max)(highest, next.segments[index].id);
    auto& entry = next.segments[next.segment_count];
    entry.id = highest + 1;
    entry.uuid = artifact.uuid;
    entry.generation = next.generation;
    entry.kind = SegmentKind::flushed_delta;
    entry.covered_sequence = target;
    entry.node_count = artifact.node_count;
    entry.file_bytes = artifact.graph_bytes;
    entry.content_sha256 = artifact.graph_sha256;
    const auto metadata_text = SetManifestText(
        entry.metadata.path, "segments/" + FormatUuid(artifact.uuid) + "/segment.json");
    if (const auto* error = std::get_if<Error>(&metadata_text)) {
        QueueRecycle(segment_directory);
        return *error;
    }
    entry.metadata.logical_bytes = artifact.metadata_bytes;
    entry.metadata.physical_bytes = artifact.metadata_bytes;
    entry.metadata.sha256 = artifact.metadata_sha256;
    next.segment_count = manifest.segment_count + 1;

    observation::Step(observation::publish);
    const auto adopted = PublishAndAdopt(next, std::move(replica), segment_directory, cancellation);
    if (const auto* error = std::get_if<Error>(&adopted)) return *error;
    static_cast<void>(delta->RetirePrefix(frozen));
    pending_new_ids -= pending_new_ids > captured_new ? captured_new : pending_new_ids;
    PublishView();
    checkpoint_bytes_written += artifact.staged_bytes;
    ++checkpoints_completed;
    last_checkpoint_captured_rows = frozen;
    last_checkpoint_output_rows = artifact.node_count;
    last_checkpoint_stage_ns = static_cast<std::uint64_t>(stage_ns);
    if (auto* event = observation::active) {
        event->stage = last_checkpoint_stage_ns;
        event->output = artifact.node_count;
    }
    CheckpointReceipt receipt;
    receipt.target_sequence = target;
    receipt.checkpoint_sequence = manifest.checkpoint_sequence;
    receipt.manifest_generation = manifest.generation;
    guard.unlock();
    RecycleWalUpTo(target);
    RecycleDue(4);
    return receipt;
}

Result<Success> Engine::Impl::RunCompaction(MaintenanceClock::time_point deadline) {
    const MaintenanceCancellation cancellation{deadline, stopping};
    constexpr auto waiting = "Compaction timed out waiting for maintenance";
    if (auto error = cancellation.Check(waiting)) return *error;
    const std::unique_lock maintenance_guard(maintenance_mutex, deadline);
    if (auto error = cancellation.Check(waiting)) return *error;
    if (!maintenance_guard.owns_lock()) return Failure(ErrorCode::deadline_exceeded, waiting);
    maintenance_test::Observe(maintenance_test::Event::compaction_started, deadline);
    std::optional<observation::Scope> observed;
    if (observation::enabled) observed.emplace("merge");
    RecycleDue(4);
    if (auto error = cancellation.Check()) return *error;
    const auto restored = SwitchMaintenanceBudget(BudgetMode::query);
    if (const auto* error = std::get_if<Error>(&restored)) return *error;
    const RestoreQueryBudget restore{*this};
    auto result = RunCompactionLocked(cancellation);
    RecycleDue(4);
    if (observed) {
        if (auto* issue = std::get_if<Error>(&result)) {
            if (issue->code == ErrorCode::closed && stopping.load()) observed->event.reason = "closed";
            else observed->Failure(issue->message);
        }
        observed->event.retired = recycle_pending.load();
        observed->event.reclaimed = segments_reclaimed;
    }
    return result;
}

Result<Success> Engine::Impl::RunCompactionLocked(const MaintenanceCancellation& cancellation) {
    std::shared_ptr<const BudgetReservation> workspace;
    Sequence materialized = 0;
    std::uint32_t dimension = 0;
    std::uint32_t block_bytes = 0;
    NodeRecordLayout layout;
    std::string builder_name;
    std::string builder_parameters;
    ReadView source_view;
    VectorAccess* source = nullptr;
    std::vector<RecycleEntry> superseded;
    std::vector<FileId> superseded_files;
    std::unordered_set<SegmentId> compacted;
    std::uint64_t input_rows = 0, input_graph_bytes = 0;
    {
        constexpr auto waiting = "Compaction timed out waiting for the view";
        std::shared_lock guard(mutex, cancellation.deadline);
        if (auto error = cancellation.Check(waiting)) return *error;
        if (!guard.owns_lock()) return Failure(ErrorCode::deadline_exceeded, waiting);
        if (recovery_required) return Error{ErrorCode::recovery_required, recovery_message};
        if (manifest.segment_count < 2) return Success{};
        ObserveSegments(0);
        const auto retiring = recycle_pending.load();
        const auto on_disk = manifest.segment_count + retiring;
        // Existing indexes can already have every FORMAT-1 slot occupied.
        // Allow one merge output to repair that state when no retired segment remains.
        const bool legacy_full = manifest.segment_count == kMaxManifestSegments &&
            options.resources.max_disk_segments == kMaxManifestSegments && retiring == 0;
        if (on_disk >= options.resources.max_disk_segments && !legacy_full)
            return Failure(ErrorCode::resource_exhausted, "The disk segment budget is exhausted");
        // A merge rewrites everything it reads, so a set of nearly empty
        // segments is not worth the I/O yet; the next tick tries again.
        if (!CheckpointNeedsMerge(manifest.segment_count) && options.merge_min_bytes != 0) {
            std::uint64_t live_bytes = 0;
            for (std::uint32_t index = 0; index < manifest.segment_count; ++index)
                live_bytes += manifest.segments[index].file_bytes;
            if (live_bytes < options.merge_min_bytes) {
                ++small_merges_skipped;
                return Success{};
            }
        }
        std::vector<std::uint32_t> eligible;
        for (std::uint32_t index = 0; index < manifest.segment_count; ++index) {
            if (!options.preserve_base_on_merge || manifest.segments[index].kind != SegmentKind::base)
                eligible.push_back(index);
        }
        if (eligible.size() < 2) {
            if (CheckpointNeedsMerge(manifest.segment_count))
                return Failure(ErrorCode::resource_exhausted,
                               "No eligible segment pair fits the manifest slot limit");
            return Success{};
        }
        if (options.preserve_base_on_merge) {
            // Fold the smallest runs first. Merging every run that happens to
            // fit keeps rewriting the largest run and leaves fewer ways to
            // free a slot once that run reaches the workspace limit.
            std::stable_sort(eligible.begin(), eligible.end(), [&](auto left, auto right) {
                return manifest.segments[left].node_count < manifest.segments[right].node_count;
            });
            eligible.resize(2);
        }
        std::uint64_t rows = 0;
        for (const auto index : eligible) rows += manifest.segments[index].node_count;
        if (auto* event = observation::active) {
            event->input = rows;
            event->requested = kMaintenanceFixedBytes + rows * MaintenanceBytesPerRow(manifest);
        }
        if (options.preserve_base_on_merge &&
            (rows > MaintenanceRowLimit() ||
             rows > kMaxAdjacencyWork / manifest.dimension / rows)) {
            // At the soft target we can still checkpoint another run. A newly
            // published run may form a pair that fits with one of these runs.
            if (!CheckpointNeedsMerge(manifest.segment_count)) {
                if (observation::active) observation::active->reason = "soft_defer";
                return Success{};
            }
            return Failure(ErrorCode::resource_exhausted,
                           "No eligible segment pair fits the maintenance budget");
        }
        using Reservation = std::shared_ptr<const BudgetReservation>;
        if (auto error = cancellation.Check()) return *error;
        auto reserved = ReserveMaintenance(rows);
        if (const auto* error = std::get_if<Error>(&reserved)) return *error;
        workspace = std::get<Reservation>(std::move(reserved));
        materialized = manifest.checkpoint_sequence;
        dimension = manifest.dimension;
        block_bytes = manifest.block_bytes;
        layout = manifest.layout;
        builder_name = std::string(ManifestTextView(manifest.adapter.name));
        builder_parameters = std::string(ManifestTextView(manifest.adapter.parameters));
        source_view = view;
        source_view.segment_count = 0;
        source = access;
        for (const auto index : eligible) {
            const auto& segment = manifest.segments[index];
            compacted.insert(segment.id);
            superseded.push_back({directory / "segments" / FormatUuid(segment.uuid),
                                  segment.file_bytes});
            input_rows += segment.node_count;
            input_graph_bytes += segment.file_bytes;
            const auto files = source->SegmentFiles(segment.id);
            superseded_files.insert(superseded_files.end(), files.begin(), files.end());
        }
        for (std::uint32_t index = 0; index < view.segment_count; ++index)
            if (compacted.contains(view.segments[index].id))
                source_view.segments[source_view.segment_count++] = view.segments[index];
    }
    // The maintenance lock prevents another publication from dropping the
    // source adapter and its file leases while this scan runs.
    observation::Step(observation::background);
    auto read = ReadAllRows(*source, source_view, materialized, workspace->Charge().bytes,
                           cancellation);
    if (const auto* error = std::get_if<Error>(&read)) return *error;
    auto rows = std::get<std::vector<SegmentRecord>>(std::move(read));
    if (rows.empty())
        return Failure(ErrorCode::not_found, "Compaction found no rows to merge");

    const auto staging = directory / ("merge-" + FormatUuid(NewInstanceId()));
    SegmentWriteRequest request;
    request.staging_directory = staging;
    request.dimension = dimension;
    request.block_bytes = block_bytes;
    request.layout = layout;
    request.records = std::move(rows);
    request.builder = builder_name;
    request.builder_version = "1.0.0";
    request.parameters = builder_parameters;
    const auto stage_started = MaintenanceClock::now();
    auto written = WriteSegment(request, cancellation);
    const auto stage_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        MaintenanceClock::now() - stage_started).count();
    if (const auto* error = std::get_if<Error>(&written)) {
        DiscardStaging(staging);
        return *error;
    }
    const auto artifact = std::get<SegmentArtifact>(std::move(written));
    if (auto error = cancellation.Check()) {
        DiscardStaging(staging);
        return *error;
    }
    std::error_code path_error;
    const auto segments_directory = directory / "segments";
    std::filesystem::create_directories(segments_directory, path_error);
    if (path_error) {
        DiscardStaging(staging);
        return Failure(ErrorCode::io_error, "Cannot create the segments directory");
    }
    CompactPtr replica;
    if (options.compact_delta) {
        const CompactKey key{manifest.instance_id, artifact.uuid, artifact.graph_sha256,
                             artifact.metadata_sha256, layout, artifact.node_count, block_bytes};
        replica = BuildCompact(key, staging, *governor, compact, cancellation);
    }
    const auto segment_directory = segments_directory / FormatUuid(artifact.uuid);
    if (auto error = cancellation.Check()) {
        DiscardStaging(staging);
        return *error;
    }
    if (!SegmentRename()(staging.c_str(), segment_directory.c_str(), MOVEFILE_WRITE_THROUGH)) {
        const auto code = static_cast<int>(GetLastError());
        DiscardStaging(staging);
        return Error{ErrorCode::io_error, "Cannot move the merged segment into place", code};
    }

    constexpr auto waiting = "Compaction timed out waiting to publish";
    observation::Step(observation::lock);
    if (auto error = cancellation.Check(waiting)) {
        DiscardStaging(segment_directory);
        return *error;
    }
    std::unique_lock guard(mutex, cancellation.deadline);
    if (auto error = cancellation.Check(waiting)) {
        QueueRecycle(segment_directory);
        return *error;
    }
    if (!guard.owns_lock()) {
        QueueRecycle(segment_directory);
        return Failure(ErrorCode::deadline_exceeded, waiting);
    }
    std::lock_guard<std::mutex> publication(publication_mutex);
    if (recovery_required) {
        QueueRecycle(segment_directory);
        return Error{ErrorCode::recovery_required, recovery_message};
    }
    Manifest next = manifest;
    const auto generation = NextManifestGeneration(directory, manifest.generation, cancellation);
    if (const auto* error = std::get_if<Error>(&generation)) {
        QueueRecycle(segment_directory);
        return *error;
    }
    next.generation = std::get<Generation>(generation);
    // This merge rewrites only existing segments. The delta and its WAL still
    // belong to the next checkpoint, including any writes made while staging.
    // A merged segment starts from exactly the rows it holds; the delta keeps
    // whatever arrived afterwards.
    const bool full_merge = compacted.size() == next.segment_count;
    if (full_merge) next.live_count = artifact.node_count;
    SegmentId highest = 0;
    std::uint32_t remaining = 0;
    for (std::uint32_t index = 0; index < next.segment_count; ++index) {
        highest = (std::max)(highest, next.segments[index].id);
        if (!compacted.contains(next.segments[index].id))
            next.segments[remaining++] = next.segments[index];
    }
    auto& entry = next.segments[remaining];
    entry = ManifestEntry{};
    entry.id = highest + 1;
    entry.uuid = artifact.uuid;
    entry.generation = next.generation;
    entry.kind = SegmentKind::merged;
    entry.covered_sequence = materialized;
    entry.node_count = artifact.node_count;
    entry.file_bytes = artifact.graph_bytes;
    entry.content_sha256 = artifact.graph_sha256;
    const auto metadata_text = SetManifestText(
        entry.metadata.path, "segments/" + FormatUuid(artifact.uuid) + "/segment.json");
    if (const auto* error = std::get_if<Error>(&metadata_text)) {
        QueueRecycle(segment_directory);
        return *error;
    }
    entry.metadata.logical_bytes = artifact.metadata_bytes;
    entry.metadata.physical_bytes = artifact.metadata_bytes;
    entry.metadata.sha256 = artifact.metadata_sha256;
    next.segment_count = remaining + 1;

    observation::Step(observation::publish);
    const auto adopted = PublishAndAdopt(next, std::move(replica), segment_directory, cancellation);
    if (const auto* error = std::get_if<Error>(&adopted)) return *error;
    PublishView();
    merge_bytes_written += artifact.staged_bytes;
    ++compactions_completed;
    last_merge_input_rows = input_rows;
    last_merge_output_rows = artifact.node_count;
    last_merge_input_graph_bytes = input_graph_bytes;
    last_merge_stage_ns = static_cast<std::uint64_t>(stage_ns);
    if (auto* event = observation::active) {
        event->stage = last_merge_stage_ns;
        event->output = artifact.node_count;
    }
    for (const auto& stale : superseded) QueueRecycle(stale.path, stale.graph_bytes);
    // Order matters: the new generation is live before its predecessor's files
    // are retired, and only a retired file can have its directory removed.
    for (const auto file : superseded_files) static_cast<void>(registry->Retire(file));
    static_cast<void>(registry->CollectRetired());
    guard.unlock();
    RecycleDue(8);
    return Success{};
}

void Engine::Impl::RebuildCompact() noexcept try {
    // Serialize with every publisher. Readers continue on verified graph leases
    // until a complete replica is ready. Never wait for a reader while scanning.
    const auto deadline = MaintenanceClock::now() + std::chrono::seconds(30);
    const MaintenanceCancellation cancel{deadline, stopping};
    const std::unique_lock serial(maintenance_mutex, deadline);
    if (!serial.owns_lock()) { ++compact.cancelled; return; }
    std::array<const ManifestEntry*, kMaxManifestSegments> order{};
    std::size_t n = 0;
    for (unsigned i = 0; i < manifest.segment_count; ++i)
        if (manifest.segments[i].kind != SegmentKind::base) order[n++] = &manifest.segments[i];
    std::sort(order.begin(), order.begin() + n, [](auto a, auto b) {
        return a->node_count == b->node_count ? a->id < b->id : a->node_count < b->node_count;
    });
    std::uint64_t remaining = 16384;
    for (std::size_t i = 0; i < n; ++i) {
        if (cancel.Check()) { ++compact.cancelled; break; }
        const auto& e = *order[i];
        if (e.node_count > remaining) { ++compact.unsupported; continue; }
        remaining -= e.node_count;
        const CompactKey key{manifest.instance_id, e.uuid, e.content_sha256, e.metadata.sha256,
                             manifest.layout, e.node_count, manifest.block_bytes};
        auto rows = BuildCompact(key, directory / "segments" / FormatUuid(e.uuid),
                                 *governor, compact, cancel);
        if (!rows) continue;
        rows->segment = e.id;
        rows->generation = e.generation;
        std::unique_lock guard(mutex, deadline);
        if (!guard.owns_lock() || cancel.Check()) { ++compact.cancelled; break; }
        BindCompact(*adapter, manifest, e, std::move(rows), compact);
        compact.cold_rows += e.node_count;
    }
} catch (...) {
    ++compact.failed;
}

void Engine::Impl::MaintenanceLoop() {
    // Records seen by the previous wakeup. A stream that stopped leaving new
    // records has settled: whatever it left behind is flushed even when it is
    // below the trigger, so a bounded burst cannot sit in the delta forever.
    std::uint32_t previous_committed = 0;
    while (!stopping.load()) {
        {
            std::unique_lock<std::mutex> wait(maintenance_wait_mutex);
            maintenance_cv.wait_for(wait, options.maintenance_interval,
                                    [this] { return stopping.load(); });
        }
        if (stopping.load()) break;
        if (governor->Mode() == BudgetMode::rebuild) {
            // Another task may still own rebuild. Otherwise retry once after
            // collecting leases released since the previous attempt.
            const std::unique_lock guard(maintenance_mutex, std::try_to_lock);
            if (!guard.owns_lock()) continue;
            if (stopping.load()) break;
            RecycleDue(4);
            const auto restored = SwitchMaintenanceBudget(BudgetMode::query);
            if (std::holds_alternative<Error>(restored)) continue;
        }
        std::uint32_t committed = 0;
        std::uint32_t capacity = 0;
        std::uint32_t segments = 0;
        {
            const std::shared_lock guard(mutex, std::try_to_lock);
            if (!guard.owns_lock()) continue;
            if (stopping.load()) break;
            if (recovery_required || !delta) continue;
            committed = delta->CommittedCount();
            capacity = delta->SlotCapacity();
            segments = manifest.segment_count;
        }
        const std::uint32_t trigger = options.checkpoint_trigger_vectors != 0
                                          ? options.checkpoint_trigger_vectors
                                          : (std::max)(1u, capacity / 2);
        const bool settled =
            options.maintenance_settle_flush && committed > 0 && committed == previous_committed;
        previous_committed = committed;
        // Only the checkpoint policy can flush the WAL tail. Flushing it on
        // every merge could recreate the slot each merge had just freed.
        const bool checkpoint_due = committed >= trigger || settled;
        const bool needs_slot = checkpoint_due && CheckpointNeedsMerge(segments);
        if (checkpoint_due && !needs_slot) {
            static_cast<void>(RunCheckpoint(MaintenanceClock::now() + std::chrono::seconds(60)));
            maintenance_test::Observe(maintenance_test::Event::background_checkpoint_finished);
            if (stopping.load()) break;
            previous_committed = 0;
            if (governor->Mode() == BudgetMode::rebuild) continue;
            const std::shared_lock guard(mutex, std::try_to_lock);
            if (!guard.owns_lock()) continue;
            segments = manifest.segment_count;
        }
        if (stopping.load()) break;
        if (needs_slot || segments > options.max_delta_segments ||
            (segments >= 2 && CheckpointNeedsMerge(segments))) {
            const auto done = RunCompaction(MaintenanceClock::now() + std::chrono::seconds(120));
            if (stopping.load()) break;
            if (const auto* error = std::get_if<Error>(&done)) {
                RecordMaintenanceFailure(*error);
            } else if (needs_slot && governor->Mode() == BudgetMode::query) {
                static_cast<void>(RunCheckpoint(MaintenanceClock::now() + std::chrono::seconds(60)));
                previous_committed = 0;
            }
        }
        const std::unique_lock maintenance_guard(maintenance_mutex, std::try_to_lock);
        if (maintenance_guard.owns_lock() && !stopping.load()) RecycleDue(4);
    }
}

Result<std::unique_ptr<Engine>> Engine::Open(const std::filesystem::path& directory,
                                             const EngineOptions& options) {
    return Open(directory, options, {});
}

Result<std::unique_ptr<Engine>> Engine::Open(const std::filesystem::path& directory,
                                            const EngineOptions& options,
                                            std::shared_ptr<ResourceGovernor> governor) try {
    if (!ValidWalSizeLimits(options.wal))
        return Failure(ErrorCode::invalid_argument, "Invalid WAL frame or rotation bound");
    if (options.memory.total_bytes == 0)
        return Failure(ErrorCode::invalid_argument, "Engine memory budget is empty");
    if (options.block_bytes == 0 || (options.block_bytes & (options.block_bytes - 1)) != 0)
        return Failure(ErrorCode::invalid_argument, "block_bytes must be a power of two");
    if (options.max_queries == 0)
        return Failure(ErrorCode::invalid_argument, "max_queries must be positive");
    if (options.max_pending_writes == 0)
        return Failure(ErrorCode::invalid_argument, "max_pending_writes must be positive");
    if (options.max_delta_segments == 0)
        return Failure(ErrorCode::invalid_argument, "max_delta_segments must be positive");
    if (!options.max_inflight_reads ||
        (options.io_backend != IoBackend::synchronous &&
         options.io_backend != IoBackend::windows_iocp) ||
        (options.cache_policy != CachePolicy::disabled && options.cache_policy != CachePolicy::clock))
        return Failure(ErrorCode::invalid_argument, "Invalid read backend, capacity or cache policy");
    const bool iocp = options.io_backend == IoBackend::windows_iocp;
    const bool cache = options.cache_policy == CachePolicy::clock && options.memory.cache_bytes > 0;
    const auto prefetch = iocp && cache ? options.max_prefetch_reads : 0u;
    if (prefetch && (!options.read_scheduling.demand_reserve ||
        options.read_scheduling.demand_reserve >= options.max_inflight_reads ||
        options.read_scheduling.background_reserve >
            options.max_inflight_reads - options.read_scheduling.demand_reserve ||
        prefetch > options.max_inflight_reads - options.read_scheduling.demand_reserve -
            options.read_scheduling.background_reserve))
        return Failure(ErrorCode::invalid_argument, "Invalid prefetch read reservations");

    std::error_code path_error;
    if (!std::filesystem::is_directory(directory, path_error))
        return Failure(ErrorCode::not_found, "Index directory does not exist: " +
                                             directory.string());

    auto impl = std::make_unique<Impl>();
    impl->options = options;
    impl->directory = directory;

    // LOCK is an exclusive handle, not a file-existence check.
    const auto lock_path = directory / "LOCK";
    impl->lock = CreateFileW(lock_path.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                             OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (impl->lock == INVALID_HANDLE_VALUE) {
        const auto code = GetLastError();
        Error error{ErrorCode::io_error,
                    "Cannot lock the index directory; another instance may hold it"};
        error.system_error = static_cast<int>(code);
        return error;
    }

    if (governor) {
        if (!MatchesQueryBudget(*governor, options.memory, options.rebuild_memory))
            return Failure(ErrorCode::invalid_argument, "Shared governor does not match engine budgets");
    } else {
        auto created = CreateResourceGovernor(options.memory, options.rebuild_memory);
        if (const auto* error = std::get_if<Error>(&created)) return *error;
        governor = std::get<std::shared_ptr<ResourceGovernor>>(std::move(created));
    }
    impl->governor = std::move(governor);

    SynchronousStorageOptions storage;
    storage.direct_reads = options.direct_reads;
    storage.max_registered_files = (std::max)(std::uint32_t{64},
        options.resources.max_disk_segments * 2u);
    storage.max_inflight_reads = options.max_inflight_reads;
    storage.overlapped = iocp;
    if (iocp) {
        auto backend = CreateIocpReadBackend(impl->governor, storage.max_inflight_reads);
        if (const auto* error = std::get_if<Error>(&backend)) return *error;
        impl->backend = std::get<std::unique_ptr<MeteredReadBackend>>(std::move(backend));
    } else {
        auto backend = CreateSynchronousReadBackend(impl->governor, storage);
        if (const auto* error = std::get_if<Error>(&backend)) return *error;
        impl->backend = std::get<std::unique_ptr<SynchronousReadBackend>>(std::move(backend));
    }
    OptimizedReaderOptions reader_options{options.max_inflight_reads, prefetch, cache};
    if (impl->MaintenanceEnabled()) reader_options.scheduling = options.read_scheduling;
    auto reader = CreateOptimizedBlockReader(impl->governor, impl->backend, reader_options);
    if (const auto* error = std::get_if<Error>(&reader)) return *error;
    impl->reader = std::get<std::unique_ptr<OptimizedBlockReader>>(std::move(reader));

    auto registry = CreateSynchronousFileRegistry(impl->governor, storage,
        [weak = std::weak_ptr(impl->reader)](FileId file) {
            if (auto held = weak.lock()) held->Retire(file);
        });
    if (const auto* error = std::get_if<Error>(&registry)) return *error;
    impl->registry = std::shared_ptr<FileRegistry>(
        std::get<std::unique_ptr<FileRegistry>>(std::move(registry)));

    auto index_reader = query_test::wrap_reader ? query_test::wrap_reader(impl->reader) : impl->reader;
    auto opened = OpenIndexDirectory(directory, index_reader, impl->registry,
                                     options.block_bytes, options.max_inflight_reads);
    if (const auto* error = std::get_if<Error>(&opened)) return *error;
    auto index = std::get<OpenedIndex>(std::move(opened));
    impl->manifest = index.manifest;
    impl->adapter = std::move(index.adapter);
    impl->unbudgeted_metadata_bytes = index.unbudgeted_metadata_bytes;
    impl->manifest_generation = impl->manifest.generation;
    impl->live_count = impl->manifest.live_count;
    impl->access = dynamic_cast<VectorAccess*>(impl->adapter.get());
    if (impl->access == nullptr)
        return Failure(ErrorCode::unsupported, "Adapter does not expose point reads");

    impl->view.instance_id = impl->manifest.instance_id;
    impl->view.view_generation = 1;
    impl->view.snapshot_sequence = 0;
    impl->view.manifest_generation = impl->manifest.generation;
    impl->view.live_count = impl->manifest.live_count;
    if (impl->manifest.segment_count > kMaxSegmentRefs)
        return Failure(ErrorCode::corruption, "Manifest exceeds the view segment capacity");
    for (std::uint32_t index_entry = 0; index_entry < impl->manifest.segment_count;
         ++index_entry) {
        const auto& entry = impl->manifest.segments[index_entry];
        SegmentDescriptor& descriptor = impl->view.segments[index_entry];
        descriptor.id = entry.id;
        descriptor.generation = entry.generation;
        descriptor.kind = entry.kind;
        descriptor.covered_sequence = entry.covered_sequence;
        descriptor.node_count = entry.node_count;
        descriptor.file_bytes = entry.file_bytes;
        descriptor.block_bytes = impl->manifest.block_bytes;
        descriptor.layout = impl->manifest.layout;
        descriptor.has_version_directory = true;
        descriptor.content_sha256 = entry.content_sha256;
    }
    impl->view.segment_count = impl->manifest.segment_count;
    impl->view.delta_count = 0;

    // --- stage 6: open the write path and replay what the WAL still owes ----
    impl->published_sequence = impl->manifest.checkpoint_sequence;
    const auto frame_bytes = WalFrameBytes(impl->manifest.dimension);
    if (const auto* error = std::get_if<Error>(&frame_bytes)) return *error;
    impl->frame_bytes = std::get<std::uint64_t>(frame_bytes);
    if (impl->frame_bytes > options.wal.max_frame_bytes)
        return Failure(ErrorCode::invalid_argument,
                       "The configured WAL frame limit is smaller than one record");

    impl->wal_directory = directory / "wal";
    {
        std::error_code wal_error;
        std::filesystem::create_directories(impl->wal_directory, wal_error);
        if (wal_error)
            return Failure(ErrorCode::io_error,
                           "Cannot create the WAL directory: " + impl->wal_directory.string());
    }

    // The delta is bounded twice: by the memory budget it has to live inside,
    // and by the retention limit the resource contract declares.
    const auto record_bytes = DeltaRecordBytes(impl->manifest.dimension);
    std::uint64_t capacity = options.memory.delta_bytes / record_bytes;
    capacity = (std::min)(capacity,
                          static_cast<std::uint64_t>(options.resources.max_retained_delta_vectors));
    capacity = (std::min)(capacity,
                          static_cast<std::uint64_t>(std::numeric_limits<std::uint32_t>::max() / 2));
    WalRecoveryLimits recovery_limits;
    recovery_limits.max_records = static_cast<std::size_t>(capacity);
    recovery_limits.max_workspace_bytes = options.memory.workspace_bytes;
    auto recovery = ScanWalDirectory(impl->wal_directory, impl->manifest.instance_id,
                                     impl->manifest.dimension, impl->published_sequence,
                                     options.wal, recovery_limits);
    if (const auto* error = std::get_if<Error>(&recovery)) return *error;
    auto report = std::get<RecoveryReport>(std::move(recovery));
    if (capacity > 0) {
        DeltaOptions delta_options;
        delta_options.dimension = impl->manifest.dimension;
        delta_options.slot_capacity = static_cast<std::uint32_t>(capacity);
        auto layer = DeltaLayer::Create(delta_options, impl->governor);
        if (const auto* error = std::get_if<Error>(&layer)) return *error;
        impl->delta = std::get<std::unique_ptr<DeltaLayer>>(std::move(layer));
        impl->delta_resident_bytes = impl->delta->ResidentBytes();
    }

    impl->replayed_records = report.records.size();
    impl->discarded_tail_bytes = report.discarded_tail_bytes;
    impl->wal_files_scanned = report.files.size();
    if (!report.records.empty()) {
        // The count is over IDs, not records: a second version and an overwrite
        // of a segmented vector are not new vectors. The write path applies the
        // same rule, so replay must not diverge from it just because the history
        // happens to hold several rows for one ID.
        std::unordered_set<VectorId> counted;
        std::uint64_t new_ids = 0;
        for (const auto& record : report.records) {
            const bool first_in_wal = counted.insert(record.id).second;
            bool already_exists = !first_in_wal;
            if (first_in_wal) {
                const auto in_base = impl->ExistsInBase(record.id);
                if (const auto* error = std::get_if<Error>(&in_base)) return *error;
                already_exists = std::get<bool>(in_base);
            }
            if (record.operation == WalOperation::insert && already_exists)
                return Failure(ErrorCode::corruption, "WAL insert reuses an existing vector ID");
            if (!already_exists) ++new_ids;

            const auto restored = impl->delta->RestoreRecord(record.id, record.sequence,
                                                             record.values);
            if (const auto* error = std::get_if<Error>(&restored)) return *error;
            impl->logical_update_bytes += record.values.size() * sizeof(float);
        }
        impl->live_count = impl->manifest.live_count + new_ids;
        // Replayed IDs are visible but not stored in any segment yet, exactly
        // like a fresh write; the next publish has to account for them.
        impl->pending_new_ids = static_cast<std::uint32_t>(new_ids);
    }
    if (report.highest_sequence > impl->published_sequence)
        impl->published_sequence = report.highest_sequence;

    if (report.latest) {
        const auto& latest = *report.latest;
        auto finished = wal_detail::FinishWalRecovery(latest.file, latest.valid_bytes,
            latest.header, impl->manifest.dimension, options.wal);
        if (const auto* error = std::get_if<Error>(&finished)) return *error;
        impl->wal = std::get<std::unique_ptr<WalWriter>>(std::move(finished));
        if (impl->wal) impl->wal_file_bytes = latest.valid_bytes;
    }

    // A restart may find covered logs left by a sharing violation or crash.
    // The scan has checked each complete frame, including any log crossing C.
    for (const auto& file : report.files) {
        if (file.highest_sequence == 0 ||
            file.highest_sequence > impl->manifest.checkpoint_sequence)
            continue;
        std::error_code remove_error;
        if (std::filesystem::remove(file.path, remove_error)) {
            ++impl->wal_files_reclaimed;
        } else if (remove_error) {
            impl->RecordMaintenanceFailure(
                {ErrorCode::io_error, "Cannot reclaim a checkpointed WAL", remove_error.value()});
        }
    }

    impl->view.instance_id = impl->manifest.instance_id;
    impl->view.view_generation = 1;
    impl->view.manifest_generation = impl->manifest.generation;
    impl->PublishView();
    impl->ReclaimAfterOpen();
    auto engine = std::unique_ptr<Engine>(new Engine(std::move(impl)));
    // Maintenance is opt-in: without rebuild_memory the caller has not declared
    // the workspace a checkpoint or merge would need, so nothing runs behind
    // their back. Checkpoint() still works when called explicitly.
    auto* worker = engine->impl_.get();
    const bool automatic = worker->MaintenanceEnabled();
    const bool cold = options.compact_delta && worker->manifest.checkpoint_sequence != 0;
    if (automatic || cold) {
        worker->maintenance = std::thread([worker, automatic, cold] {
            if (cold) worker->RebuildCompact();
            if (automatic) worker->MaintenanceLoop();
        });
    }
    return engine;
} catch (...) {
    return CaughtError();
}

Result<WriteReceipt> Engine::Impl::ApplyWrite(WalOperation operation, VectorId id,
                                              std::span<const float> values,
                                              const WriteOptions& write_options) try {
    const auto started = std::chrono::steady_clock::now();
    const auto admitted = AdmitOperation();
    if (!admitted) return Failure(ErrorCode::closed, "Engine is closed");
    if (id == 0) return Failure(ErrorCode::invalid_argument, "Logical ID must be non-zero");
    if (!AllFinite(values))
        return Failure(ErrorCode::invalid_argument,
                       "Write vector must contain finite float32 values");
    if (write_options.admission_timeout.count() <= 0)
        return Failure(ErrorCode::invalid_argument, "Write admission timeout must be positive");

    // Admission happens before the publication lock: the counter bounds how
    // many writers can queue, so a stalled disk cannot build an unbounded
    // backlog of threads holding reserved slots.
    const auto deadline = AbsoluteDeadline(started, write_options.admission_timeout);
    {
        std::unique_lock admission(write_admission_mutex);
        if (!write_admission_cv.wait_until(admission, deadline, [this] {
                return stopping.load() || pending_writes.load() < options.max_pending_writes;
            }))
            return Failure(ErrorCode::resource_exhausted, "Write admission capacity exhausted");
        if (stopping.load()) return Failure(ErrorCode::closed, "Engine is closing");
        pending_writes.fetch_add(1);
    }
    struct PendingGuard {
        Impl& engine;
        ~PendingGuard() {
            {
                std::lock_guard admission(engine.write_admission_mutex);
                engine.pending_writes.fetch_sub(1);
            }
            engine.write_admission_cv.notify_one();
        }
    } pending_guard{*this};

    observation::Step(observation::lock);
    std::unique_lock guard(mutex, deadline);
    observation::Step(observation::admission);
    if (!guard.owns_lock())
        return Failure(ErrorCode::deadline_exceeded, "Write timed out waiting for the view");
    if (stopping.load()) return Failure(ErrorCode::closed, "Engine is closing");
    if (recovery_required) return Error{ErrorCode::recovery_required, recovery_message};
    if (values.size() != manifest.dimension)
        return Failure(ErrorCode::invalid_argument, "Write vector dimension mismatch");
    if (!delta)
        return Failure(ErrorCode::resource_exhausted,
                       "No delta budget is configured; writes are disabled");

    std::lock_guard<std::mutex> publication(publication_mutex);

    observation::Step(observation::versions);
    const auto existing = VisibleVersion(id, published_sequence, deadline);
    observation::Step(observation::admission);
    if (const auto* error = std::get_if<Error>(&existing)) return *error;
    if (std::chrono::steady_clock::now() >= deadline)
        return Failure(ErrorCode::deadline_exceeded, "Write admission deadline expired");
    const bool existed = std::get<std::optional<Sequence>>(existing).has_value();
    if (operation == WalOperation::insert && existed)
        return Failure(ErrorCode::already_exists, "Logical ID already exists in the index");

    if (published_sequence == (std::numeric_limits<Sequence>::max)())
        return Failure(ErrorCode::resource_exhausted, "WAL sequence space is exhausted");
    const Sequence sequence = published_sequence + 1;
    std::vector<std::byte> frame(static_cast<std::size_t>(frame_bytes));
    const WalRecord record{operation, sequence, id, values};
    auto encoded = EncodeWalFrame(record, frame);
    if (const auto* error = std::get_if<Error>(&encoded)) return *error;

    const auto pin = delta->CapturePin();
    auto reserved = delta->ReserveSlot();
    if (const auto* error = std::get_if<Error>(&reserved)) return *error;
    const SlotId slot = std::get<SlotId>(reserved);
    struct SlotGuard {
        DeltaLayer& layer;
        SlotId slot;
        bool rollback = true;
        ~SlotGuard() {
            if (rollback) static_cast<void>(layer.CancelLastSlot(slot));
        }
    } slot_guard{*delta, slot};

    const auto stored = delta->WriteSlot(slot, id, sequence, values);
    if (const auto* error = std::get_if<Error>(&stored)) return *error;
    // This is the last cancellable point. Never time out mid-publication.
    if (std::chrono::steady_clock::now() >= deadline)
        return Failure(ErrorCode::deadline_exceeded, "Write admission deadline expired");

    // Capacity is settled before the first byte: a group is never split because
    // it turned out not to fit.
    const auto stop_after_wal_io = [this](const Error& error) {
        // An empty log may already have been published before attachment failed.
        if (error.code == ErrorCode::io_error) {
            recovery_required = true;
            recovery_message = error.message;
        }
    };
    bool append_started = false;
    try {
        if (!wal) {
            WalFileHeader header{};
            header.instance_id = manifest.instance_id;
            header.start_sequence = sequence;
            auto created = CreateWalWriter(wal_directory, header, manifest.dimension, options.wal);
            if (const auto* error = std::get_if<Error>(&created)) {
                stop_after_wal_io(*error);
                return *error;
            }
            wal = std::get<std::unique_ptr<WalWriter>>(std::move(created));
            wal_file_bytes = wal_detail::kWalHeaderBytes;
        } else if (!WalFileHasRoom(wal_file_bytes, frame_bytes, options.wal.rotation_bytes)) {
            WalFileHeader next{};
            next.instance_id = manifest.instance_id;
            next.start_sequence = sequence;
            auto rotated = wal->Rotate(next);
            if (const auto* error = std::get_if<Error>(&rotated)) {
                stop_after_wal_io(*error);
                return *error;
            }
            wal_file_bytes = wal_detail::kWalHeaderBytes;
        }

        append_started = true;
        observation::Step(observation::append);
        auto appended = wal->Append(frame);
        if (auto* error = std::get_if<Error>(&appended)) {
            // The writer promised not to write again after a failed append. The slot
            // is unpublished, so taking it back keeps this process consistent with
            // the torn tail a restart would discard.
            error->attempted_sequence = sequence;
            recovery_required = true;
            recovery_message = error->message;
            return *error;
        }

        observation::Step(observation::sync);
        auto synced = wal->Sync();
        if (auto* error = std::get_if<Error>(&synced)) {
            // Sync failed: the record may already be on disk. The slot stays
            // reserved but unpublished: invisible here, possibly visible after a
            // restart. That is exactly may_have_applied.
            slot_guard.rollback = false;
            recovery_required = true;
            recovery_message = error->message;
            error->write_effect = WriteEffect::may_have_applied;
            error->attempted_sequence = sequence;
            return *error;
        }

        slot_guard.rollback = false;
        observation::Step(observation::publish);
        wal_file_bytes += frame_bytes;
        wal_bytes_written += frame_bytes;
        logical_update_bytes += static_cast<std::uint64_t>(values.size()) * sizeof(float);

        const auto moved = delta->PublishPrefix(pin.committed_prefix + 1);
        if (const auto* error = std::get_if<Error>(&moved)) {
            recovery_required = true;
            recovery_message = error->message;
            return *error;
        }
        published_sequence = sequence;
        if (!existed) {
            ++live_count;
            ++pending_new_ids;
        }
        PublishView();
        return WriteReceipt{id, sequence};
    } catch (...) {
        // WAL creation, rotation or append may have changed the files.
        recovery_required = true;
        auto error = CaughtError();
        error.code = ErrorCode::recovery_required;
        if (append_started) {
            error.write_effect = WriteEffect::may_have_applied;
            error.attempted_sequence = sequence;
        }
        return error;
    }
} catch (...) {
    return CaughtError();
}

Result<SearchResult> Engine::Search(std::span<const float> query,
                                    const SearchOptions& options) try {
    const auto started = std::chrono::steady_clock::now();
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    Impl& impl = *impl_;
    const auto admitted = impl.AdmitOperation();
    if (!admitted) return Failure(ErrorCode::closed, "Engine is closed");
    if (options.k == 0 || options.k > options.candidate_limit)
        return Failure(ErrorCode::invalid_argument, "k must be within the candidate limit");
    if (options.candidate_limit == 0 || options.candidate_limit > 4096)
        return Failure(ErrorCode::invalid_argument, "candidate_limit is out of range");
    if (options.timeout.count() <= 0)
        return Failure(ErrorCode::invalid_argument, "timeout must be positive");
    if (options.prefetch_blocks > impl.options.max_prefetch_reads)
        return Failure(ErrorCode::invalid_argument, "Query prefetch exceeds the engine cap");

    const auto deadline = started + options.timeout;
    observation::Step(observation::lock);
    std::shared_lock guard(impl.mutex, deadline);
    observation::Step(observation::admission);
    if (!guard.owns_lock() || std::chrono::steady_clock::now() >= deadline)
        return Failure(ErrorCode::deadline_exceeded, "Search timed out waiting for the view");
    if (query.size() != impl.manifest.dimension)
        return Failure(ErrorCode::invalid_argument, "Query dimension does not match the index");
    if (!AllFinite(query))
        return Failure(ErrorCode::invalid_argument, "Query vector must contain finite float32 values");
    auto admission = impl.AdmitQuery();
    if (const auto* error = std::get_if<Error>(&admission)) return *error;
    auto query_reads = std::get<std::shared_ptr<QueryReadState>>(std::move(admission));
    ReadViewLease lease;
    lease.view = impl.view;
    lease.lifetime = impl.lifetime;
    SearchResult result;
    result.snapshot_sequence = lease.view.snapshot_sequence;
    result.view_generation = lease.view.view_generation;
    if (impl.live_count == 0) {
        result.metrics.elapsed_ns = static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now() - started).count());
        return result;
    }

    const auto delta_pin = impl.VisibleDeltaPrefix(lease.view);
    const auto workspace_limit = impl.QueryWorkspaceLimit();
    const bool has_disk_segments = lease.view.segment_count != 0;
    CandidateBudget budget;
    budget.total_limit = has_disk_segments ? options.candidate_limit : options.k;
    budget.per_segment_limit = (std::min)((std::max)(std::uint32_t{64}, options.k),
                                          budget.total_limit);
    budget.delta_row_limit = impl.options.resources.max_retained_delta_vectors;
    budget.workspace_bytes = workspace_limit > kQueryStateBytes ? workspace_limit - kQueryStateBytes : 0;

    ScratchRequest scratch;
    scratch.dimension = impl.manifest.dimension;
    scratch.budget = budget;
    scratch.delta_slots = delta_pin.committed_prefix;
    scratch.segment_count = lease.view.segment_count;
    scratch.block_bytes = impl.manifest.block_bytes;
    if (has_disk_segments) {
        const auto& layout = impl.manifest.layout;
        const auto blocks_per_row = BlocksPerRow(layout, scratch.block_bytes);
        const auto visited_cap = (std::max)(SearchVisitedLimit(budget.total_limit, layout.max_degree),
                                            std::uint64_t{kSearchEntrySeeds + 1});
        scratch.max_degree = layout.max_degree;
        // Only multi-block rows need an adapter copy. The reader charges its leases separately.
        scratch.copy_buffer_blocks = blocks_per_row > 1 ? blocks_per_row : 0;
        // The native adapter stores raw vectors and allocates no compressed codes.
        scratch.pq_scratch_bytes = std::uint64_t{0};
        // Cover the visited hash nodes and buckets, frontier capacity (including
        // vector growth) and the temporary neighbor lists in the native adapter.
        scratch.navigation_scratch_bytes = visited_cap * 160 + layout.max_degree * 32 + 4096;
        if (blocks_per_row > 1) {
            const auto row_batch_blocks = (std::min)(blocks_per_row, impl.options.max_inflight_reads);
            *scratch.navigation_scratch_bytes +=
                static_cast<std::uint64_t>(row_batch_blocks) * sizeof(BlockLocation);
        }
    }
    const auto plan = ComputeScratchPlan(scratch);
    if (const auto* error = std::get_if<Error>(&plan)) return *error;

    const auto reserved = impl.ReserveQueryWorkspace(*query_reads, std::get<ScratchPlan>(plan).total_bytes);
    if (observation::active)
        observation::active->workspace = std::get<ScratchPlan>(plan).total_bytes + kQueryStateBytes;
    if (const auto* error = std::get_if<Error>(&reserved)) return *error;
    if (impl.options.io_backend == IoBackend::windows_iocp &&
        impl.options.cache_policy == CachePolicy::clock && impl.options.memory.cache_bytes)
        query_reads->prefetch_limit = options.prefetch_blocks;
    QueryReadScope read_scope(query_reads);
    query_test::ObserveAdmission();

    bool candidate_limit_reached = false;
    auto refined = [&]() -> Result<std::vector<Candidate>> {
        if (!has_disk_segments) return std::vector<Candidate>{};
        const ExpansionRequest request{query, lease, budget, options.k, deadline,
                                       query_reads->prefetch_limit};
        auto expanded = impl.adapter->Expand(request);
        if (const auto* error = std::get_if<Error>(&expanded)) return *error;
        const auto& expansion = std::get<ExpansionResult>(expanded);
        result.metrics.disk_delta_rows = expansion.disk_delta_rows;
        result.metrics.scanned_rows = expansion.scanned_rows;
        result.metrics.scanned_segments = expansion.scanned_segments;
        result.metrics.graph_segments = expansion.graph_segments;
        candidate_limit_reached = expansion.candidate_limit_reached;
        const RefinementRequest refine_request{expansion.candidates, query, lease, budget, deadline};
        observation::Step(observation::refine);
        const auto before = query_reads->cache_hits + query_reads->cache_misses;
        auto exact = impl.adapter->Refine(refine_request);
        result.metrics.refine_demands = query_reads->cache_hits + query_reads->cache_misses - before;
        return exact;
    }();
    if (const auto* error = std::get_if<Error>(&refined)) return *error;
    const auto& candidates = std::get<std::vector<Candidate>>(refined);

    const auto required = (std::min)(std::uint64_t{options.k}, lease.view.live_count);
    if (candidates.size() > budget.total_limit)
        return Failure(ErrorCode::resource_exhausted, "Refined candidates exceed their reservation");
    const auto capacity = static_cast<std::uint64_t>(candidates.size()) + delta_pin.committed_prefix;
    if (capacity > (std::numeric_limits<std::size_t>::max)() / sizeof(RankedNeighbor))
        return Failure(ErrorCode::resource_exhausted, "Ranked candidate array exceeds its reservation");
    if (capacity < required)
        return Failure(ErrorCode::search_incomplete,
                       "Candidate budget did not produce enough visible neighbors");
    auto ranked = std::make_unique_for_overwrite<RankedNeighbor[]>(static_cast<std::size_t>(capacity));
    std::size_t ranked_count = 0;
    const auto append = [&](VectorId id, Sequence version, double distance, SegmentId segment) {
        ranked[ranked_count] = RankedNeighbor{{id, version, distance}, segment, ranked_count};
        ++ranked_count;
    };
    for (const auto& candidate : candidates) {
        if (!candidate.exact_distance.has_value()) continue;
        append(candidate.id, candidate.version, *candidate.exact_distance, candidate.segment);
    }
    observation::Step(observation::delta);
    // Keep the newest row even when its vector moved farther from the query.
    for (std::uint32_t index = 0; index < delta_pin.committed_prefix; ++index) {
        if (index % 128 == 0 && std::chrono::steady_clock::now() >= deadline)
            return Failure(ErrorCode::deadline_exceeded, "Search timed out scanning delta");
        const auto values = impl.delta->ValuesAt(index);
        append(impl.delta->IdAt(index), impl.delta->VersionAt(index),
               SquaredL2(query.data(), values.data(), impl.manifest.dimension), delta_pin.segment);
    }

    const auto by_id_and_version = [](const RankedNeighbor& left, const RankedNeighbor& right) {
        if (left.neighbor.id != right.neighbor.id) return left.neighbor.id < right.neighbor.id;
        if (left.neighbor.version != right.neighbor.version)
            return left.neighbor.version > right.neighbor.version;
        return left.order < right.order;
    };
    auto* const first = ranked.get();
    auto* const last = first + ranked_count;
    std::sort(first, last, by_id_and_version);
    auto* const unique_end = std::unique(first, last,
        [](const RankedNeighbor& left, const RankedNeighbor& right) {
            return left.neighbor.id == right.neighbor.id;
        });
    std::sort(first, unique_end, [](const RankedNeighbor& left, const RankedNeighbor& right) {
        if (left.neighbor.squared_distance != right.neighbor.squared_distance)
            return left.neighbor.squared_distance < right.neighbor.squared_distance;
        return left.neighbor.id < right.neighbor.id;
    });
    observation::Step(observation::versions);
    const auto before_versions = query_reads->cache_hits + query_reads->cache_misses;
    result.neighbors.reserve(static_cast<std::size_t>(required));
    for (const auto& row : std::span(first, unique_end)) {
        if (result.neighbors.size() == required) break;
        if (std::chrono::steady_clock::now() >= deadline)
            return Failure(ErrorCode::deadline_exceeded, "Search timed out validating versions");
        const auto& neighbor = row.neighbor;
        // The graph search can miss an updated row. Check any segment that
        // could contain a newer version before returning the older candidate.
        bool superseded = false;
        for (std::uint32_t index = 0; index < lease.view.segment_count; ++index) {
            const auto& segment = lease.view.segments[index];
            // Each segment already retains only its newest row for an ID.
            if (segment.id == row.segment || segment.covered_sequence <= neighbor.version) continue;
            const auto found = impl.access->FindId(segment.id, neighbor.id, deadline);
            if (const auto* error = std::get_if<Error>(&found)) return *error;
            const auto& entry = std::get<std::optional<VersionDirectoryEntry>>(found);
            if (entry && entry->version > neighbor.version &&
                entry->version <= lease.view.snapshot_sequence) {
                superseded = true;
                break;
            }
        }
        if (!superseded) result.neighbors.push_back(neighbor);
    }
    if (result.neighbors.size() < required)
        return Failure(ErrorCode::search_incomplete,
                       "Candidate budget did not produce enough visible neighbors");
    result.metrics.cache_hits = query_reads->cache_hits;
    result.metrics.cache_misses = query_reads->cache_misses;
    result.metrics.logical_block_demands = result.metrics.cache_hits + result.metrics.cache_misses;
    result.metrics.version_demands = result.metrics.logical_block_demands - before_versions;
    result.metrics.delta_records_scanned = delta_pin.committed_prefix;
    result.metrics.candidate_limit_reached = candidate_limit_reached;
    result.metrics.elapsed_ns = static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now() - started).count());
    return result;
} catch (...) {
    return CaughtError();
}

Result<StoredVector> Engine::Get(VectorId id) try {
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    Impl& impl = *impl_;
    const auto admitted = impl.AdmitOperation();
    if (!admitted) return Failure(ErrorCode::closed, "Engine is closed");
    if (id == 0) return Failure(ErrorCode::invalid_argument, "Logical ID must be non-zero");
    std::shared_lock guard(impl.mutex);
    auto admission = impl.AdmitQuery();
    if (const auto* error = std::get_if<Error>(&admission)) return *error;
    auto query_reads = std::get<std::shared_ptr<QueryReadState>>(std::move(admission));
    const auto& view = impl.view;
    const auto& layout = impl.manifest.layout;
    const auto blocks = BlocksPerRow(layout, impl.manifest.block_bytes);
    auto scratch_bytes = static_cast<std::uint64_t>(impl.manifest.dimension) * sizeof(float) +
                         static_cast<std::uint64_t>(layout.max_degree) * sizeof(NativeNodeId) + 256;
    if (blocks > 1)
        scratch_bytes += layout.row_bytes +
            static_cast<std::uint64_t>((std::min)(blocks, impl.options.max_inflight_reads)) *
                sizeof(BlockLocation);
    const auto reserved = impl.ReserveQueryWorkspace(*query_reads, scratch_bytes);
    if (const auto* error = std::get_if<Error>(&reserved)) return *error;
    QueryReadScope read_scope(query_reads);
    query_test::ObserveAdmission();

    // The delta answers first when it holds a newer version, because the graph
    // predates it. Both sides are filtered by the captured snapshot, so a Get
    // that started before a write cannot return the newer record.
    std::uint32_t delta_slot = 0;
    Sequence delta_version = 0;
    bool has_delta = false;
    const auto pin = impl.VisibleDeltaPrefix(view);
    for (auto prefix = pin.committed_prefix; prefix != 0; --prefix) {
        const auto index = prefix - 1;
        if (impl.delta->IdAt(index) != id) continue;
        has_delta = true;
        delta_version = impl.delta->VersionAt(index);
        delta_slot = index;
        break;
    }

    std::optional<VersionDirectoryEntry> best;
    // The node id in a directory entry only means something inside the segment
    // that produced it, so the winning segment travels with the entry.
    SegmentId best_segment = 0;
    for (std::uint32_t index = 0; index < view.segment_count; ++index) {
        const auto found = impl.access->FindId(view.segments[index].id, id);
        if (const auto* error = std::get_if<Error>(&found)) return *error;
        const auto& entry = std::get<std::optional<VersionDirectoryEntry>>(found);
        if (!entry.has_value()) continue;
        if (entry->version > view.snapshot_sequence) continue;
        if (!best.has_value() || best->version < entry->version) {
            best = entry;
            best_segment = view.segments[index].id;
        }
    }

    if (has_delta && (!best.has_value() || best->version < delta_version)) {
        StoredVector stored;
        stored.id = id;
        stored.version = delta_version;
        stored.snapshot_sequence = view.snapshot_sequence;
        const auto values = impl.delta->ValuesAt(delta_slot);
        stored.values.assign(values.begin(), values.end());
        return stored;
    }
    if (!best.has_value()) return Failure(ErrorCode::not_found, "Logical ID is not visible");
    auto stored = impl.access->ReadVector(best_segment, best->node, view.snapshot_sequence);
    if (const auto* error = std::get_if<Error>(&stored)) {
        if (error->code == ErrorCode::not_found)
            return Failure(ErrorCode::not_found, "Logical ID is not visible at this snapshot");
        return *error;
    }
    const auto& vector = std::get<StoredVector>(stored);
    if (vector.id != id)
        return Failure(ErrorCode::corruption,
                       "The version directory points at a row that holds another ID");
    return std::get<StoredVector>(std::move(stored));
} catch (...) {
    return CaughtError();
}

Result<WriteReceipt> Engine::Insert(VectorId id, std::span<const float> values,
                                    const WriteOptions& options) try {
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    return impl_->ApplyWrite(WalOperation::insert, id, values, options);
} catch (...) {
    return CaughtError();
}

Result<WriteReceipt> Engine::Upsert(VectorId id, std::span<const float> values,
                                    const WriteOptions& options) try {
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    return impl_->ApplyWrite(WalOperation::upsert, id, values, options);
} catch (...) {
    return CaughtError();
}

Result<CheckpointReceipt> Engine::Checkpoint(std::chrono::milliseconds timeout) try {
    const auto started = MaintenanceClock::now();
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    const auto admitted = impl_->AdmitOperation();
    if (!admitted) return Failure(ErrorCode::closed, "Engine is closed");
    if (timeout.count() <= 0)
        return Failure(ErrorCode::invalid_argument, "Checkpoint timeout must be positive");
    return impl_->RunCheckpoint(AbsoluteDeadline(started, timeout));
} catch (...) {
    return CaughtError();
}

Result<EngineStats> Engine::Stats() const try {
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    const auto admitted = impl_->AdmitOperation();
    if (!admitted) return Failure(ErrorCode::closed, "Engine is closed");
    const Impl& impl = *impl_;
    std::shared_lock guard(impl.mutex);
    EngineStats stats;
    stats.published_sequence = impl.published_sequence;
    stats.checkpoint_sequence = impl.manifest.checkpoint_sequence;
    stats.view_generation = impl.view.view_generation;
    stats.live_vectors = impl.live_count;
    if (impl.governor) {
        stats.memory_accounted_bytes = MemoryAccountedBytes(*impl.governor);
        stats.rebuild_budget_active = impl.governor->Mode() == BudgetMode::rebuild;
    }
    stats.delta_resident_bytes = impl.delta_resident_bytes;
    stats.compact_delta = impl.options.compact_delta;
    stats.compact_bytes = impl.compact.resident;
    stats.compact_peak = impl.compact.peak;
    stats.compact_old_peak = impl.compact.old_peak;
    stats.compact_built = impl.compact.built;
    stats.compact_build_ns = impl.compact.build_ns;
    stats.compact_refused = impl.compact.refused;
    stats.compact_failed = impl.compact.failed;
    stats.compact_unsupported = impl.compact.unsupported;
    stats.compact_cancelled = impl.compact.cancelled;
    stats.compact_mismatch = impl.compact.mismatch;
    stats.compact_bound = impl.compact.bound;
    stats.compact_cold_rows = impl.compact.cold_rows;
    stats.retired_pinned_bytes = 0;
    if (impl.backend) {
        const auto counters = impl.backend->Stats();
        stats.io_reads_submitted = counters.io_reads_submitted;
        stats.io_read_bytes_completed = counters.io_read_bytes_completed;
        stats.io_read_errors = counters.io_read_errors;
    }
    if (impl.reader) {
        const auto reads = impl.reader->Stats();
        stats.cache_resident_bytes = reads.cache_resident_bytes;
        stats.cache_hits = reads.cache_hits;
        stats.cache_misses = reads.cache_misses;
        stats.prefetch_submitted = reads.prefetch_submitted;
        stats.prefetch_consumed = reads.prefetch_consumed;
        stats.prefetch_ready_at_demand = reads.prefetch_ready_at_demand;
        stats.peak_inflight_reads = reads.peak_inflight_reads;
        stats.peak_prefetch_reads = reads.peak_prefetch_reads;
        stats.background_reads_submitted = reads.background_submitted;
        stats.peak_background_reads = reads.peak_background_reads;
    }
    {
        std::lock_guard maintenance(impl.maintenance_stats_mutex);
        stats.maintenance_failures = impl.maintenance_errors;
        stats.last_maintenance_error = impl.last_maintenance_error;
        stats.last_maintenance_system_error = impl.last_maintenance_system_error;
    }
    stats.small_merges_skipped = impl.small_merges_skipped.load();
    stats.maintenance_workspace_peak_bytes = impl.maintenance_peak.load();
    stats.segments_pending_reclamation = impl.recycle_pending.load();
    stats.pending_reclamation_graph_bytes = impl.recycle_graph_bytes.load();
    stats.active_disk_segments = impl.manifest.segment_count;
    for (std::uint32_t index = 0; index < impl.manifest.segment_count; ++index) {
        const auto& segment = impl.manifest.segments[index];
        if (!impl.options.preserve_base_on_merge || segment.kind != SegmentKind::base)
            stats.merge_candidate_graph_bytes += segment.file_bytes;
    }
    stats.checkpoints_completed = impl.checkpoints_completed;
    stats.last_checkpoint_captured_rows = impl.last_checkpoint_captured_rows;
    stats.last_checkpoint_output_rows = impl.last_checkpoint_output_rows;
    stats.last_merge_input_rows = impl.last_merge_input_rows;
    stats.last_merge_output_rows = impl.last_merge_output_rows;
    stats.last_merge_input_graph_bytes = impl.last_merge_input_graph_bytes;
    stats.last_checkpoint_stage_ns = impl.last_checkpoint_stage_ns;
    stats.last_merge_stage_ns = impl.last_merge_stage_ns;
    stats.wal_bytes_written = impl.wal_bytes_written;
    stats.checkpoint_bytes_written = impl.checkpoint_bytes_written;
    stats.merge_bytes_written = impl.merge_bytes_written;
    stats.compactions_completed = impl.compactions_completed;
    stats.logical_update_bytes = impl.logical_update_bytes;
    stats.pending_write_count = impl.pending_writes.load();
    // Unflushed delta is the merge backlog: bytes that are durable in the WAL
    // but still have to be written again as a segment.
    stats.merge_backlog_bytes = impl.delta && impl.manifest.dimension != 0
        ? static_cast<std::uint64_t>(impl.delta->CommittedCount()) *
              DeltaRecordBytes(impl.manifest.dimension)
        : 0;
    return stats;
} catch (...) {
    return CaughtError();
}

Result<Success> Engine::QuiesceReads(std::chrono::steady_clock::time_point deadline) try {
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    const auto admitted = impl_->AdmitOperation();
    if (!admitted) return Failure(ErrorCode::closed, "Engine is closed");
    std::shared_lock guard(impl_->mutex);
    return impl_->reader->Quiesce(deadline);
} catch (...) {
    return CaughtError();
}

Result<Success> Engine::Close() try {
    if (!impl_) return Failure(ErrorCode::closed, "Engine is closed");
    return impl_->Shutdown();
} catch (...) {
    return CaughtError();
}

}  // namespace agent_io
