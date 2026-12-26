// Stage 7 B checks: checkpoint, generation switch, compaction and reclamation.
//
// The acceptance condition is narrow: what a query answered before a checkpoint
// it must still answer after one, the files a merge supersedes must stop
// existing, and the WAL must not keep records that are already in a segment.

#include "agent_io/engine.hpp"
#include "agent_io/index.hpp"
#include "agent_io/storage.hpp"
#include "agent_io/synchronous_storage.hpp"

#include "../../src/engine/maintenance_test_hook.hpp"
#include "../../src/index/builder.hpp"
#include "../../src/index/delta.hpp"
#include "../../src/index/compact.hpp"
#include "../../src/index/digest.hpp"
#include "../../src/index/digest_test_hook.hpp"
#include "../../src/index/maintenance_cancellation.hpp"
#include "../../src/index/publish.hpp"
#include "../../src/index/reader.hpp"

#include <windows.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <functional>
#include <future>
#include <iterator>
#include <map>
#include <memory>
#include <mutex>
#include <new>
#include <string>
#include <string_view>
#include <system_error>
#include <thread>
#include <vector>

namespace {

using namespace agent_io;

bool compact_cases = false;
int g_checks = 0;
int g_failures = 0;

void Require(bool condition, const char* message) {
    ++g_checks;
    if (!condition) {
        ++g_failures;
        std::fprintf(stderr, "FAIL: %s\n", message);
    }
}

const Error* AsError(const Result<Success>& result) {
    return std::holds_alternative<Error>(result) ? &std::get<Error>(result) : nullptr;
}

std::uint32_t NextRandom(std::uint64_t& state) {
    state += 0x9e3779b97f4a7c15ull;
    std::uint64_t value = state;
    value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ull;
    value = (value ^ (value >> 27)) * 0x94d049bb133111ebull;
    value ^= value >> 31;
    return static_cast<std::uint32_t>(value >> 32);
}

double NextUnit(std::uint64_t& state) {
    return static_cast<double>(NextRandom(state)) / 4294967296.0;
}

double SquaredL2(const float* left, const float* right, std::uint32_t dimension) {
    double total = 0.0;
    for (std::uint32_t index = 0; index < dimension; ++index) {
        const double delta = static_cast<double>(left[index]) - static_cast<double>(right[index]);
        total += delta * delta;
    }
    return total;
}

struct Fixture {
    std::filesystem::path root;
    std::filesystem::path index;
    std::filesystem::path staging;
    std::vector<float> values;
    std::vector<VectorId> identifiers;
    std::uint32_t dimension = 8;
    std::uint32_t count = 384;
};

std::uint64_t g_serial = 0;

Fixture Prepare(const std::string& name, std::uint32_t count = 384,
                std::uint32_t dimension = 8, std::uint32_t degree = 16) {
    Fixture fixture;
    fixture.count = count;
    fixture.dimension = dimension;
    fixture.root = std::filesystem::temp_directory_path() /
        ("agent_io_maintenance_" + name + "_" + std::to_string(GetCurrentProcessId()) + "_" +
         std::to_string(++g_serial));
    std::error_code error;
    std::filesystem::remove_all(fixture.root, error);
    std::filesystem::create_directories(fixture.root, error);
    fixture.index = fixture.root / "index";
    fixture.staging = fixture.root / "index.staging";

    const std::uint32_t clusters = 12;
    std::uint64_t seed = 11;
    std::vector<float> centers(static_cast<std::size_t>(clusters) * fixture.dimension);
    for (auto& value : centers) value = static_cast<float>(NextUnit(seed) * 4.0 - 2.0);
    fixture.values.assign(static_cast<std::size_t>(fixture.count) * fixture.dimension, 0.0f);
    fixture.identifiers.resize(fixture.count);
    for (std::uint32_t index = 0; index < fixture.count; ++index) {
        // Scatter cluster membership instead of assigning it by row number.
        // A row-modulo layout aliases with any evenly spaced entry seeds, which
        // makes a search defect look like a fixture property.
        const std::uint32_t cluster = static_cast<std::uint32_t>(NextRandom(seed) % clusters);
        for (std::uint32_t component = 0; component < fixture.dimension; ++component) {
            const double noise = (NextUnit(seed) - 0.5) * 0.05;
            fixture.values[static_cast<std::size_t>(index) * fixture.dimension + component] =
                centers[static_cast<std::size_t>(cluster) * fixture.dimension + component] +
                static_cast<float>(noise);
        }
        fixture.identifiers[index] = 500u + index * 3u;
    }

    const auto vectors_path = fixture.root / "vectors.f32";
    const auto ids_path = fixture.root / "ids.u64";
    {
        std::ofstream vectors(vectors_path, std::ios::binary | std::ios::trunc);
        vectors.write(reinterpret_cast<const char*>(fixture.values.data()),
                      static_cast<std::streamsize>(fixture.values.size() * sizeof(float)));
    }
    {
        std::ofstream ids(ids_path, std::ios::binary | std::ios::trunc);
        ids.write(reinterpret_cast<const char*>(fixture.identifiers.data()),
                  static_cast<std::streamsize>(fixture.identifiers.size() * sizeof(VectorId)));
    }

    FirstBuildRequest request;
    request.vectors_path = vectors_path;
    request.ids_path = ids_path;
    request.dimension = fixture.dimension;
    request.max_degree = degree;
    request.build_beam = 4;
    request.vector_count = fixture.count;
    request.staging_directory = fixture.staging;
    request.output_directory = fixture.index;
    request.build_id = "maintenance-test";
    request.native_parameters = "R16 exact-knn baseline";
    request.native_version = "test-native-1.0";
    request.min_free_disk_bytes = 0;
    const auto built = RunFirstBuild(request);
    if (std::holds_alternative<Error>(built))
        std::fprintf(stderr, "  fixture build error: %s\n",
                     std::get<Error>(built).message.c_str());
    Require(std::holds_alternative<BuildOutcome>(built), "fixture index builds");
    return fixture;
}

EngineOptions Options(std::uint64_t delta_bytes = 8u << 20, bool maintenance = false) {
    EngineOptions options;
    options.compact_delta = compact_cases;
    const std::uint64_t total = 96u << 20;
    const std::uint64_t cache = 8u << 20;
    const std::uint64_t metadata = 8u << 20;
    const std::uint64_t reserve = 8u << 20;
    options.memory.total_bytes = total;
    options.memory.cache_bytes = cache;
    options.memory.delta_bytes = delta_bytes;
    options.memory.metadata_bytes = metadata;
    options.memory.workspace_bytes = total - cache - delta_bytes - metadata - reserve;
    options.memory.reserve_bytes = reserve;
    options.block_bytes = 4096;
    options.max_queries = 4;
    options.max_inflight_reads = 64;
    options.direct_reads = true;
    if (maintenance) {
        // A rebuild budget has to name the same total as the query budget; the
        // governor refuses anything else rather than shifting memory silently.
        auto rebuild = options.memory;
        // The cache and delta slots can stay live throughout a rebuild.
        rebuild.workspace_bytes += 1u << 20;
        rebuild.reserve_bytes -= 1u << 20;
        options.rebuild_memory = rebuild;
        options.max_delta_segments = 2;
        options.checkpoint_trigger_vectors = 8;
        options.maintenance_interval = std::chrono::milliseconds(10);
    }
    return options;
}

// One maintenance policy, expressed only through EngineOptions so an ablation
// arm differs from the shipped default by nothing but these numbers.
EngineOptions PolicyOptions(std::uint32_t trigger, std::uint32_t max_segments, bool settle,
                            std::uint64_t merge_min_bytes) {
    EngineOptions options = Options(8u << 20, true);
    options.checkpoint_trigger_vectors = trigger;
    options.max_delta_segments = max_segments;
    options.maintenance_settle_flush = settle;
    options.merge_min_bytes = merge_min_bytes;
    return options;
}

std::unique_ptr<Engine> OpenFixture(const Fixture& fixture, const EngineOptions& options) {
    auto opened = Engine::Open(fixture.index, options);
    if (std::holds_alternative<Error>(opened))
        std::fprintf(stderr, "  open error: %s\n",
                     std::get<Error>(opened).message.c_str());
    Require(std::holds_alternative<std::unique_ptr<Engine>>(opened), "engine opens");
    if (!std::holds_alternative<std::unique_ptr<Engine>>(opened)) return nullptr;
    return std::get<std::unique_ptr<Engine>>(std::move(opened));
}

std::vector<float> VectorFor(const Fixture& fixture, std::uint32_t index) {
    std::vector<float> values(fixture.dimension);
    for (std::uint32_t component = 0; component < fixture.dimension; ++component)
        values[component] =
            fixture.values[static_cast<std::size_t>(index) * fixture.dimension + component];
    return values;
}

// A vector that is deliberately far from every fixture cluster, so a merged
// segment cannot pass by accident: only the write itself can produce it.
std::vector<float> FarVector(const Fixture& fixture, std::uint32_t index) {
    std::vector<float> values(fixture.dimension);
    for (std::uint32_t component = 0; component < fixture.dimension; ++component) {
        const double base = static_cast<double>(component + 1) * 1.5;
        const double offset = static_cast<double>(index) * 0.25;
        values[component] = static_cast<float>(base + offset);
    }
    return values;
}

std::vector<std::filesystem::path> WalFiles(const Fixture& fixture) {
    std::vector<std::filesystem::path> paths;
    const auto directory = fixture.index / "wal";
    std::error_code error;
    if (!std::filesystem::is_directory(directory, error)) return paths;
    for (const auto& entry : std::filesystem::directory_iterator(directory, error)) {
        if (error) break;
        if (!entry.is_regular_file(error) || error) continue;
        if (entry.path().extension() == ".log") paths.push_back(entry.path());
    }
    std::sort(paths.begin(), paths.end());
    return paths;
}

std::uint32_t SegmentDirectories(const Fixture& fixture) {
    std::uint32_t count = 0;
    const auto directory = fixture.index / "segments";
    std::error_code error;
    if (!std::filesystem::is_directory(directory, error)) return 0;
    for (const auto& entry : std::filesystem::directory_iterator(directory, error)) {
        if (error) break;
        if (entry.is_directory(error) && !error) ++count;
    }
    return count;
}

std::vector<VectorId> QueryIds(Engine& engine, const std::vector<float>& query,
                              std::uint32_t k) {
    SearchOptions options;
    options.k = k;
    options.candidate_limit = 64;
    auto found = engine.Search(query, options);
    std::vector<VectorId> ids;
    if (const auto* error = std::get_if<Error>(&found)) {
        std::fprintf(stderr, "  search error: %s\n", error->message.c_str());
        return ids;
    }
    for (const auto& neighbour : std::get<SearchResult>(found).neighbors)
        ids.push_back(neighbour.id);
    return ids;
}

bool HasSingleMatchWithDeltaScan(Engine& engine, const std::vector<float>& query,
                                VectorId id, std::uint64_t expected_delta_records) {
    SearchOptions options;
    options.k = 1;
    options.candidate_limit = 64;
    const auto found = engine.Search(query, options);
    const auto* result = std::get_if<SearchResult>(&found);
    return result && result->neighbors.size() == 1 && result->neighbors.front().id == id &&
           result->metrics.delta_records_scanned == expected_delta_records;
}

bool WaitFor(const std::function<bool()>& predicate, std::chrono::milliseconds timeout) {
    const auto deadline = std::chrono::steady_clock::now() + timeout;
    while (std::chrono::steady_clock::now() < deadline) {
        if (predicate()) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    return predicate();
}

// --- cases ---------------------------------------------------------------

void RequirePublished(const Fixture& fixture, Generation generation, Sequence checkpoint) {
    const auto described = DescribeIndex(fixture.index);
    const auto* index = std::get_if<IndexDescription>(&described);
    Require(index && index->generation == generation && index->checkpoint_sequence == checkpoint,
            "CURRENT resolves to the expected manifest and checkpoint");
    std::ifstream pointer(fixture.index / "CURRENT", std::ios::binary);
    const std::string text{std::istreambuf_iterator<char>(pointer), {}};
    const auto decoded = DecodeCurrent(text);
    const auto* current = std::get_if<CurrentRecord>(&decoded);
    if (!current) {
        Require(false, "CURRENT decodes");
        return;
    }
    const auto hashed = HashFile(fixture.index / current->manifest);
    const auto* hash = std::get_if<Digest>(&hashed);
    Require(hash && *hash == current->manifest_sha256, "CURRENT carries the actual manifest hash");
}

BOOL WINAPI FailSegmentRename(LPCWSTR, LPCWSTR, DWORD) {
    SetLastError(ERROR_ACCESS_DENIED);
    return FALSE;
}

using MaintenanceEvent = maintenance_test::Event;

class PauseMaintenance {
public:
    explicit PauseMaintenance(MaintenanceEvent point) : point_(point) {
        active_ = this;
        maintenance_test::observer.store(&Observe);
    }

    ~PauseMaintenance() {
        maintenance_test::observer.store(nullptr);
        active_ = nullptr;
    }

    bool WaitFor(MaintenanceEvent event) {
        std::unique_lock lock(mutex_);
        return changed_.wait_for(lock, std::chrono::seconds(8),
                                 [&] { return counts_[Index(event)] != 0; });
    }

    int Count(MaintenanceEvent event) {
        const std::lock_guard lock(mutex_);
        return counts_[Index(event)];
    }

    std::chrono::steady_clock::time_point Deadline() {
        const std::lock_guard lock(mutex_);
        return deadline_;
    }

    void Release() {
        const std::lock_guard lock(mutex_);
        released_ = true;
        changed_.notify_all();
    }

private:
    static std::size_t Index(MaintenanceEvent event) { return static_cast<std::size_t>(event); }

    static void Observe(MaintenanceEvent event,
                        std::chrono::steady_clock::time_point deadline) noexcept {
        auto& pause = *active_;
        std::unique_lock lock(pause.mutex_);
        const auto count = ++pause.counts_[Index(event)];
        const bool block = event == pause.point_ && count == 1;
        if (block) pause.deadline_ = deadline;
        pause.changed_.notify_all();
        if (block)
            static_cast<void>(pause.changed_.wait_for(lock, std::chrono::seconds(15),
                                                      [&] { return pause.released_; }));
    }

    static inline PauseMaintenance* active_ = nullptr;
    MaintenanceEvent point_;
    std::mutex mutex_;
    std::condition_variable changed_;
    std::array<int, static_cast<std::size_t>(MaintenanceEvent::count)> counts_{};
    std::chrono::steady_clock::time_point deadline_{};
    bool released_ = false;
};

EngineOptions CheckpointTimingOptions() {
    auto options = Options();
    options.resources.min_free_disk_bytes = 0;
    return options;
}

void TestCheckpointTimesOutWaitingForMaintenance() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("checkpoint-queue-timeout", 32);
    PauseMaintenance pause(MaintenanceEvent::checkpoint_staged);
    auto engine = OpenFixture(fixture, CheckpointTimingOptions());
    if (!engine) return;
    Require(std::holds_alternative<WriteReceipt>(
                engine->Insert(971001, FarVector(fixture, 0), WriteOptions{})),
            "queued checkpoint fixture confirms sequence 1");
    auto holder = std::async(std::launch::async, [&] { return engine->Checkpoint(30s); });
    const auto entered = pause.WaitFor(MaintenanceEvent::checkpoint_staged);
    Require(entered, "first checkpoint holds maintenance while staged");
    if (!entered) {
        pause.Release();
        return;
    }
    auto queued = std::async(std::launch::async, [&] { return engine->Checkpoint(100ms); });
    Require(queued.wait_for(4s) == std::future_status::ready,
            "queued checkpoint returns while the first still holds maintenance");
    pause.Release();
    const auto rejected = queued.get();
    const auto* error = std::get_if<Error>(&rejected);
    Require(error && error->code == ErrorCode::deadline_exceeded &&
                error->message.find("waiting for maintenance") != std::string::npos,
            "maintenance queue consumes the checkpoint deadline");
    const auto completed = holder.get();
    const auto* receipt = std::get_if<CheckpointReceipt>(&completed);
    Require(receipt && receipt->target_sequence == 1 && receipt->checkpoint_sequence == 1 &&
                pause.Count(MaintenanceEvent::checkpoint_started) == 1,
            "only the holder builds and publishes the captured sequence");
    RequirePublished(fixture, 2, 1);
}

void TestCheckpointTimesOutWhileStaged() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("checkpoint-staged-timeout", 32);
    PauseMaintenance pause(MaintenanceEvent::checkpoint_staged);
    auto engine = OpenFixture(fixture, CheckpointTimingOptions());
    if (!engine) return;
    constexpr VectorId id = 971002;
    const auto values = FarVector(fixture, 0);
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(id, values, WriteOptions{})),
            "staged checkpoint fixture confirms sequence 1");
    auto work = std::async(std::launch::async, [&] { return engine->Checkpoint(4s); });
    const auto entered = pause.WaitFor(MaintenanceEvent::checkpoint_staged);
    Require(entered, "pause after the segment has been staged");
    if (entered) std::this_thread::sleep_until(pause.Deadline() + 20ms);
    pause.Release();
    const auto cancelled = work.get();
    const auto* error = std::get_if<Error>(&cancelled);
    Require(error && error->code == ErrorCode::deadline_exceeded,
            "staged checkpoint returns deadline_exceeded");
    RequirePublished(fixture, 1, 0);
    Require(pause.Count(MaintenanceEvent::current_replaced) == 0 &&
                SegmentDirectories(fixture) == 1 && !WalFiles(fixture).empty(),
            "cancellation keeps the WAL and leaves only the original published segment");
    for (const auto& entry : std::filesystem::directory_iterator(fixture.index))
        Require(!entry.path().filename().native().starts_with(L"checkpoint-"),
                "cancellation removes the staged checkpoint directory");
    Require(std::holds_alternative<Success>(engine->Close()), "close after staged cancellation");
    engine = OpenFixture(fixture, CheckpointTimingOptions());
    if (!engine) return;
    const auto stats = std::get<EngineStats>(engine->Stats());
    Require(stats.published_sequence == 1 && stats.checkpoint_sequence == 0 &&
                HasSingleMatchWithDeltaScan(*engine, values, id, 1),
            "restart recovers the confirmed write from the WAL");
    const auto retried = engine->Checkpoint(5s);
    const auto* receipt = std::get_if<CheckpointReceipt>(&retried);
    Require(receipt && receipt->target_sequence == 1 && receipt->checkpoint_sequence == 1,
            "a new checkpoint can publish the recovered sequence");
}

void TestCheckpointFinishesAfterCurrentReplacement() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("checkpoint-committed-timeout", 32);
    PauseMaintenance pause(MaintenanceEvent::current_replaced);
    auto engine = OpenFixture(fixture, CheckpointTimingOptions());
    if (!engine) return;
    constexpr VectorId id = 971003;
    const auto values = FarVector(fixture, 0);
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(id, values, WriteOptions{})),
            "publishing checkpoint fixture confirms sequence 1");
    auto work = std::async(std::launch::async, [&] { return engine->Checkpoint(4s); });
    const auto entered = pause.WaitFor(MaintenanceEvent::current_replaced);
    Require(entered, "pause after replacing CURRENT and before adoption");
    if (entered) {
        std::this_thread::sleep_until(pause.Deadline() + 20ms);
        RequirePublished(fixture, 2, 1);
    }
    pause.Release();
    const auto result = work.get();
    const auto* receipt = std::get_if<CheckpointReceipt>(&result);
    Require(receipt && receipt->target_sequence == 1 && receipt->checkpoint_sequence == 1 &&
                receipt->manifest_generation == 2,
            "checkpoint reports the committed target even after the deadline");
    Require(QueryIds(*engine, values, 1) == std::vector<VectorId>{id},
            "the committed checkpoint is adopted by the running engine");
    Require(std::holds_alternative<Success>(engine->Close()), "close after completed adoption");
    engine = OpenFixture(fixture, CheckpointTimingOptions());
    if (!engine) return;
    const auto stats = std::get<EngineStats>(engine->Stats());
    Require(stats.published_sequence == 1 && stats.checkpoint_sequence == 1 &&
                HasSingleMatchWithDeltaScan(*engine, values, id, 0),
            "restart opens the committed segment without replaying its WAL record");
}

void TestCloseStopsMaintenanceBetweenTasks() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("maintenance-close-between-tasks", 32);
    auto options = Options(8u << 20, true);
    options.checkpoint_trigger_vectors = 1;
    options.max_delta_segments = 1;
    options.resources.min_free_disk_bytes = 0;
    PauseMaintenance pause(MaintenanceEvent::background_checkpoint_finished);
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;
    constexpr VectorId id = 971004;
    const auto values = FarVector(fixture, 0);
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(id, values, WriteOptions{})),
            "one confirmed write triggers a checkpoint followed by a due merge");
    const auto entered = pause.WaitFor(MaintenanceEvent::background_checkpoint_finished);
    Require(entered, "pause the background worker between checkpoint and merge");
    if (!entered) {
        pause.Release();
        return;
    }
    RequirePublished(fixture, 2, 1);
    auto close = std::async(std::launch::async, [&] { return engine->Close(); });
    Require(pause.WaitFor(MaintenanceEvent::stop_requested), "Close has stopped admission");
    Require(close.wait_for(0ms) == std::future_status::timeout,
            "Close waits for the background worker");
    pause.Release();
    Require(std::holds_alternative<Success>(close.get()), "Close drains the worker");
    Require(pause.Count(MaintenanceEvent::checkpoint_started) == 1 &&
                pause.Count(MaintenanceEvent::compaction_started) == 0,
            "the worker started one checkpoint and no merge after the stop request");
    RequirePublished(fixture, 2, 1);
    engine = OpenFixture(fixture, Options());
    if (!engine) return;
    const auto stats = std::get<EngineStats>(engine->Stats());
    Require(stats.published_sequence == 1 && stats.checkpoint_sequence == 1 &&
                HasSingleMatchWithDeltaScan(*engine, values, id, 0),
            "restart after Close sees the completed checkpoint and no uncovered WAL record");
}

void TestCheckpointRetriesAfterFailedCurrentWrite() {
    using namespace std::chrono_literals;
    for (const bool restart : {false, true}) {
        auto fixture = Prepare(restart ? "retry-restart" : "retry-in-place");
        auto engine = OpenFixture(fixture, Options());
        if (!engine) return;
        const auto values = FarVector(fixture, 0);
        const VectorId id = 900001;
        Require(std::holds_alternative<WriteReceipt>(
                    engine->Insert(id, values, WriteOptions{})),
                "retry fixture write is confirmed");
        const auto obstruction = fixture.index / "CURRENT.tmp";
        Require(std::filesystem::create_directory(obstruction), "CURRENT write is obstructed");
        const auto failed = engine->Checkpoint(5s);
        const auto* error = std::get_if<Error>(&failed);
        Require(error && error->code == ErrorCode::io_error, "obstructed checkpoint fails");
        Require(std::filesystem::is_regular_file(fixture.index / "manifests/manifest-2.json"),
                "failed CURRENT write leaves an unpublished manifest");
        RequirePublished(fixture, 1, 0);
        Require(QueryIds(*engine, values, 1) == std::vector<VectorId>{id},
                "failed checkpoint leaves the confirmed write readable");
        Require(std::filesystem::remove(obstruction), "CURRENT obstruction is removed");
        if (restart) {
            static_cast<void>(engine->Close());
            engine = OpenFixture(fixture, Options());
            if (!engine) return;
        }
        const auto retried = engine->Checkpoint(5s);
        const auto* receipt = std::get_if<CheckpointReceipt>(&retried);
        Require(receipt && receipt->manifest_generation > 2 && receipt->checkpoint_sequence == 1,
                "checkpoint retries beyond the unused manifest generation");
        if (receipt) RequirePublished(fixture, receipt->manifest_generation, 1);
        static_cast<void>(engine->Close());
        engine = OpenFixture(fixture, Options());
        if (!engine) return;
        Require(QueryIds(*engine, values, 1) == std::vector<VectorId>{id},
                "checkpoint retry preserves the confirmed write across reopen");
        const auto next = engine->Upsert(id, FarVector(fixture, 1), WriteOptions{});
        const auto* write = std::get_if<WriteReceipt>(&next);
        Require(write && write->sequence == 2, "writes continue after retry");
        Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
                "checkpoints continue after retry");
    }
}

thread_local HANDLE held_new_metadata = INVALID_HANDLE_VALUE;

BOOL WINAPI RenameWithLockedMetadata(LPCWSTR source, LPCWSTR destination, DWORD flags) {
    if (!MoveFileExW(source, destination, flags)) return FALSE;
    const auto metadata = std::filesystem::path(destination) / "segment.json";
    held_new_metadata = CreateFileW(metadata.c_str(), GENERIC_READ, 0, nullptr,
                                   OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    return TRUE;
}

void TestCheckpointPublicationFailureBoundaries() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("publish-faults");
    auto engine = OpenFixture(fixture, Options());
    if (!engine) return;
    const VectorId id = 900002;
    const auto values = FarVector(fixture, 0);
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(id, values, WriteOptions{})),
            "publication fault fixture confirms a write");

    const auto native_rename = SegmentRename();
    SegmentRename() = FailSegmentRename;
    const auto rename_failure = engine->Checkpoint(5s);
    SegmentRename() = native_rename;
    const auto* rename_error = std::get_if<Error>(&rename_failure);
    Require(rename_error && rename_error->code == ErrorCode::io_error &&
                rename_error->system_error == ERROR_ACCESS_DENIED,
            "segment rename failure preserves the native error");
    RequirePublished(fixture, 1, 0);
    Require(SegmentDirectories(fixture) == 1, "the failed rename cannot publish a new segment");

    const auto manifest_temp = fixture.index / "manifests/manifest-2.json.tmp";
    Require(std::filesystem::create_directory(manifest_temp), "manifest write is obstructed");
    const auto manifest_failure = engine->Checkpoint(5s);
    const auto* manifest_error = std::get_if<Error>(&manifest_failure);
    Require(manifest_error && manifest_error->message == "Cannot write the manifest",
            "manifest staging failure is reported");
    RequirePublished(fixture, 1, 0);
    Require(std::filesystem::remove(manifest_temp), "manifest obstruction is removed");

    const auto current = fixture.index / "CURRENT";
    HANDLE held = CreateFileW(current.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    Require(held != INVALID_HANDLE_VALUE, "CURRENT is open without delete sharing");
    if (held == INVALID_HANDLE_VALUE) return;
    const auto switch_failure = engine->Checkpoint(5s);
    CloseHandle(held);
    const auto* switch_error = std::get_if<Error>(&switch_failure);
    Require(switch_error && switch_error->code == ErrorCode::io_error &&
                switch_error->message.find("Cannot switch CURRENT") == 0,
            "CURRENT replacement failure leaves the old generation available");
    RequirePublished(fixture, 1, 0);

    // Deny reads of the new segment metadata after it moves into place.
    // Adoption still has to verify that segment after CURRENT switches.
    SegmentRename() = RenameWithLockedMetadata;
    const auto reopen_failure = engine->Checkpoint(5s);
    SegmentRename() = native_rename;
    Require(held_new_metadata != INVALID_HANDLE_VALUE, "new segment metadata is held exclusively");
    if (held_new_metadata != INVALID_HANDLE_VALUE) CloseHandle(held_new_metadata);
    held_new_metadata = INVALID_HANDLE_VALUE;
    const auto* reopen_error = std::get_if<Error>(&reopen_failure);
    Require(reopen_error && reopen_error->code == ErrorCode::recovery_required,
            "new generation reopen failure requires recovery");
    RequirePublished(fixture, 3, 1);
    const auto stopped = engine->Upsert(id, FarVector(fixture, 1), WriteOptions{});
    const auto* stopped_error = std::get_if<Error>(&stopped);
    Require(stopped_error && stopped_error->code == ErrorCode::recovery_required,
            "no write is confirmed after a failed adoption");
    Require(!WalFiles(fixture).empty(), "WAL remains after a failed adoption");

    static_cast<void>(engine->Close());
    engine = OpenFixture(fixture, Options());
    if (!engine) return;
    Require(QueryIds(*engine, values, 1) == std::vector<VectorId>{id},
            "restart adopts the published generation with the confirmed write");
    const auto next = engine->Upsert(id, FarVector(fixture, 1), WriteOptions{});
    const auto* write = std::get_if<WriteReceipt>(&next);
    Require(write && write->sequence == 2, "restart allows the next write sequence");
    Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
            "restart allows another checkpoint after failed adoption");
}

void TestEngineApiFailureBoundaries() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("api-faults");
    const auto options = Options();
    auto invalid = options;
    invalid.max_pending_writes = 0;
    const auto pending = Engine::Open(fixture.index, invalid);
    const auto* pending_error = std::get_if<Error>(&pending);
    Require(pending_error && pending_error->code == ErrorCode::invalid_argument,
            "Open rejects a zero write limit");
    invalid = options;
    invalid.max_delta_segments = 0;
    const auto segments = Engine::Open(fixture.index, invalid);
    const auto* segment_error = std::get_if<Error>(&segments);
    Require(segment_error && segment_error->code == ErrorCode::invalid_argument,
            "Open rejects a zero merge threshold");

    struct RestoreHashHook {
        decltype(digest_test::on_hash) previous = digest_test::on_hash;
        ~RestoreHashHook() { digest_test::on_hash = previous; }
    };
    {
        const RestoreHashHook restore;
        digest_test::on_hash = [](const std::filesystem::path&) { throw std::bad_alloc{}; };
        const auto opened = Engine::Open(fixture.index, options);
        const auto* error = std::get_if<Error>(&opened);
        Require(error && error->code == ErrorCode::resource_exhausted,
                "Open reports allocation failure after acquiring the directory lock");
    }
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;
    const VectorId id = 900002;
    const auto values = FarVector(fixture, 0);
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(id, values, WriteOptions{})),
            "exception fixture confirms a write");
    {
        const RestoreHashHook restore;
        static thread_local unsigned manifest_hashes;
        manifest_hashes = 0;
        digest_test::on_hash = [](const std::filesystem::path& path) {
            if (path.filename() == "manifest-2.json" && ++manifest_hashes == 2)
                throw std::system_error(ERROR_ACCESS_DENIED, std::system_category());
        };
        const auto checkpoint = engine->Checkpoint(5s);
        const auto* error = std::get_if<Error>(&checkpoint);
        Require(error && error->code == ErrorCode::recovery_required &&
                    error->system_error == ERROR_ACCESS_DENIED,
                "an exception while adopting CURRENT reports recovery and preserves the system code");
    }
    RequirePublished(fixture, 2, 1);
    const auto blocked = engine->Upsert(id, values, WriteOptions{});
    const auto* error = std::get_if<Error>(&blocked);
    Require(error && error->code == ErrorCode::recovery_required,
            "writes stop after an exception while adopting CURRENT");
    static_cast<void>(engine->Close());
    engine = OpenFixture(fixture, options);
    if (!engine) return;
    Require(QueryIds(*engine, values, 1) == std::vector<VectorId>{id},
            "reopening restores the acknowledged write");
    const auto resumed = engine->Upsert(id, values, WriteOptions{});
    const auto* receipt = std::get_if<WriteReceipt>(&resumed);
    Require(receipt && receipt->sequence == 2, "reopening permits the next write sequence");
}

void TestMaintenanceDrainsFullManifest() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("full-manifest");
    auto legacy_fixture = Options();
    legacy_fixture.resources.max_disk_segments = kMaxManifestSegments + 1;
    auto engine = OpenFixture(fixture, legacy_fixture);
    if (!engine) return;
    const VectorId base = 910000;
    for (std::uint32_t i = 0; i < kMaxManifestSegments - 1; ++i) {
        Require(std::holds_alternative<WriteReceipt>(
                    engine->Insert(base + i, FarVector(fixture, i), WriteOptions{})),
                "full manifest fixture write");
        Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
                "full manifest fixture checkpoint");
    }
    Require(SegmentDirectories(fixture) == kMaxManifestSegments, "all manifest slots are occupied");
    // The newest value of an existing ID is in the WAL, not in any of the segments.
    const auto tail = FarVector(fixture, kMaxManifestSegments);
    const auto updated = engine->Upsert(base, tail, WriteOptions{});
    const auto* write = std::get_if<WriteReceipt>(&updated);
    Require(write && write->sequence == kMaxManifestSegments, "WAL tail is confirmed");
    static_cast<void>(engine->Close());

    // With one delta slot the WAL tail already occupies the available budget.
    auto constrained = Options(DeltaRecordBytes(fixture.dimension), true);
    constrained.rebuild_memory->reserve_bytes += constrained.rebuild_memory->workspace_bytes - 1;
    constrained.rebuild_memory->workspace_bytes = 1;
    engine = OpenFixture(fixture, constrained);
    if (!engine) return;
    const auto checkpoint = engine->Checkpoint(5s);
    const auto* checkpoint_error = std::get_if<Error>(&checkpoint);
    Require(checkpoint_error && checkpoint_error->code == ErrorCode::resource_exhausted,
            "a full manifest rejects checkpointing before it stages a segment");
    const auto refused = engine->Insert(base + kMaxManifestSegments, tail, WriteOptions{});
    const auto* refused_error = std::get_if<Error>(&refused);
    Require(refused_error && refused_error->code == ErrorCode::resource_exhausted,
            "the exhausted delta budget rejects writes while the WAL tail is pinned");
    RequirePublished(fixture, kMaxManifestSegments, kMaxManifestSegments - 1);
    static_cast<void>(engine->Close());

    // Hold the next checkpoint after the merge. Reopening between the two
    // publications must replay the tail without advancing the merge's cut.
    const auto tail_checkpoint = fixture.index / "manifests" /
        ("manifest-" + std::to_string(kMaxManifestSegments + 2) + ".json.tmp");
    Require(std::filesystem::create_directory(tail_checkpoint), "tail checkpoint is obstructed");
    // A soft threshold must not prevent freeing a slot at the hard limit.
    auto options = PolicyOptions(1, kMaxManifestSegments, true, 1ull << 30);
    engine = OpenFixture(fixture, options);
    if (!engine) return;
    const bool merged = WaitFor([&]() {
        const auto stats = engine->Stats();
        const auto* value = std::get_if<EngineStats>(&stats);
        return value && value->merge_bytes_written > 0 &&
               value->checkpoint_sequence == kMaxManifestSegments - 1;
    }, 10s);
    Require(merged, "maintenance frees a slot even when the tail checkpoint is obstructed");
    static_cast<void>(engine->Close());
    RequirePublished(fixture, kMaxManifestSegments + 1, kMaxManifestSegments - 1);
    engine = OpenFixture(fixture, Options());
    if (!engine) return;
    const auto replayed = engine->Get(base);
    const auto* tail_record = std::get_if<StoredVector>(&replayed);
    Require(tail_record && tail_record->version == kMaxManifestSegments &&
                tail_record->values == tail,
            "restart between merge and checkpoint replays the confirmed WAL tail");
    static_cast<void>(engine->Close());
    Require(std::filesystem::remove(tail_checkpoint), "tail checkpoint obstruction is removed");
    engine = OpenFixture(fixture, options);
    if (!engine) return;
    const bool drained = WaitFor([&]() {
        const auto stats = engine->Stats();
        const auto* value = std::get_if<EngineStats>(&stats);
        return value && value->published_sequence == kMaxManifestSegments &&
               value->checkpoint_sequence == kMaxManifestSegments &&
               value->merge_backlog_bytes == 0;
    }, 10s);
    Require(drained, "maintenance frees a slot and drains the remaining WAL tail");
    static_cast<void>(engine->Close());
    engine = OpenFixture(fixture, Options());
    if (!engine) return;

    SearchOptions search;
    search.k = 1;
    search.candidate_limit = 64;
    const auto found = engine->Search(tail, search);
    const auto* answer = std::get_if<SearchResult>(&found);
    Require(answer && answer->neighbors.size() == 1 && answer->neighbors[0].id == base &&
                answer->neighbors[0].version == kMaxManifestSegments,
            "latest version of the WAL tail is visible after restart");
    for (std::uint32_t i = 1; i < kMaxManifestSegments - 1; ++i) {
        const auto read = engine->Get(base + i);
        const auto* stored = std::get_if<StoredVector>(&read);
        Require(stored && stored->version == i + 1 && stored->values == FarVector(fixture, i),
                "materialized write retains its exact version and payload after restart");
    }
    const auto next = engine->Insert(base + kMaxManifestSegments, FarVector(fixture, 30),
                                     WriteOptions{});
    const auto* next_write = std::get_if<WriteReceipt>(&next);
    Require(next_write && next_write->sequence == kMaxManifestSegments + 1,
            "writes continue after draining a full manifest");
    Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
            "checkpoints continue after draining a full manifest");
}

void TestCompactionKeepsSubthresholdWalTail() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("compaction-keeps-wal");
    auto engine = OpenFixture(fixture, Options());
    if (!engine) return;

    constexpr VectorId first = 940000;
    for (std::uint32_t index = 0; index < 2; ++index) {
        Require(std::holds_alternative<WriteReceipt>(
                    engine->Insert(first + index, FarVector(fixture, index), WriteOptions{})),
                "fixture write enters its own segment");
        Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
                "fixture checkpoint publishes");
    }
    Require(std::holds_alternative<WriteReceipt>(
                engine->Insert(first + 2, FarVector(fixture, 2), WriteOptions{})),
            "fixture confirms one more write in the WAL");
    Require(!AsError(engine->Close()), "fixture closes before background compaction");

    auto options = PolicyOptions(8, 2, false, 0);
    options.preserve_base_on_merge = true;
    engine = OpenFixture(fixture, options);
    if (!engine) return;

    const bool merged = WaitFor([&] {
        const auto stats = engine->Stats();
        const auto* value = std::get_if<EngineStats>(&stats);
        return value && value->compactions_completed > 0;
    }, 5s);
    Require(merged, "background compaction combines the checkpointed segments");
    const auto stats = engine->Stats();
    const auto* value = std::get_if<EngineStats>(&stats);
    Require(value && value->checkpoint_sequence == 2 && value->published_sequence == 3 &&
                value->merge_backlog_bytes == DeltaRecordBytes(fixture.dimension),
            "compaction preserves the subthreshold WAL tail");
    const auto tail = engine->Get(first + 2);
    const auto* stored = std::get_if<StoredVector>(&tail);
    Require(stored && stored->version == 3, "the WAL tail remains visible after compaction");
}

std::atomic<int> merge_rename_fault{0};

BOOL WINAPI InjectMergeRenameFailure(LPCWSTR source, LPCWSTR destination, DWORD flags) {
    // SegmentRename is thread-local. Restore the native function for any
    // later checkpoint on this maintenance thread.
    SegmentRename() = &MoveFileExW;
    const auto error = merge_rename_fault.load();
    if (!error) return MoveFileExW(source, destination, flags);
    SetLastError(static_cast<DWORD>(error));
    return FALSE;
}

void ObserveMergeRename(MaintenanceEvent event,
                        std::chrono::steady_clock::time_point) noexcept {
    if (event == MaintenanceEvent::compaction_started)
        SegmentRename() = &InjectMergeRenameFailure;
}

void TestCompactionRenameFailure() {
    using namespace std::chrono_literals;
    for (const int error : {ERROR_SHARING_VIOLATION, ERROR_ACCESS_DENIED}) {
        auto fixture = Prepare("merge-rename-" + std::to_string(error));
        auto engine = OpenFixture(fixture, Options());
        if (!engine) return;
        constexpr VectorId base = 942000;
        for (std::uint32_t i = 0; i < 3; ++i) {
            Require(std::holds_alternative<WriteReceipt>(
                        engine->Insert(base + i, FarVector(fixture, i), WriteOptions{})),
                    "write is confirmed");
            if (i < 2)
                Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
                        "initial segment is checkpointed");
        }
        Require(!AsError(engine->Close()), "fixture closes with a WAL tail");
        const auto check_values = [&] {
            for (std::uint32_t i = 0; i < 3; ++i) {
                const auto got = engine->Get(base + i);
                const auto* row = std::get_if<StoredVector>(&got);
                Require(row && row->version == i + 1 && row->values == FarVector(fixture, i),
                        "confirmed version and payload remain visible");
            }
        };
        auto options = PolicyOptions(8, 2, false, 0);
        options.preserve_base_on_merge = true;
        merge_rename_fault.store(error);
        maintenance_test::observer.store(&ObserveMergeRename);
        engine = OpenFixture(fixture, options);
        if (!engine) {
            maintenance_test::observer.store(nullptr);
            merge_rename_fault.store(0);
            return;
        }
        Require(WaitFor([&] {
                    const auto stats = engine->Stats();
                    const auto* state = std::get_if<EngineStats>(&stats);
                    return state && state->maintenance_failures > 0;
                }, 5s), "background merge reports the rename failure");
        {
            const auto stats = engine->Stats();
            const auto* state = std::get_if<EngineStats>(&stats);
            Require(state && state->last_maintenance_system_error == error &&
                        state->last_maintenance_error == "Cannot move the merged segment into place",
                    "maintenance statistics preserve the exact native error");
            Require(state && state->compactions_completed == 0 && state->merge_bytes_written == 0 &&
                        state->active_disk_segments == 3 && state->checkpoint_sequence == 2 &&
                        state->published_sequence == 3,
                    "failed merge does not publish or advance the checkpoint");
        }
        RequirePublished(fixture, 3, 2);
        Require(SegmentDirectories(fixture) == 3, "failed move adds no published directory");
        check_values();
        if (error == ERROR_ACCESS_DENIED) {
            Require(!AsError(engine->Close()), "restart after failed move");
            maintenance_test::observer.store(nullptr);
            merge_rename_fault.store(0);
            engine = OpenFixture(fixture, options);
            if (!engine) return;
        } else {
            merge_rename_fault.store(0);
        }
        Require(WaitFor([&] {
                    const auto stats = engine->Stats();
                    const auto* state = std::get_if<EngineStats>(&stats);
                    return state && state->compactions_completed == 1;
                }, 5s), "merge succeeds on a later native move");
        maintenance_test::observer.store(nullptr);
        if (error == ERROR_SHARING_VIOLATION) {
            const auto stats = engine->Stats();
            const auto* state = std::get_if<EngineStats>(&stats);
            Require(state && state->maintenance_failures > 0 &&
                        state->last_maintenance_system_error == error,
                    "successful retry retains evidence of the earlier failure");
        }
        RequirePublished(fixture, 4, 2);
        check_values();
        Require(!AsError(engine->Close()), "merged index closes");
        engine = OpenFixture(fixture, Options());
        if (!engine) return;
        check_values();
        const auto next = engine->Upsert(base, FarVector(fixture, 4), WriteOptions{});
        const auto* receipt = std::get_if<WriteReceipt>(&next);
        Require(receipt && receipt->sequence == 4, "recovery can continue writing");
        Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
                "recovery can continue checkpointing");
        std::printf("merge rename injected Win32 error=%d\n", error);
    }
}

void TestCompactionMergesSmallestPair() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("compaction-smallest-pair");
    auto engine = OpenFixture(fixture, Options());
    if (!engine) return;

    constexpr VectorId first_id = 941000;
    VectorId id = first_id;
    for (const auto rows : {4u, 12u, 4u}) {
        for (std::uint32_t row = 0; row < rows; ++row, ++id)
            Require(std::holds_alternative<WriteReceipt>(
                        engine->Insert(id, FarVector(fixture, static_cast<std::uint32_t>(id - first_id)),
                                       WriteOptions{})),
                    "fixture confirms its write");
        Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
                "fixture publishes one increment");
    }
    Require(!AsError(engine->Close()), "fixture closes before compaction");

    auto options = PolicyOptions(8, 3, false, 0);
    options.preserve_base_on_merge = true;
    engine = OpenFixture(fixture, options);
    if (!engine) return;
    Require(WaitFor([&] {
                const auto stats = engine->Stats();
                const auto* value = std::get_if<EngineStats>(&stats);
                return value && value->compactions_completed == 1;
            }, 5s),
            "background compaction frees a slot");
    const auto state = engine->Stats();
    const auto* stats = std::get_if<EngineStats>(&state);
    Require(stats && stats->last_merge_input_rows == 8 && stats->active_disk_segments == 3,
            "compaction combines both four-row segments and preserves the base and larger run");
    Require(!AsError(engine->Close()), "compacted index closes");
    engine = OpenFixture(fixture, Options());
    if (!engine) return;
    for (auto written = first_id; written < id; ++written) {
        const auto read = engine->Get(written);
        const auto* stored = std::get_if<StoredVector>(&read);
        Require(stored && stored->version == written - first_id + 1,
                "each confirmed version survives the partial merge and restart");
    }
}

void TestCheckpointPublishesWithoutChangingAnswers() {
    auto fixture = Prepare("publish");
    auto engine = OpenFixture(fixture, Options());
    if (!engine) return;

    const std::vector<float> query = VectorFor(fixture, 7);
    const auto before = QueryIds(*engine, query, 5);

    const auto distant = FarVector(fixture, 0);
    const auto write = engine->Insert(910001, distant, WriteOptions{});
    Require(std::holds_alternative<WriteReceipt>(write), "checkpoint fixture write");
    const auto published = std::get<WriteReceipt>(write).sequence;

    const auto receipt = engine->Checkpoint(std::chrono::milliseconds(5000));
    Require(std::holds_alternative<CheckpointReceipt>(receipt), "checkpoint succeeds");
    if (std::holds_alternative<CheckpointReceipt>(receipt)) {
        const auto& value = std::get<CheckpointReceipt>(receipt);
        Require(value.target_sequence == published, "checkpoint targets the published sequence");
        Require(value.checkpoint_sequence == published,
                "checkpoint publishes the sequence it flushed");
        Require(value.manifest_generation >= 2, "checkpoint advanced the manifest generation");
    }

    const auto stats = engine->Stats();
    if (std::holds_alternative<EngineStats>(stats)) {
        const auto& value = std::get<EngineStats>(stats);
        Require(value.merge_backlog_bytes == 0, "the delta has no unflushed backlog afterwards");
        Require(value.checkpoint_bytes_written > 0, "checkpoint bytes are disclosed");
    }

    const auto after = QueryIds(*engine, query, 5);
    Require(before == after, "a checkpoint does not change the answer to the same query");

    const auto search = engine->Search(query, SearchOptions{});
    if (std::holds_alternative<SearchResult>(search))
        Require(std::get<SearchResult>(search).metrics.delta_records_scanned == 0,
                "checkpointed records are read from the segment, not rescanned");

    const auto stored = engine->Get(910001);
    Require(std::holds_alternative<StoredVector>(stored),
            "a checkpointed write stays readable");
    if (std::holds_alternative<StoredVector>(stored))
        Require(std::get<StoredVector>(stored).version == published,
                "the checkpointed version is the one that was written");
    Require(!AsError(engine->Close()), "the checkpointed engine closes");
    const auto after_close = engine->Checkpoint(std::chrono::milliseconds(5000));
    const auto* error = std::get_if<Error>(&after_close);
    Require(error && error->code == ErrorCode::closed,
            "checkpoint after close refuses before touching the file registry");
}

class HashTrace {
public:
    HashTrace() : previous_(active_), previous_hook_(digest_test::on_hash) {
        active_ = this;
        digest_test::on_hash = &Observe;
    }
    ~HashTrace() {
        digest_test::on_hash = previous_hook_;
        active_ = previous_;
    }

    HashTrace(const HashTrace&) = delete;
    HashTrace& operator=(const HashTrace&) = delete;

    auto Count(const std::filesystem::path& path) const {
        return std::count(paths_.begin(), paths_.end(), path.lexically_normal());
    }

private:
    static void Observe(const std::filesystem::path& path) {
        active_->paths_.push_back(path.lexically_normal());
    }

    static inline thread_local HashTrace* active_ = nullptr;
    HashTrace* previous_;
    decltype(digest_test::on_hash) previous_hook_;
    std::vector<std::filesystem::path> paths_;
};

std::vector<std::filesystem::path> ActiveSegmentPaths(const Fixture& fixture) {
    std::vector<std::filesystem::path> paths;
    for (const auto& item : std::filesystem::directory_iterator(fixture.index / "segments"))
        if (item.is_directory()) paths.push_back(item.path());
    return paths;
}

void RequireSegmentHashes(const HashTrace& trace, const std::filesystem::path& path,
                          bool verified) {
    const auto count = verified ? 1 : 0;
    Require(trace.Count(path / "segment.json") == count &&
                trace.Count(path / "graph.bin") == count &&
                trace.Count(path / "versions.bin") == count,
            verified ? "segment metadata, graph and versions are hashed once" :
                       "retained segment metadata, graph and versions are not hashed");
}

void RequireCheckpointedVersion(Engine& engine, VectorId id, Sequence sequence,
                                const std::vector<float>& values) {
    const auto found = engine.Get(id);
    const auto* stored = std::get_if<StoredVector>(&found);
    Require(stored && stored->version == sequence && stored->values == values,
            "Get returns the latest checkpointed version and values");
    SearchOptions options;
    options.k = 1;
    const auto searched = engine.Search(values, options);
    const auto* result = std::get_if<SearchResult>(&searched);
    Require(result && result->snapshot_sequence == sequence && result->neighbors.size() == 1 &&
                result->neighbors.front().id == id && result->neighbors.front().version == sequence &&
                result->neighbors.front().squared_distance == 0.0 &&
                result->metrics.delta_records_scanned == 0,
            "Search returns the latest checkpointed version from the immutable segments");
}

void TestCheckpointReusesVerifiedSegments() {
    using namespace std::chrono_literals;
    for (const bool preserve : {false, true}) {
        auto fixture = Prepare(preserve ? "reuse-preserve-base" : "reuse-default", 48);
        auto options = Options();
        options.preserve_base_on_merge = preserve;
        auto engine = OpenFixture(fixture, options);
        if (!engine) return;
        constexpr VectorId id = 910002;
        const auto initial = engine->Insert(id, FarVector(fixture, 0), WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(initial), "first delta write succeeds");
        const auto first = engine->Checkpoint(5s);
        Require(std::holds_alternative<CheckpointReceipt>(first), "first checkpoint succeeds");
        const auto retained = ActiveSegmentPaths(fixture);
        Require(retained.size() == 2, "base and first delta are active");

        const auto values = FarVector(fixture, 1);
        const auto updated = engine->Upsert(id, values, WriteOptions{});
        const auto* write = std::get_if<WriteReceipt>(&updated);
        Require(write && write->sequence == 2, "the update has a new version");
        if (!write) return;

        std::vector<std::filesystem::path> active;
        {
            HashTrace trace;
            const auto checkpoint = engine->Checkpoint(5s);
            const auto* receipt = std::get_if<CheckpointReceipt>(&checkpoint);
            Require(receipt && receipt->checkpoint_sequence == write->sequence &&
                        receipt->manifest_generation == 3,
                    "the next checkpoint publishes the update");
            for (const auto& path : retained) RequireSegmentHashes(trace, path, false);
            active = ActiveSegmentPaths(fixture);
            Require(active.size() == 3, "the second checkpoint adds exactly one segment");
            std::size_t new_segments = 0;
            for (const auto& path : active) {
                if (std::find(retained.begin(), retained.end(), path) == retained.end()) {
                    RequireSegmentHashes(trace, path, true);
                    ++new_segments;
                }
            }
            Require(new_segments == 1, "only one segment was introduced by the checkpoint");
        }
        RequireCheckpointedVersion(*engine, id, write->sequence, values);
        const auto base = engine->Get(fixture.identifiers[0]);
        const auto* base_vector = std::get_if<StoredVector>(&base);
        Require(base_vector && base_vector->values == VectorFor(fixture, 0),
                "the retained base can still serve point reads");
        Require(!AsError(engine->Close()), "the engine closes before a fresh open");
        {
            HashTrace trace;
            engine = OpenFixture(fixture, options);
            for (const auto& path : active) RequireSegmentHashes(trace, path, true);
        }
        if (engine) RequireCheckpointedVersion(*engine, id, write->sequence, values);
    }
}

void TestSegmentReuseRequiresIdentityAndFingerprints() {
    auto fixture = Prepare("reuse-mismatch", 48);
    auto created = CreateResourceGovernor(Options().memory);
    const auto* governor = std::get_if<std::shared_ptr<ResourceGovernor>>(&created);
    Require(governor != nullptr, "reader fixture has a resource governor");
    if (!governor) return;
    SynchronousStorageOptions storage;
    storage.direct_reads = false;
    auto made_registry = CreateSynchronousFileRegistry(*governor, storage);
    auto made_backend = CreateSynchronousReadBackend(*governor, storage);
    Require(!std::holds_alternative<Error>(made_registry) &&
                !std::holds_alternative<Error>(made_backend), "reader fixture has native storage");
    if (std::holds_alternative<Error>(made_registry) || std::holds_alternative<Error>(made_backend))
        return;
    std::shared_ptr<FileRegistry> registry = std::get<std::unique_ptr<FileRegistry>>(
        std::move(made_registry));
    std::shared_ptr<SynchronousReadBackend> backend =
        std::get<std::unique_ptr<SynchronousReadBackend>>(std::move(made_backend));
    auto made_reader = CreateSynchronousBlockReader(*governor, backend);
    Require(!std::holds_alternative<Error>(made_reader), "reader fixture has a block reader");
    if (std::holds_alternative<Error>(made_reader)) return;
    std::shared_ptr<BlockReader> reader = std::get<std::unique_ptr<BlockReader>>(
        std::move(made_reader));
    auto opened = OpenIndexDirectory(fixture.index, reader, registry, 4096);
    const auto* original = std::get_if<OpenedIndex>(&opened);
    Require(original != nullptr, "first open verifies the original segment");
    if (!original) return;
    const PriorGeneration previous{original->manifest, *original->adapter};
    const auto path = fixture.index / "segments" / FormatUuid(original->manifest.segments[0].uuid);
    const std::atomic<bool> stopping{false};
    const MaintenanceCancellation cancellation{(MaintenanceCancellation::Clock::time_point::max)(),
                                               stopping};
    Generation generation = original->manifest.generation;
    for (const auto change : {"id", "content", "metadata", "retired"}) {
        Manifest next = original->manifest;
        next.generation = ++generation;
        auto& entry = next.segments[0];
        const std::string_view field(change);
        if (field == "id") ++entry.id;
        if (field == "content") entry.content_sha256[0] ^= std::byte{1};
        if (field == "metadata") entry.metadata.sha256[0] ^= std::byte{1};
        if (field == "retired") {
            const auto* access = dynamic_cast<const VectorAccess*>(original->adapter.get());
            const auto files = access ? access->SegmentFiles(entry.id) : std::vector<FileId>{};
            Require(files.size() == 2, "the original adapter holds two file leases");
            if (files.size() != 2) return;
            const auto retired = registry->Retire(files.front());
            Require(!AsError(retired), "the original graph lease is retired");
            if (AsError(retired)) return;
        }
        const auto published = PublishManifest(fixture.index, next, cancellation);
        Require(std::holds_alternative<PublishedManifest>(published), "modified manifest publishes");
        if (std::holds_alternative<Error>(published)) return;

        HashTrace trace;
        auto reopened = OpenIndexDirectory(fixture.index, reader, registry, 4096, 64, &previous);
        if (field == "id") {
            RequireSegmentHashes(trace, path, true);
            const auto* index = std::get_if<OpenedIndex>(&reopened);
            const auto* access = index ?
                dynamic_cast<const VectorAccess*>(index->adapter.get()) : nullptr;
            Require(access && access->SegmentFiles(entry.id).size() == 2,
                    "the verified segment uses its new ID");
        } else {
            const auto* rejected = std::get_if<Error>(&reopened);
            const auto expected = field == "retired" ? ErrorCode::closed : ErrorCode::corruption;
            Require(rejected && rejected->code == expected, "full validation rejects the segment");
            Require(trace.Count(path / "segment.json") == 1,
                    "the incompatible segment's metadata is checked");
            if (field == "content")
                Require(trace.Count(path / "graph.bin") == 1,
                        "the changed graph fingerprint is checked");
        }
    }
}

void TestCheckpointHidesUnrecalledReplacement() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("hidden-version");
    auto engine = OpenFixture(fixture, Options());
    if (!engine) return;

    const auto id = fixture.identifiers[7];
    const auto query = VectorFor(fixture, 7);
    SearchOptions search;
    search.k = 4;
    search.candidate_limit = 16;
    const auto initial = engine->Search(query, search);
    const auto* baseline = std::get_if<SearchResult>(&initial);
    Require(baseline && !baseline->neighbors.empty() && baseline->neighbors.front().id == id,
            "original row is the nearest neighbor");

    const auto replacement = FarVector(fixture, 0);
    const auto updated = engine->Upsert(id, replacement, WriteOptions{});
    const auto* receipt = std::get_if<WriteReceipt>(&updated);
    Require(receipt != nullptr, "replacement is confirmed");
    if (!receipt) return;
    for (VectorId offset = 0; offset < 24; ++offset) {
        const auto inserted = engine->Insert(930000 + offset, query, WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(inserted), "nearby rows are inserted");
    }

    const auto check_visibility = [&](const char* message) {
        const auto found = engine->Search(query, search);
        const auto* result = std::get_if<SearchResult>(&found);
        Require(result && result->neighbors.size() == search.k &&
                    std::none_of(result->neighbors.begin(), result->neighbors.end(),
                                 [id](const Neighbor& neighbor) { return neighbor.id == id; }),
                message);
        const auto stored = engine->Get(id);
        const auto* latest = std::get_if<StoredVector>(&stored);
        Require(latest && latest->version == receipt->sequence && latest->values == replacement,
                "Get returns the confirmed replacement");
    };
    check_visibility("active delta hides the original row");
    Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
            "replacement and nearby rows checkpoint together");
    Require(SegmentDirectories(fixture) == 2, "original and replacement are in separate segments");
    check_visibility("unrecalled checkpointed replacement hides the original row");
    Require(!AsError(engine->Close()), "replacement fixture closes");
    engine.reset();
    engine = OpenFixture(fixture, Options());
    if (engine) check_visibility("reopening preserves the replacement's visibility");
}

void TestRestartAfterCheckpointDoesNotReplay() {
    auto fixture = Prepare("restart");
    EngineStats before{};
    {
        auto engine = OpenFixture(fixture, Options());
        if (!engine) return;
        for (std::uint32_t index = 0; index < 6; ++index) {
            const auto write = engine->Insert(920000 + index, FarVector(fixture, index),
                                              WriteOptions{});
            Require(std::holds_alternative<WriteReceipt>(write), "restart fixture write");
        }
        const auto receipt = engine->Checkpoint(std::chrono::milliseconds(5000));
        Require(std::holds_alternative<CheckpointReceipt>(receipt), "restart fixture checkpoint");
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats)) before = std::get<EngineStats>(stats);
        static_cast<void>(engine->Close());
    }

    // The records are in a segment now, so the WAL has nothing left to replay.
    // The writer keeps one empty file open at the new epoch; that is expected.
    Require(WalFiles(fixture).size() <= 1, "checkpoint reclaims the WAL epoch it closed");

    {
        auto engine = OpenFixture(fixture, Options());
        if (!engine) return;
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats)) {
            const auto& value = std::get<EngineStats>(stats);
            Require(value.published_sequence == before.published_sequence,
                    "restart keeps the published sequence");
            Require(value.checkpoint_sequence == before.published_sequence,
                    "restart sees the checkpoint the segment represents");
            Require(value.live_vectors == before.live_vectors, "restart keeps the live count");
        }
        for (std::uint32_t index = 0; index < 6; ++index) {
            const auto stored = engine->Get(920000 + index);
            Require(std::holds_alternative<StoredVector>(stored),
                    "checkpointed writes survive a restart without replay");
        }
        const auto next = engine->Insert(920100, FarVector(fixture, 9), WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(next), "writes continue after a checkpoint");
        if (std::holds_alternative<WriteReceipt>(next))
            Require(std::get<WriteReceipt>(next).sequence == before.published_sequence + 1,
                    "the sequence continues from the checkpoint instead of restarting");
        static_cast<void>(engine->Close());
    }
}

void TestFullDeltaBelowTrigger() {
    auto fixture = Prepare("small-capacity");
    auto options = Options(2 * DeltaRecordBytes(fixture.dimension), true);
    options.maintenance_settle_flush = false;
    options.resources.min_free_disk_bytes = 0;
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;
    const auto values = FarVector(fixture, 0);
    for (int i = 0; i < 2; ++i)
        Require(std::holds_alternative<WriteReceipt>(engine->Upsert(930000, values, {})),
                "fill the two-slot delta below the configured trigger");
    Require(WaitFor([&] {
        return std::get<EngineStats>(engine->Stats()).checkpoint_sequence == 2;
    }, std::chrono::seconds(5)), "full delta still triggers background maintenance");
    Require(std::holds_alternative<WriteReceipt>(engine->Upsert(930000, values, {})),
            "write resumes after a capacity-triggered checkpoint");
}

void TestMergesKeepSegmentsBounded() {
    auto fixture = Prepare("merge");
    const EngineOptions options = Options(8u << 20, true);
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;

    // Each round waits for the background flush to cover it, so the segment
    // budget is actually exceeded instead of one late flush swallowing the lot.
    for (std::uint32_t round = 0; round < 8; ++round) {
        for (std::uint32_t index = 0; index < 10; ++index) {
            const auto write = engine->Insert(930000 + round * 10 + index,
                                              FarVector(fixture, round * 10 + index),
                                              WriteOptions{});
            Require(std::holds_alternative<WriteReceipt>(write), "merge fixture write");
        }
        const Sequence expected = (round + 1) * 10;
        const bool flushed = WaitFor(
            [&] {
                const auto stats = engine->Stats();
                return std::holds_alternative<EngineStats>(stats) &&
                       std::get<EngineStats>(stats).checkpoint_sequence >= expected;
            },
            std::chrono::seconds(20));
        Require(flushed, "the background flush keeps up with the write rounds");
    }

    const bool merged = WaitFor(
        [&] {
            const auto stats = engine->Stats();
            return std::holds_alternative<EngineStats>(stats) &&
                   std::get<EngineStats>(stats).merge_bytes_written > 0;
        },
        std::chrono::seconds(30));
    Require(merged, "a merge actually wrote a segment");

    const bool bounded = WaitFor(
        [&] { return SegmentDirectories(fixture) <= 3; }, std::chrono::seconds(30));
    Require(bounded, "background merges keep the segment count within the budget");

    const auto stats = engine->Stats();
    if (std::holds_alternative<EngineStats>(stats)) {
        const auto& value = std::get<EngineStats>(stats);
        Require(value.merge_backlog_bytes == 0, "the backlog is drained once merging keeps up");
        Require(value.published_sequence == 80, "every acknowledged write kept its sequence");
        Require(value.live_vectors == fixture.count + 80, "the live count survives the merges");
    }

    // Nothing may be lost to a merge: every ID is still readable.
    std::uint32_t readable = 0;
    for (std::uint32_t index = 0; index < 80; ++index) {
        if (std::holds_alternative<StoredVector>(engine->Get(930000 + index))) ++readable;
    }
    Require(readable == 80, "every write survives repeated merges");
    static_cast<void>(engine->Close());
}

void TestQueryResultsSurviveMerge() {
    auto fixture = Prepare("queries");
    const EngineOptions options = Options(8u << 20, false);
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;

    std::vector<std::vector<float>> queries;
    for (std::uint32_t index = 0; index < 6; ++index)
        queries.push_back(VectorFor(fixture, index * 37 + 5));

    std::vector<std::vector<VectorId>> before;
    for (const auto& query : queries) before.push_back(QueryIds(*engine, query, 10));
    Require(!before.empty() && !before.front().empty(), "the fixture answers before a merge");

    for (std::uint32_t round = 0; round < 4; ++round) {
        for (std::uint32_t index = 0; index < 8; ++index) {
            static_cast<void>(engine->Insert(940000 + round * 8 + index,
                                             FarVector(fixture, round * 8 + index),
                                             WriteOptions{}));
        }
        const auto receipt = engine->Checkpoint(std::chrono::milliseconds(5000));
        Require(std::holds_alternative<CheckpointReceipt>(receipt), "query fixture checkpoint");
    }

    // The queries sit in the base clusters, so their answers must not move just
    // because the writes were merged into new segments.
    for (std::size_t index = 0; index < queries.size(); ++index) {
        const auto after = QueryIds(*engine, queries[index], 10);
        Require(after == before[index],
                "a merge does not change the answer to the same query");
    }
    static_cast<void>(engine->Close());
}

void TestBackgroundMaintenanceFlushesWithoutACall() {
    auto fixture = Prepare("background");
    const EngineOptions options = Options(8u << 20, true);
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;

    for (std::uint32_t index = 0; index < 24; ++index) {
        const auto write = engine->Insert(950000 + index, FarVector(fixture, index),
                                          WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(write), "background fixture write");
    }

    const bool flushed = WaitFor(
        [&] {
            const auto stats = engine->Stats();
            return std::holds_alternative<EngineStats>(stats) &&
                   std::get<EngineStats>(stats).checkpoint_sequence >= 24;
        },
        std::chrono::seconds(30));
    Require(flushed, "background maintenance flushes the delta without an explicit checkpoint");

    const auto stats = engine->Stats();
    if (std::holds_alternative<EngineStats>(stats)) {
        const auto& value = std::get<EngineStats>(stats);
        Require(value.merge_backlog_bytes == 0, "the background flush drains the backlog");
        Require(value.live_vectors == fixture.count + 24, "the live count survives the flush");
    }
    static_cast<void>(engine->Close());
}

// A merge rewrites the whole index, so the one thing it must never do is lose a
// row. Restarting after a merge exercises the published manifest as the only
// record of what the merged segment contains.
void TestMergeSurvivesRestart() {
    auto fixture = Prepare("merge-restart");
    EngineStats closed_stats{};
    std::uint32_t closed_directories = 0;
    {
        // A budget of one segment forces a merge after every flush, which is
        // the point of this case: the merge has to happen before the restart.
        auto engine = OpenFixture(fixture, PolicyOptions(8, 1, true, 0));
        if (!engine) return;
        for (std::uint32_t index = 0; index < 24; ++index) {
            const auto write = engine->Insert(960000 + index, FarVector(fixture, index),
                                              WriteOptions{});
            Require(std::holds_alternative<WriteReceipt>(write), "merge-restart fixture write");
        }
        const bool merged = WaitFor(
            [&] {
                const auto stats = engine->Stats();
                return std::holds_alternative<EngineStats>(stats) &&
                       std::get<EngineStats>(stats).merge_bytes_written > 0;
            },
            std::chrono::seconds(30));
        Require(merged, "the merge runs before the restart");
        const bool quiet = WaitFor(
            [&] {
                const auto stats = engine->Stats();
                return std::holds_alternative<EngineStats>(stats) &&
                       std::get<EngineStats>(stats).merge_backlog_bytes == 0;
            },
            std::chrono::seconds(30));
        Require(quiet, "the merge leaves nothing unflushed");
        // Reclamation is part of the same publish: the merged segment replaces
        // the base and every flushed delta, so exactly one directory may remain.
        const bool reclaimed = WaitFor(
            [&] { return SegmentDirectories(fixture) == 1; }, std::chrono::seconds(30));
        Require(reclaimed, "a merge reclaims every superseded segment directory");
        std::error_code scan_error;
        for (const auto& entry : std::filesystem::directory_iterator(fixture.index, scan_error)) {
            if (scan_error) break;
            const auto name = entry.path().filename().string();
            if (name.find("checkpoint-") == 0 || name.find("merge-") == 0)
                Require(false, "no staging directory is left behind");
        }
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats)) closed_stats = std::get<EngineStats>(stats);
        closed_directories = SegmentDirectories(fixture);
        static_cast<void>(engine->Close());
    }
    Require(closed_directories == 1, "the closed index still holds one segment directory");

    {
        auto engine = OpenFixture(fixture, Options(8u << 20, false));
        if (!engine) return;
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats)) {
            const auto& value = std::get<EngineStats>(stats);
            Require(value.published_sequence == 24, "restart keeps the merged sequence");
            Require(value.checkpoint_sequence == 24, "restart sees the merged segment's coverage");
            Require(value.live_vectors == fixture.count + 24, "restart keeps the merged live count");
            Require(value.live_vectors == closed_stats.live_vectors,
                    "the restart agrees with the engine that merged");
        }
        std::uint32_t readable = 0;
        for (std::uint32_t index = 0; index < 24; ++index)
            if (std::holds_alternative<StoredVector>(engine->Get(960000 + index))) ++readable;
        Require(readable == 24, "every row a merge rewrote is readable after a restart");
        // The base rows are the ones a merge could silently drop.
        std::uint32_t base_readable = 0;
        for (std::uint32_t index = 0; index < 40; ++index)
            if (std::holds_alternative<StoredVector>(engine->Get(fixture.identifiers[index])))
                ++base_readable;
        Require(base_readable == 40, "the merged segment keeps the rows it inherited");
        const auto next = engine->Insert(960100, FarVector(fixture, 30), WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(next),
                "writes continue after a merge and a restart");
        if (std::holds_alternative<WriteReceipt>(next))
            Require(std::get<WriteReceipt>(next).sequence == 25,
                    "the sequence continues from the merged checkpoint");
        static_cast<void>(engine->Close());
    }
}

void TestMaintenanceRejectsInsufficientResources() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("maintenance-budgets");
    auto options = Options(8u << 20, true);
    options.maintenance_interval = 1h;
    options.resources.background_workspace_bytes = 1;
    options.resources.min_free_disk_bytes = 0;
    const auto check_failure = [&](const EngineOptions& constrained, const char* reason) {
        auto engine = OpenFixture(fixture, constrained);
        if (!engine) return;
        const auto stats = std::get<EngineStats>(engine->Stats());
        if (stats.published_sequence == 0) {
            Require(std::holds_alternative<WriteReceipt>(
                        engine->Insert(970000, FarVector(fixture, 0), WriteOptions{})),
                    "maintenance budget fixture confirms a write");
        }
        const auto checkpoint = engine->Checkpoint(5s);
        const auto* error = std::get_if<Error>(&checkpoint);
        Require(error && error->code == ErrorCode::resource_exhausted &&
                    error->message.find(reason) != std::string::npos,
                "checkpoint reports the limiting resource");
        const auto after = std::get<EngineStats>(engine->Stats());
        Require(after.published_sequence == 1 && after.checkpoint_sequence == 0 &&
                    after.maintenance_failures == 1 && after.maintenance_workspace_peak_bytes == 0,
                "rejected staging preserves the WAL tail and exposes the failure");
        static_cast<void>(engine->Close());
    };
    check_failure(options, "workspace");
    options = Options();
    const auto total_disk = std::filesystem::space(fixture.index).capacity;
    options.resources.min_free_disk_bytes = total_disk;
    check_failure(options, "staging disk");
    options.resources.min_free_disk_bytes = 0;
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;
    Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
            "reopening with sufficient resources checkpoints the confirmed write");
    const auto after = std::get<EngineStats>(engine->Stats());
    Require(after.checkpoint_sequence == 1 && after.merge_backlog_bytes == 0 &&
                after.maintenance_workspace_peak_bytes >= (2u << 20),
            "checkpoint exposes the workspace reservation and drains the tail");
    static_cast<void>(engine->Close());
}

void TestMaintenanceBudgetModes() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("rebuild-mode", 32);
    auto options = Options(8u << 20, true);
    // The build's fixed reservation alone exceeds query workspace.
    constexpr std::uint64_t query_workspace = 1u << 20;
    options.memory.reserve_bytes += options.memory.workspace_bytes - query_workspace;
    options.memory.workspace_bytes = query_workspace;
    options.resources.background_workspace_bytes = 3u << 20;
    options.resources.min_free_disk_bytes = 0;
    options.maintenance_settle_flush = false;
    options.maintenance_interval = 1h;
    const auto values = FarVector(fixture, 0);
    constexpr VectorId id = 970100;

    std::unique_ptr<Engine> checkpoint_engine;
    {
        auto pinned = options;
        // Delta slots take a permanent reservation even before checkpoint.
        pinned.rebuild_memory->reserve_bytes += pinned.rebuild_memory->delta_bytes;
        pinned.rebuild_memory->delta_bytes = 0;
        auto engine = OpenFixture(fixture, pinned);
        if (!engine) return;
        Require(std::holds_alternative<WriteReceipt>(engine->Insert(id, values, WriteOptions{})),
                "record a write before trying to switch with live delta slots");
        const auto checkpoint = engine->Checkpoint(5s);
        const auto* error = std::get_if<Error>(&checkpoint);
        Require(error && error->code == ErrorCode::resource_exhausted &&
                    error->message.find("Live reservations") != std::string::npos,
                "live delta cannot be dropped to enter rebuild");
        const auto stats = std::get<EngineStats>(engine->Stats());
        Require(!stats.rebuild_budget_active && stats.maintenance_workspace_peak_bytes == 0 &&
                    stats.checkpoint_sequence == 0 && WalFiles(fixture).size() == 1 &&
                    SegmentDirectories(fixture) == 1,
                "rejected mode switch leaves the WAL and published segment in place");
        for (const auto& entry : std::filesystem::directory_iterator(fixture.index))
            Require(!entry.path().filename().native().starts_with(L"checkpoint-"),
                    "rejected mode switch created no staging directory");
    }

    {
        checkpoint_engine = OpenFixture(fixture, options);
        const auto& engine = checkpoint_engine;
        if (!engine) return;
        const auto obstructed = fixture.index / "manifests/manifest-2.json.tmp";
        Require(std::filesystem::create_directory(obstructed), "obstruct checkpoint publication");
        const auto failed = engine->Checkpoint(5s);
        const auto* error = std::get_if<Error>(&failed);
        Require(error && error->code == ErrorCode::io_error, "checkpoint reached publication");
        auto stats = std::get<EngineStats>(engine->Stats());
        Require(!stats.rebuild_budget_active && stats.checkpoint_sequence == 0 &&
                    stats.maintenance_workspace_peak_bytes > query_workspace &&
                    stats.maintenance_workspace_peak_bytes <= options.resources.background_workspace_bytes,
                "failed publication released the rebuild reservation");
        Require(std::filesystem::remove(obstructed), "remove checkpoint publication obstruction");
        Require(std::holds_alternative<CheckpointReceipt>(engine->Checkpoint(5s)),
                "manual checkpoint can build again after publication failure");
        stats = std::get<EngineStats>(engine->Stats());
        Require(!stats.rebuild_budget_active && stats.checkpoint_sequence == 1 &&
                    QueryIds(*engine, values, 1) == std::vector<VectorId>{id},
                "manual checkpoint returned to query mode with the expected result");
        Require(std::holds_alternative<Success>(engine->Close()),
                "close releases the index for reopening after maintenance");
    }

    {
        options.maintenance_interval = 10ms;
        options.max_delta_segments = 1;
        auto engine = OpenFixture(fixture, options);
        if (!engine) return;
        Require(WaitFor([&] {
            const auto stats = std::get<EngineStats>(engine->Stats());
            return stats.compactions_completed > 0 && !stats.rebuild_budget_active;
        }, 5s), "automatic compaction publishes and returns to query mode");
        const auto stats = std::get<EngineStats>(engine->Stats());
        Require(stats.maintenance_workspace_peak_bytes > query_workspace &&
                    stats.maintenance_workspace_peak_bytes <= options.resources.background_workspace_bytes &&
                    QueryIds(*engine, values, 1) == std::vector<VectorId>{id},
                "automatic compaction fitted the rebuild cap and preserved the written vector");
    }
    std::error_code cleanup_error;
    std::filesystem::remove_all(fixture.root, cleanup_error);
}

void TestReclamationRetriesAfterSharingViolation() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("reclaim-retry");
    const auto original = std::filesystem::directory_iterator(fixture.index / "segments")->path();
    const auto graph = original / "graph.bin";
    auto engine = OpenFixture(fixture, PolicyOptions(1, 1, true, 0));
    if (!engine) return;
    // A read handle without delete sharing models a file still pinned after adoption.
    const auto held = CreateFileW(graph.c_str(), GENERIC_READ, FILE_SHARE_READ,
                                  nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    Require(held != INVALID_HANDLE_VALUE, "old graph is held open");
    if (held == INVALID_HANDLE_VALUE) return;
    Require(std::holds_alternative<WriteReceipt>(
                engine->Insert(971000, FarVector(fixture, 0), WriteOptions{})),
            "reclamation fixture confirms a write");
    const bool queued = WaitFor([&] {
        const auto stats = std::get<EngineStats>(engine->Stats());
        return stats.merge_bytes_written > 0 && stats.segments_pending_reclamation == 1;
    }, 10s);
    Require(queued, "sharing violation leaves the old segment queued after merge");
    char byte{};
    DWORD read = 0;
    Require(std::filesystem::exists(graph) && ReadFile(held, &byte, 1, &read, nullptr) &&
                read == 1, "the pinned graph remains readable");
    CloseHandle(held);
    Require(WaitFor([&] {
        const auto stats = std::get<EngineStats>(engine->Stats());
        return stats.segments_pending_reclamation == 0 && SegmentDirectories(fixture) == 1;
    }, 10s), "maintenance retries cleanup after the handle is released");
    const auto stats = std::get<EngineStats>(engine->Stats());
    Require(stats.background_reads_submitted > 0 && stats.peak_background_reads == 1,
            "real merge graph reads are admitted as background work");
    static_cast<void>(engine->Close());
}

void TestRestartRediscoversRetiredSegments() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("reclaim-restart");
    const auto original = std::filesystem::directory_iterator(fixture.index / "segments")->path();
    const auto graph = original / "graph.bin";
    auto engine = OpenFixture(fixture, PolicyOptions(1, 1, true, 0));
    if (!engine) return;
    const auto held = CreateFileW(graph.c_str(), GENERIC_READ, FILE_SHARE_READ,
                                  nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    Require(held != INVALID_HANDLE_VALUE, "the superseded graph is held across restart");
    if (held == INVALID_HANDLE_VALUE) return;

    constexpr VectorId id = 971100;
    const auto values = FarVector(fixture, 0);
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(id, values, {})),
            "the restart fixture confirms a write");
    Require(WaitFor([&] {
        const auto stats = std::get<EngineStats>(engine->Stats());
        return stats.merge_bytes_written > 0 && stats.segments_pending_reclamation == 1;
    }, 10s), "the published merge leaves its held predecessor on disk");
    Require(!AsError(engine->Close()), "the first instance closes");
    engine.reset();

    const auto staged = fixture.index / ("checkpoint-" + FormatUuid(NewInstanceId()));
    const auto unknown = fixture.index / ("merge-" + FormatUuid(NewInstanceId()));
    std::filesystem::create_directory(staged);
    std::filesystem::create_directory(unknown);
    std::ofstream(staged / "graph.bin").put('x');
    std::ofstream(unknown / "graph.bin").put('x');
    std::ofstream(unknown / "keep.txt").put('x');
    engine = OpenFixture(fixture, PolicyOptions(1, 1, true, 0));
    const bool still_held = std::filesystem::exists(graph);
    CloseHandle(held);
    if (!engine) return;

    Require(still_held && !std::filesystem::exists(staged),
            "startup preserves the held graph and removes the abandoned staging directory");
    Require(std::filesystem::exists(unknown / "graph.bin") &&
                std::filesystem::exists(unknown / "keep.txt"),
            "startup preserves a directory with unknown contents");
    Require(WaitFor([&] { return !std::filesystem::exists(original); }, 10s),
            "maintenance retries the rediscovered segment once the handle is released");
    const auto read = engine->Get(id);
    const auto* stored = std::get_if<StoredVector>(&read);
    Require(stored && stored->version == 1 && stored->values == values &&
                SegmentDirectories(fixture) == 1,
            "the live merged segment remains readable and is the sole published directory");
    static_cast<void>(engine->Close());
}

void TestDiskSegmentBudgetIncludesRetiredFiles() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("segment-budget");
    const auto original = std::filesystem::directory_iterator(fixture.index / "segments")->path();
    auto options = PolicyOptions(1, kMaxManifestSegments, true, 0);
    options.resources.max_disk_segments = 3;
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;
    const auto held = CreateFileW((original / "graph.bin").c_str(), GENERIC_READ, FILE_SHARE_READ,
                                  nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    Require(held != INVALID_HANDLE_VALUE, "a segment can remain pinned after a budget-driven merge");
    if (held == INVALID_HANDLE_VALUE) return;

    constexpr VectorId first = 971200;
    const auto values = FarVector(fixture, 0);
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(first, values, {})),
            "the first write fills the checkpoint slot");
    const bool retired = WaitFor([&] {
        const auto stats = std::get<EngineStats>(engine->Stats());
        return stats.merge_bytes_written > 0 && stats.segments_pending_reclamation == 1;
    }, 10s);
    Require(retired, "maintenance uses the reserved slot to merge before admitting another segment");
    Require(std::holds_alternative<WriteReceipt>(engine->Insert(first + 1, values, {})),
            "WAL still accepts a write while old disk space is pinned");
    const auto checkpoint = engine->Checkpoint(5s);
    const auto* error = std::get_if<Error>(&checkpoint);
    Require(error && error->code == ErrorCode::resource_exhausted &&
                SegmentDirectories(fixture) == 2,
            "a pinned retired segment counts against staging capacity");
    Require(std::get<EngineStats>(engine->Stats()).checkpoint_sequence == 1,
            "the rejected checkpoint keeps the durable tail");
    CloseHandle(held);

    Require(WaitFor([&] {
        const auto stats = std::get<EngineStats>(engine->Stats());
        return stats.checkpoint_sequence == 2 && stats.segments_pending_reclamation == 0 &&
               SegmentDirectories(fixture) <= 3;
    }, 10s), "cleanup frees the slot and maintenance checkpoints the WAL tail");
    Require(std::holds_alternative<StoredVector>(engine->Get(first + 1)),
            "the acknowledged tail remains readable");
    static_cast<void>(engine->Close());
}

// A generation switch replaces the adapter under readers. Queries running while
// maintenance publishes must never fail and never see a different answer.
// A merge rebuilds the graph from the merged rows. The rebuilt graph has to be
// navigable exactly like the one it replaces: a query that answered the exact
// top-10 before the merge must still answer it after, or the merge silently
// starts returning neighbours from the wrong cluster.
void TestCheckpointDoesNotReturnStaleVersions() {
    // A checkpoint moves an upsert out of the delta into a small segment. If the
    // moved vector is far from its old position, the incremental segment's copy
    // is pruned by the per-segment candidate window and the stale base row wins
    // on distance alone. The answer must follow the newest version instead.
    auto fixture = Prepare("stale-version", 2048, 16, 16);
    EngineOptions options = PolicyOptions(4, 2, true, 0);
    options.io_backend = IoBackend::windows_iocp;
    auto engine = OpenFixture(fixture, options);
    if (!engine) return;

    std::vector<std::vector<float>> state;
    std::vector<VectorId> ids;
    std::vector<Sequence> versions;
    for (std::uint32_t index = 0; index < fixture.count; ++index) {
        state.push_back(VectorFor(fixture, index));
        ids.push_back(fixture.identifiers[index]);
        versions.push_back(0);
    }
    const auto exact = [&](const std::vector<float>& query) {
        std::vector<std::pair<double, VectorId>> scored;
        scored.reserve(state.size());
        for (std::size_t row = 0; row < state.size(); ++row)
            scored.emplace_back(
                SquaredL2(query.data(), state[row].data(), fixture.dimension), ids[row]);
        std::sort(scored.begin(), scored.end(),
                  [](const std::pair<double, VectorId>& left,
                     const std::pair<double, VectorId>& right) {
                      if (left.first != right.first) return left.first < right.first;
                      return left.second < right.second;
                  });
        std::vector<VectorId> top;
        for (std::size_t row = 0; row < 10 && row < scored.size(); ++row)
            top.push_back(scored[row].second);
        return top;
    };

    // Move a whole band of vectors to a distant cluster. Their old positions are
    // exactly where the queries look, so a stale answer is easy to spot.
    const std::uint32_t moved_rows = 24;
    for (std::uint32_t index = 0; index < moved_rows; ++index) {
        const std::uint32_t row = index * 7 + 3;
        std::vector<float> moved = VectorFor(fixture, fixture.count - 1 - row);
        for (auto& value : moved) value = static_cast<float>(value * 3.0 + 12.0);
        const auto receipt = engine->Upsert(fixture.identifiers[row], moved, WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(receipt), "stale fixture upsert");
        state[row] = moved;
        versions[row] = std::get<WriteReceipt>(receipt).sequence;
    }

    const auto checkpoint = engine->Checkpoint(std::chrono::milliseconds(5000));
    if (const auto* error = std::get_if<Error>(&checkpoint)) {
        std::fprintf(stderr, "  checkpoint failed: %s\n", error->message.c_str());
        Require(false, "the checkpoint publishes the moved vectors");
        return;
    }

    std::uint32_t exact_rows = 0;
    std::uint32_t stale_rows = 0;
    for (std::uint32_t index = 0; index < 24; ++index) {
        const std::vector<float> query = VectorFor(fixture, index * 53 + 11);
        const auto expected = exact(query);
        SearchOptions search;
        search.k = 10;
        search.candidate_limit = 128;
        const auto found = engine->Search(query, search);
        const auto* answer = std::get_if<SearchResult>(&found);
        Require(answer != nullptr, "the checkpointed index answers the query");
        if (answer == nullptr) continue;
        std::size_t matched = 0;
        for (const auto& neighbour : answer->neighbors) {
            if (std::find(expected.begin(), expected.end(), neighbour.id) != expected.end())
                ++matched;
            const auto row = std::find(ids.begin(), ids.end(), neighbour.id);
            if (row == ids.end()) continue;
            const auto slot = static_cast<std::size_t>(row - ids.begin());
            if (versions[slot] != 0 && neighbour.version != versions[slot]) ++stale_rows;
        }
        if (matched == expected.size()) ++exact_rows;
    }
    if (stale_rows != 0)
        std::fprintf(stderr, "  %u neighbours reported an older version than the live write\n",
                     stale_rows);
    Require(stale_rows == 0, "a checkpointed upsert is never reported with its old version");
    Require(exact_rows == 24, "the exact top-10 after a checkpoint follows the moved vectors");
    static_cast<void>(engine->Close());
}

void TestQueriesStayExactAfterMerge() {
    auto fixture = Prepare("merge-exact", 4096, 128, 32);
    constexpr std::uint32_t write_pairs = 24;
    // Flush the entire burst together, then merge the base and the flushed segment.
    EngineOptions merge_options = PolicyOptions(write_pairs * 2, 1, false, 0);
    merge_options.io_backend = IoBackend::windows_iocp;
    auto engine = OpenFixture(fixture, merge_options);
    if (!engine) return;

    std::vector<std::vector<float>> state;
    std::vector<VectorId> ids;
    for (std::uint32_t index = 0; index < fixture.count; ++index) {
        state.push_back(VectorFor(fixture, index));
        ids.push_back(fixture.identifiers[index]);
    }
    const auto exact = [&](const std::vector<float>& query) {
        std::vector<std::pair<double, VectorId>> scored;
        scored.reserve(state.size());
        for (std::size_t row = 0; row < state.size(); ++row)
            scored.emplace_back(
                SquaredL2(query.data(), state[row].data(), fixture.dimension), ids[row]);
        std::sort(scored.begin(), scored.end(),
                  [](const std::pair<double, VectorId>& left,
                     const std::pair<double, VectorId>& right) {
                      if (left.first != right.first) return left.first < right.first;
                      return left.second < right.second;
                  });
        std::vector<VectorId> top;
        for (std::size_t row = 0; row < 10 && row < scored.size(); ++row)
            top.push_back(scored[row].second);
        return top;
    };

    std::vector<std::vector<float>> queries;
    for (std::uint32_t index = 0; index < 32; ++index)
        queries.push_back(VectorFor(fixture, index * 127 + 3));

    const auto score_against = [&](const char* stage, std::uint32_t& matched_rows) {
        for (std::size_t index = 0; index < queries.size(); ++index) {
            const auto expected = exact(queries[index]);
            SearchOptions search;
            search.k = 10;
            search.candidate_limit = 128;
            const auto found = engine->Search(queries[index], search);
            const auto* answer = std::get_if<SearchResult>(&found);
            if (answer == nullptr) {
                std::fprintf(stderr, "  %s query %zu returned an error\n", stage, index);
                continue;
            }
            std::size_t matched = 0;
            for (const auto& neighbour : answer->neighbors)
                if (std::find(expected.begin(), expected.end(), neighbour.id) != expected.end())
                    ++matched;
            if (matched == expected.size()) {
                ++matched_rows;
            } else {
                std::fprintf(stderr, "  %s query %zu matched %zu of %zu: got", stage, index,
                             matched, expected.size());
                for (std::size_t slot = 0; slot < answer->neighbors.size() && slot < 3; ++slot)
                    std::fprintf(stderr, " %llu@%.3f",
                                 static_cast<unsigned long long>(answer->neighbors[slot].id),
                                 answer->neighbors[slot].squared_distance);
                std::fprintf(stderr, " want first %llu\n",
                             static_cast<unsigned long long>(expected.front()));
            }
        }
    };
    std::uint32_t before_merge = 0;
    score_against("base", before_merge);
    Require(before_merge == queries.size(), "the first-build graph answers the exact top-10");

    for (std::uint32_t index = 0; index < write_pairs; ++index) {
        std::vector<float> values = VectorFor(fixture, (index * 37) % fixture.count);
        values[0] = static_cast<float>(values[0] + 0.01);
        const auto receipt = engine->Insert(700000 + index, values, WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(receipt), "merge fixture insert");
        state.push_back(values);
        ids.push_back(700000 + index);

        const std::uint32_t row = (index * 29) % fixture.count;
        std::vector<float> moved = VectorFor(fixture, (row * 13 + 5) % fixture.count);
        const auto updated = engine->Upsert(fixture.identifiers[row], moved, WriteOptions{});
        Require(std::holds_alternative<WriteReceipt>(updated), "merge fixture upsert");
        state[row] = moved;
    }

    const bool merged = WaitFor([&] {
        const auto stats = engine->Stats();
        const auto* value = std::get_if<EngineStats>(&stats);
        return value && value->checkpoint_sequence == write_pairs * 2 &&
               value->merge_bytes_written > 0 && value->maintenance_failures == 0;
    }, std::chrono::seconds(30));
    Require(merged, "a merge completes without a maintenance failure");

    std::uint32_t compared = 0;
    std::uint32_t exact_matches = 0;
    for (const auto& query : queries) {
        const auto expected = exact(query);
        SearchOptions search;
        search.k = 10;
        search.candidate_limit = 128;
        const auto found = engine->Search(query, search);
        const auto* answer = std::get_if<SearchResult>(&found);
        Require(answer != nullptr, "the merged segment answers the query");
        if (answer == nullptr) continue;
        ++compared;
        std::size_t matched = 0;
        for (const auto& neighbour : answer->neighbors)
            if (std::find(expected.begin(), expected.end(), neighbour.id) != expected.end())
                ++matched;
        if (matched == expected.size()) {
            ++exact_matches;
        } else {
            std::fprintf(stderr, "  merge query %u matched %zu of %zu\n",
                         compared, matched, expected.size());
        }
    }
    Require(compared == queries.size(), "every query is answered after the merge");
    Require(exact_matches == compared, "the merged graph answers the exact top-10");
    // The same segment set read by a fresh process must answer the same way.
    // If it does, the rows on disk are right and the live view after adoption
    // is what disagrees; if it does not, the rebuilt graph is not navigable.
    static_cast<void>(engine->Close());
    EngineOptions reopen_options = Options();
    reopen_options.io_backend = IoBackend::windows_iocp;
    engine = OpenFixture(fixture, reopen_options);
    if (!engine) return;
    std::uint32_t reopened_matches = 0;
    for (const auto& query : queries) {
        const auto expected = exact(query);
        SearchOptions search;
        search.k = 10;
        search.candidate_limit = 128;
        const auto found = engine->Search(query, search);
        const auto* answer = std::get_if<SearchResult>(&found);
        if (answer == nullptr) continue;
        std::size_t matched = 0;
        for (const auto& neighbour : answer->neighbors)
            if (std::find(expected.begin(), expected.end(), neighbour.id) != expected.end())
                ++matched;
        if (matched == expected.size()) ++reopened_matches;
        else std::fprintf(stderr, "  reopened query matched %zu of %zu\n",
                          matched, expected.size());
    }
    Require(reopened_matches == queries.size(),
            "a reopened index answers the exact top-10 from the merged segment");
    static_cast<void>(engine->Close());
}

void TestQueriesAnswerAcrossGenerationSwitches() {
    auto fixture = Prepare("switch");
    auto engine = OpenFixture(fixture, Options(8u << 20, true));
    if (!engine) return;

    std::vector<std::vector<float>> queries;
    for (std::uint32_t index = 0; index < 4; ++index)
        queries.push_back(VectorFor(fixture, index * 71 + 3));
    std::vector<std::vector<VectorId>> expected;
    for (const auto& query : queries) expected.push_back(QueryIds(*engine, query, 10));
    Require(!expected.empty() && !expected.front().empty(), "the fixture answers before switching");

    std::atomic<bool> stop{false};
    std::atomic<std::uint64_t> answered{0};
    std::atomic<std::uint32_t> failures{0};
    std::atomic<std::uint32_t> drifted{0};
    std::thread reader([&] {
        while (!stop.load()) {
            for (std::size_t index = 0; index < queries.size(); ++index) {
                SearchOptions options;
                options.k = 10;
                options.candidate_limit = 64;
                const auto found = engine->Search(queries[index], options);
                if (const auto* error = std::get_if<Error>(&found)) {
                    static_cast<void>(error);
                    ++failures;
                    continue;
                }
                std::vector<VectorId> ids;
                for (const auto& neighbour : std::get<SearchResult>(found).neighbors)
                    ids.push_back(neighbour.id);
                if (ids != expected[index]) ++drifted;
                ++answered;
            }
        }
    });

    for (std::uint32_t round = 0; round < 10; ++round) {
        for (std::uint32_t index = 0; index < 10; ++index) {
            const auto write = engine->Insert(970000 + round * 10 + index,
                                              FarVector(fixture, round * 10 + index),
                                              WriteOptions{});
            Require(std::holds_alternative<WriteReceipt>(write), "switch fixture write");
        }
        const Sequence expected_sequence = (round + 1) * 10;
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats))
            Require(std::get<EngineStats>(stats).published_sequence == expected_sequence,
                    "every acknowledged write advances the published sequence");
    }
    const bool quiet = WaitFor(
        [&] {
            const auto stats = engine->Stats();
            return std::holds_alternative<EngineStats>(stats) &&
                   std::get<EngineStats>(stats).merge_backlog_bytes == 0;
        },
        std::chrono::seconds(30));
    Require(quiet, "the switch fixture drains its delta");
    stop.store(true);
    reader.join();

    Require(answered.load() > 0, "queries kept running across the switches");
    Require(failures.load() == 0, "no query failed while a generation was switching");
    Require(drifted.load() == 0, "no answer moved while a generation was switching");
    {
        const auto stats = engine->Stats();
        const auto generation = std::holds_alternative<EngineStats>(stats)
                                    ? std::get<EngineStats>(stats).view_generation
                                    : 0;
        std::printf("switch: answered=%llu failures=%llu drifted=%llu generations=%llu\n",
                    static_cast<unsigned long long>(answered.load()),
                    static_cast<unsigned long long>(failures.load()),
                    static_cast<unsigned long long>(drifted.load()),
                    static_cast<unsigned long long>(generation));
    }

    // The published manifest, not the in-memory copy, is what a restart sees.
    const auto described = DescribeIndex(fixture.index);
    Require(std::holds_alternative<IndexDescription>(described), "the published index describes");
    if (std::holds_alternative<IndexDescription>(described)) {
        const auto& value = std::get<IndexDescription>(described);
        Require(value.checkpoint_sequence == 100, "CURRENT names the generation that covers 100");
        Require(value.segment_count >= 1, "the published generation has a segment");
        Require(value.live_count == fixture.count + 100, "the published live count matches");
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats))
            Require(value.generation == std::get<EngineStats>(stats).view_generation,
                    "the engine serves the generation CURRENT names");
    }
    static_cast<void>(engine->Close());
}

// --- multi-round load and policy ablation ---------------------------------

struct PolicyResult {
    std::string name;
    std::uint32_t writes = 0;
    std::uint32_t unreadable = 0;
    std::uint64_t checkpoint_bytes = 0;
    std::uint64_t merge_bytes = 0;
    std::uint64_t peak_backlog = 0;
    std::uint32_t peak_directories = 0;
    std::uint32_t final_directories = 0;
    // Rounds whose delta never drained inside the wait: zero for a policy that
    // keeps up, non-zero is recorded rather than hidden.
    std::uint32_t settled = 0;
    // Set to zero when a policy that is supposed to hold the segment budget
    // needed the wait and still did not get there.
    std::uint32_t budget_ok = 1;
    long long elapsed_ms = 0;
};

// Same data, same rounds, same budget: only the maintenance policy differs.
// Each round waits for the delta it produced to be drained, so the outcome is
// decided by the policy and not by how fast this machine happens to be. The
// elapsed time of every round is still reported: it is the write cost each arm
// pays for its policy.
PolicyResult RunPolicy(const std::string& name, const EngineOptions& options,
                       std::uint32_t rounds, bool drains, bool holds_budget) {
    PolicyResult result;
    result.name = name;
    auto fixture = Prepare("policy-" + name);
    auto engine = OpenFixture(fixture, options);
    if (!engine) return result;

    const auto started = std::chrono::steady_clock::now();
    for (std::uint32_t round = 0; round < rounds; ++round) {
        for (std::uint32_t index = 0; index < 10; ++index) {
            const auto id = 980000 + round * 10 + index;
            const auto write = engine->Insert(id, FarVector(fixture, round * 10 + index),
                                              WriteOptions{});
            if (std::holds_alternative<WriteReceipt>(write)) ++result.writes;
        }
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats)) {
            const auto& value = std::get<EngineStats>(stats);
            result.peak_backlog = (std::max)(result.peak_backlog, value.merge_backlog_bytes);
        }
        result.peak_directories = (std::max)(result.peak_directories, SegmentDirectories(fixture));
        if (!drains) continue;
        // Wait until this round is on disk as a segment before writing the next
        // one, so the segment count and the merge work are the same every run.
        const bool quiet = WaitFor(
            [&] {
                const auto current = engine->Stats();
                return std::holds_alternative<EngineStats>(current) &&
                       std::get<EngineStats>(current).merge_backlog_bytes == 0;
            },
            std::chrono::seconds(20));
        if (!quiet) ++result.settled;
    }
    if (holds_budget) {
        // The last round may have left the segment count one over budget: the
        // merge that fixes it is the next thing maintenance does.
        const bool bounded = WaitFor(
            [&] { return SegmentDirectories(fixture) <= 3; }, std::chrono::seconds(20));
        if (!bounded) result.budget_ok = 0;
    }
    result.elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now() - started).count();
    const auto stats = engine->Stats();
    if (std::holds_alternative<EngineStats>(stats)) {
        const auto& value = std::get<EngineStats>(stats);
        result.checkpoint_bytes = value.checkpoint_bytes_written;
        result.merge_bytes = value.merge_bytes_written;
        result.peak_backlog = (std::max)(result.peak_backlog, value.merge_backlog_bytes);
    }
    for (std::uint32_t index = 0; index < result.writes; ++index)
        if (!std::holds_alternative<StoredVector>(engine->Get(980000 + index)))
            ++result.unreadable;
    result.final_directories = SegmentDirectories(fixture);
    static_cast<void>(engine->Close());
    return result;
}

void TestMaintenancePolicyAblation() {
    const std::uint32_t rounds = 8;
    const std::uint32_t writes = rounds * 10;
    // One delta record at dimension 8: the vector, its id and sequence, and
    // the per-slot bookkeeping the delta layer charges.
    const std::uint64_t record_bytes = DeltaRecordBytes(8);
    std::vector<PolicyResult> results;
    // The fixed control: no maintenance at all, so every write stays in the
    // delta and the backlog is the whole workload.
    results.push_back(RunPolicy("off", Options(8u << 20, false), rounds, false, false));
    // Flush only: the segment count grows without bound; the only rule that
    // keeps it in check is the merge.
    results.push_back(RunPolicy("flush", PolicyOptions(8, 15, true, 0), rounds, true, false));
    // The directory assertion covers staged and retired segments as well as
    // the active view, so configure that limit separately.
    auto bounded = PolicyOptions(8, 2, true, 0);
    bounded.resources.max_disk_segments = 5;
    results.push_back(RunPolicy("flush+merge", bounded, rounds, true, true));
    // Ablation: a minimum merge size larger than the whole data set, so every
    // merge is refused and the segment budget stops being enforced.
    results.push_back(RunPolicy("min-6MiB", PolicyOptions(8, 2, true, 6u << 20), rounds, true,
                                false));

    for (const auto& result : results) {
        std::printf("policy %-12s writes=%u unreadable=%u ckpt_bytes=%llu merge_bytes=%llu "
                    "peak_backlog=%llu peak_dirs=%u final_dirs=%u undrained=%u budget=%u "
                    "elapsed_ms=%lld\n",
                    result.name.c_str(), result.writes, result.unreadable,
                    static_cast<unsigned long long>(result.checkpoint_bytes),
                    static_cast<unsigned long long>(result.merge_bytes),
                    static_cast<unsigned long long>(result.peak_backlog),
                    result.peak_directories, result.final_directories, result.settled,
                    result.budget_ok, result.elapsed_ms);
    }

    const auto& off = results[0];
    const auto& flush = results[1];
    const auto& shipped = results[2];
    const auto& minimum = results[3];

    for (const auto& result : results) {
        Require(result.writes == writes, "every write in the load is acknowledged");
        Require(result.unreadable == 0, "every write in the load is readable afterwards");
    }
    // Without maintenance the backlog is the whole workload: that is the
    // reference the other arms are measured against, not a passing state.
    Require(off.peak_backlog >= static_cast<std::uint64_t>(writes) * record_bytes,
            "the fixed control keeps the whole workload in the delta");
    Require(off.merge_bytes == 0 && off.checkpoint_bytes == 0,
            "the fixed control never writes a segment");
    // Flush only: bounded backlog, unbounded segment count.
    Require(flush.peak_directories > 3, "flush-only lets the segment count grow");
    Require(flush.final_directories > 3, "flush-only never reclaims");
    Require(flush.merge_bytes == 0, "flush-only never merges");
    // The shipped policy holds both bounds.
    Require(shipped.settled == 0, "the shipped policy drains every round inside the wait");
    Require(shipped.budget_ok == 1, "the shipped policy returns to its segment budget");
    Require(shipped.final_directories <= 3, "the shipped policy keeps the segment count bounded");
    // Transient bound: the segment budget, plus the flush that may land between
    // the sample and the merge, plus the merged directory staged before the
    // superseded ones are released.
    Require(shipped.peak_directories <= 5, "the shipped policy bounds the transient segment count");
    Require(shipped.merge_bytes > 0, "the shipped policy measured merge work");
    // One round of ten writes is the most the delta may hold when the policy
    // keeps up; the fixed control holds all of them.
    Require(shipped.peak_backlog <= static_cast<std::uint64_t>(11) * record_bytes,
            "the shipped policy bounds the backlog to a single round");
    Require(shipped.peak_backlog < off.peak_backlog,
            "the shipped policy holds less backlog than the fixed control");
    // The ablation has to differ, otherwise it measures nothing.
    Require(minimum.merge_bytes == 0, "a minimum merge size above the data skips every merge");
    Require(minimum.final_directories > 3,
            "a skipped merge leaves the segments where the budget stops applying");
    Require(minimum.peak_directories > 3, "a skipped merge is visible in the segment count");
}

// A rate is not a batch. Every arm above drains its round before writing the
// next one, which says the policy is cheap but nothing about keeping up. This
// arm writes on a fixed cadence, never waits for the delta, and queries at the
// same time: a policy that falls behind shows up as a backlog that grows with
// the run instead of staying at one trigger.
struct RateResult {
    std::string name;
    std::uint32_t rate = 0;
    long long think_ms = 0;
    std::uint32_t attempted = 0;
    std::uint32_t accepted = 0;
    std::uint32_t refused = 0;
    std::uint32_t unreadable = 0;
    std::uint64_t queries = 0;
    std::uint32_t query_failures = 0;
    std::uint32_t undrained = 0;
    // Peak backlog over the first and the last third of the stream: a policy
    // that keeps up has the same peak in both, one that does not grows.
    std::uint64_t early_peak = 0;
    std::uint64_t late_peak = 0;
    std::uint64_t peak_backlog = 0;
    std::uint32_t peak_directories = 0;
    std::uint32_t final_directories = 0;
    // Set to zero when the segment count did not return to the budget after the
    // stream stopped.
    std::uint32_t budget_ok = 1;
    long long elapsed_ms = 0;
    // Time from the last write to an empty backlog: what the stream leaves
    // behind for the next quiet moment to clean up.
    long long drain_ms = 0;
    // Writes actually completed per second: below the declared rate the arm
    // could not hold the cadence, which is itself the result for that arm.
    double achieved = 0.0;
    std::string first_error;
};

RateResult RunAtRate(const std::string& name, const EngineOptions& options, std::uint32_t rate,
                     std::chrono::seconds duration, bool expect_drain,
                     std::chrono::milliseconds think_time) {
    RateResult result;
    result.name = name;
    result.rate = rate;
    result.think_ms = think_time.count();
    auto fixture = Prepare("rate-" + name);
    auto engine = OpenFixture(fixture, options);
    if (!engine) return result;

    const auto started = std::chrono::steady_clock::now();
    const auto length = std::chrono::duration_cast<std::chrono::steady_clock::duration>(duration);
    std::atomic<bool> stop{false};
    std::atomic<std::uint64_t> queries{0};
    std::atomic<std::uint32_t> query_failures{0};
    const auto probe = VectorFor(fixture, 7);
    std::thread reader([&] {
        while (!stop.load()) {
            SearchOptions search;
            search.k = 10;
            search.candidate_limit = 64;
            const auto found = engine->Search(probe, search);
            if (std::holds_alternative<Error>(found)) {
                ++query_failures;
                continue;
            }
            ++queries;
            // A zero think time means the reader reissues the instant it gets an
            // answer, which is the worst case for the writer.
            if (think_time.count() > 0) std::this_thread::sleep_for(think_time);
        }
    });

    const std::uint32_t total = rate * static_cast<std::uint32_t>(duration.count());
    std::vector<VectorId> accepted;
    accepted.reserve(total);
    for (std::uint32_t index = 0; index < total; ++index) {
        const auto used = std::chrono::steady_clock::now() - started;
        if (used >= length) break;
        // Pace against an absolute deadline. Sleeping a fixed interval instead
        // would let a slow write shift the rest of the stream, so the arm would
        // measure its own drift rather than the declared rate.
        const auto deadline = length * index / total;
        if (used < deadline) std::this_thread::sleep_for(deadline - used);
        ++result.attempted;
        const VectorId id = 910000 + index;
        const auto write = engine->Insert(id, FarVector(fixture, index), WriteOptions{});
        if (const auto* error = std::get_if<Error>(&write)) {
            ++result.refused;
            if (result.first_error.empty()) result.first_error = error->message;
        } else {
            ++result.accepted;
            accepted.push_back(id);
        }
        if (index % 8 != 7) continue;
        const auto stats = engine->Stats();
        if (!std::holds_alternative<EngineStats>(stats)) continue;
        const auto backlog = std::get<EngineStats>(stats).merge_backlog_bytes;
        result.peak_backlog = (std::max)(result.peak_backlog, backlog);
        // Bucket by wall clock, not by write index: an arm that cannot keep the
        // cadence gets fewer writes in the same time, and comparing index
        // buckets would then compare two different amounts of elapsed work.
        const auto elapsed = std::chrono::steady_clock::now() - started;
        if (elapsed * 3 < length)
            result.early_peak = (std::max)(result.early_peak, backlog);
        else if (elapsed * 3 > length * 2)
            result.late_peak = (std::max)(result.late_peak, backlog);
        result.peak_directories = (std::max)(result.peak_directories, SegmentDirectories(fixture));
    }
    result.elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now() - started).count();
    result.achieved =
        static_cast<double>(result.attempted) * 1000.0 / static_cast<double>(result.elapsed_ms);
    stop.store(true);
    reader.join();

    // Only a policy that flushes has anything to drain; the control would just
    // spend the whole timeout confirming that nothing happens.
    bool quiet = false;
    if (expect_drain)
        quiet = WaitFor(
            [&] {
                const auto stats = engine->Stats();
                return std::holds_alternative<EngineStats>(stats) &&
                       std::get<EngineStats>(stats).merge_backlog_bytes == 0;
            },
            std::chrono::seconds(30));
    result.drain_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                          std::chrono::steady_clock::now() - started).count() -
                      result.elapsed_ms;
    if (!quiet) ++result.undrained;
    for (const auto id : accepted)
        if (!std::holds_alternative<StoredVector>(engine->Get(id))) ++result.unreadable;
    // An empty backlog is not the same moment as a restored segment budget: the
    // flush that empties the delta may have left one segment too many, and the
    // merge that fixes it is the next thing maintenance does.
    if (expect_drain) {
        const bool bounded = WaitFor([&] { return SegmentDirectories(fixture) <= 3; },
                                     std::chrono::seconds(20));
        if (!bounded) result.budget_ok = 0;
    }
    result.final_directories = SegmentDirectories(fixture);
    result.queries = queries.load();
    result.query_failures = query_failures.load();
    static_cast<void>(engine->Close());
    return result;
}

void TestWritersProgressUnderContinuousReads() {
    using namespace std::chrono_literals;
    auto fixture = Prepare("writer-progress");
    auto engine = OpenFixture(fixture, Options());
    if (!engine) return;

    const auto probe = VectorFor(fixture, 7);
    std::atomic<bool> stop_readers{false};
    std::atomic<std::uint32_t> reads{0};
    std::atomic<std::uint32_t> read_errors{0};
    std::vector<std::thread> readers;
    for (int index = 0; index < 4; ++index) {
        readers.emplace_back([&] {
            SearchOptions options;
            options.k = 10;
            options.candidate_limit = 64;
            while (!stop_readers.load()) {
                if (std::holds_alternative<SearchResult>(engine->Search(probe, options)))
                    ++reads;
                else
                    ++read_errors;
            }
        });
    }
    Require(WaitFor([&] { return reads.load() >= 4; }, 5s), "continuous readers start");

    constexpr std::uint32_t writes_per_thread = 16;
    constexpr VectorId first_id = 980000;
    std::atomic<std::uint32_t> finished_writers{0};
    std::atomic<std::uint32_t> confirmed{0};
    const auto write = [&](VectorId start) {
        for (std::uint32_t index = 0; index < writes_per_thread; ++index)
            if (std::holds_alternative<WriteReceipt>(
                    engine->Insert(start + index, probe, WriteOptions{})))
                ++confirmed;
        ++finished_writers;
    };
    std::thread left(write, first_id);
    std::thread right(write, first_id + writes_per_thread);
    const bool progressed = WaitFor([&] { return finished_writers.load() == 2; }, 5s);
    stop_readers.store(true);
    for (auto& reader : readers) reader.join();
    left.join();
    right.join();
    Require(progressed, "both writers complete before the continuous readers stop");
    Require(confirmed.load() == 2 * writes_per_thread && read_errors.load() == 0,
            "continuous reads and concurrent writes succeed");
    const auto stats = std::get<EngineStats>(engine->Stats());
    Require(stats.published_sequence == 2 * writes_per_thread,
            "concurrent writers publish a contiguous sequence");
    static_cast<void>(engine->Close());
}

// The declared rate is the one the delivered policy holds with a bounded
// backlog and no refused write. The higher arms are reported, not asserted: they
// show where the full-rewrite merge stops keeping up, which is the honest
// ceiling of this implementation rather than a number to hide.
void TestSustainedWriteRate() {
    const std::uint64_t record_bytes = DeltaRecordBytes(8);
    const std::uint32_t declared = 200;
    const auto think = std::chrono::milliseconds(1);
    auto bounded = PolicyOptions(8, 2, true, 0);
    bounded.resources.max_disk_segments = 5;
    std::vector<RateResult> results;
    for (const std::uint32_t rate : {50u, 100u, 200u, 400u})
        results.push_back(RunAtRate(std::to_string(rate), bounded, rate,
                                    std::chrono::seconds(3), true, think));
    // Same declared rate with maintenance off: the backlog is then the whole
    // stream, which is what "bounded" is being contrasted with.
    results.push_back(RunAtRate("control", Options(8u << 20, false), declared,
                                std::chrono::seconds(3), false, think));
    // A reader that never pauses: the worst case for a writer that needs the
    // same lock. Reported rather than asserted, because the point is to show the
    // cost of no think time, not to claim the stream holds its rate.
    results.push_back(RunAtRate("declared-tight", bounded, declared,
                                std::chrono::seconds(2), true, std::chrono::milliseconds(0)));
    const RateResult& tight = results.back();

    for (const auto& result : results)
        std::printf("rate %-8s declared=%u/s achieved=%.0f/s think_ms=%lld attempted=%u "
                    "accepted=%u refused=%u unreadable=%u queries=%llu qfail=%u early_peak=%llu "
                    "late_peak=%llu peak_dirs=%u final_dirs=%u undrained=%u budget=%u "
                    "elapsed_ms=%lld drain_ms=%lld%s%s\n",
                    result.name.c_str(), result.rate, result.achieved, result.think_ms,
                    result.attempted, result.accepted, result.refused, result.unreadable,
                    static_cast<unsigned long long>(result.queries), result.query_failures,
                    static_cast<unsigned long long>(result.early_peak),
                    static_cast<unsigned long long>(result.late_peak), result.peak_directories,
                    result.final_directories, result.undrained, result.budget_ok, result.elapsed_ms,
                    result.drain_ms, result.first_error.empty() ? "" : " err=",
                    result.first_error.c_str());

    const RateResult* shipped = nullptr;
    for (const auto& result : results)
        if (result.rate == declared && result.name != "control" && result.name != "declared-tight")
            shipped = &result;
    const auto& control = results[results.size() - 2];
    Require(shipped != nullptr, "the declared rate was measured");
    if (shipped == nullptr) return;

    for (const auto& result : results) {
        Require(result.query_failures == 0, "queries answered while the stream was running");
        Require(result.unreadable == 0, "every acknowledged write reads back after the stream");
    }
    // A declared sustainable rate means what it says: nothing was refused and
    // the stream kept its cadence to within a tenth.
    Require(shipped->refused == 0, "the declared rate accepts every write");
    Require(shipped->attempted >= declared * 3 * 9 / 10,
            "the declared rate holds its cadence for the whole stream");
    // Keeping up is an absolute bound, not a trend: the policy drains as it goes,
    // so the backlog never holds more than a second of writes at this rate. The
    // early and late peaks are printed for the record, but sampled every eighth
    // write they alias against the flush period, so they are not the test.
    Require(shipped->peak_backlog <= static_cast<std::uint64_t>(declared) * record_bytes,
            "the backlog stays inside a second of writes at the declared rate");
    Require(shipped->peak_directories <= 5, "the segment count stays inside the budget");
    Require(shipped->budget_ok == 1, "the segment count returns to the budget");
    Require(shipped->final_directories <= 3, "the segment count ends inside the budget");
    Require(shipped->undrained == 0, "the stream drains once the writes stop");
    // The contrast: without maintenance the same rate keeps everything. The
    // tolerance is one sampling gap, since the backlog is sampled every eighth
    // write rather than after the last one.
    Require(control.peak_backlog >=
                (static_cast<std::uint64_t>(control.accepted) - 8) * record_bytes,
            "the fixed control keeps the whole stream in the delta");
    Require(shipped->peak_backlog < control.peak_backlog / 2,
            "the shipped policy holds far less than the stream at the same rate");
    // The cost of a reader that never pauses: same declared rate, same policy,
    // only the read side differs. Recorded, not asserted.
    Require(tight.attempted > 0, "the arm without think time produced writes");
    std::printf("read pressure: think=1ms achieved=%.0f/s | think=0 achieved=%.0f/s\n",
                shipped->achieved, tight.achieved);
}

// The settle rule is the one adaptive element of the shipped policy: a write
// stream that pauses gets flushed even when it never reached the trigger. This
// is the arms-on/arms-off comparison for it, on a workload small enough to be
// decided by that rule alone.
void TestCompactMixed() {
    using namespace std::chrono_literals;
    for (const auto dim : {8u, 128u, 384u}) {
        auto fixture = Prepare("compact-mixed", 24, dim, 8);
        auto options = Options();
        options.resources.max_retained_delta_vectors = 512;
        auto engine = OpenFixture(fixture, options);
        if (!engine) return;
        SearchOptions search;
        search.k = 6;
        search.candidate_limit = 12;
        search.prefetch_blocks = 0;
        std::vector<float> q(dim, 20.0f);
        auto ask = [&]() { return std::get<SearchResult>(engine->Search(q, search)); };
        auto initial = ask();
        Require(!initial.metrics.scanned_rows && !initial.metrics.disk_delta_rows,
                "no incremental rows at generation one");
        std::printf("dim=%u hits=%llu misses=%llu refine=%llu versions=%llu\n", dim,
                    initial.metrics.cache_hits, initial.metrics.cache_misses,
                    initial.metrics.refine_demands, initial.metrics.version_demands);
        Require(initial.metrics.logical_block_demands == 24 + 12 + 12 &&
                initial.metrics.cache_hits == 24 && initial.metrics.cache_misses == 24 &&
                initial.metrics.refine_demands == 12 && !initial.metrics.version_demands,
                "24 seeds + 12 adjacency acquisitions + 12 reranks");
        std::map<VectorId, std::pair<Sequence, std::vector<float>>> expected;
        for (unsigned batch = 0; batch < 3; ++batch) {
            for (unsigned i = 0; i < 20; ++i) {
                auto v = q;
                v[0] += static_cast<float>((i + batch) % 5);
                const auto id = 10000 + (19 - i) + batch * 16;
                auto ack = std::get<WriteReceipt>(engine->Upsert(id, v, {}));
                expected[id] = {ack.sequence, v};
            }
            compact_test::fail_allocation = batch == 1;
            const auto checkpoint = engine->Checkpoint(5s);
            compact_test::fail_allocation = false;
            Require(std::holds_alternative<CheckpointReceipt>(checkpoint), "optional failure permits publish");
            auto got = ask();
            Require(got.metrics.scanned_segments == (batch == 2 ? 2u : 1u) &&
                    got.metrics.graph_segments == (batch ? 1u : 0u) &&
                    got.metrics.disk_delta_rows == (batch+1)*20 && got.metrics.candidate_limit_reached,
                    "shared segment stays compact, allocation failure is per segment");
            std::vector<std::pair<double, VectorId>> truth;
            for (const auto& [id, value] : expected)
                truth.emplace_back(SquaredL2(value.second.data(), q.data(), dim), id);
            std::sort(truth.begin(), truth.end());
            Require(got.neighbors.size() == search.k, "full result despite truncation");
            for (std::size_t j = 0; j < got.neighbors.size(); ++j) {
                auto& item = got.neighbors[j];
                Require(item.id == truth[j].second && item.squared_distance == truth[j].first &&
                        item.version == expected.at(item.id).first && item.version <= got.snapshot_sequence,
                        "independent latest-value top K with ties, reordered IDs and repeated updates");
            }
        }
        auto stats = std::get<EngineStats>(engine->Stats());
        Require(stats.compact_bound == 2 && stats.compact_failed == 1 &&
                stats.compact_peak + stats.delta_resident_bytes <= options.memory.delta_bytes &&
                stats.compact_old_peak > 0, "fault rollback and bounded coexistence");
        engine.reset();
        options.compact_delta = false;
        engine = OpenFixture(fixture, options);
        Require(ask().metrics.graph_segments == 3 && !std::get<EngineStats>(engine->Stats()).compact_built,
                "off reopens without rebuilding");
        engine.reset();
        options.compact_delta = true;
        options.memory.workspace_bytes += options.memory.delta_bytes - 512 * DeltaRecordBytes(dim);
        options.memory.delta_bytes = 512 * DeltaRecordBytes(dim);
        engine = OpenFixture(fixture, options);
        Require(WaitFor([&] { return std::get<EngineStats>(engine->Stats()).compact_refused == 3; }, 5s)
                && ask().metrics.graph_segments == 3, "all reservations denied, graph remains available");
        engine.reset();
        options = Options();
        options.resources.max_retained_delta_vectors = 512;
        engine = OpenFixture(fixture, options);
        Require(WaitFor([&] { return std::get<EngineStats>(engine->Stats()).compact_bound == 3; }, 5s)
                && ask().metrics.scanned_rows == 60, "cold reopen rebuilds all verified rows");
    }
}

void TestCompactBudget() {
    using namespace std::chrono_literals;
    const auto f = Prepare("compact-charge", 7, 128, 4);
    std::ifstream input(f.index / "manifests/manifest-1.json", std::ios::binary);
    const std::string bytes{std::istreambuf_iterator<char>(input), {}};
    const auto manifest = std::get<Manifest>(DecodeManifest(std::as_bytes(std::span(bytes))));
    const auto& e = manifest.segments[0];
    CompactKey key{manifest.instance_id, e.uuid, e.content_sha256, e.metadata.sha256,
                   manifest.layout, e.node_count, manifest.block_bytes};
    const auto charge = CompactCharge(key);
    auto beyond = key;
    ++beyond.rows;
    Require(charge == 8192 && CompactCharge(beyond) == charge + 4096, "one extra row crosses page");
    auto governor = std::get<0>(CreateResourceGovernor(Options(charge + kCompactScratch).memory));
    const auto baseline = MemoryAccountedBytes(*governor);
    CompactCounters counters;
    std::atomic<bool> stop{};
    const MaintenanceCancellation cancel{std::chrono::steady_clock::now() + 5s, stop};
    const auto path = f.index / "segments" / FormatUuid(e.uuid);
    Require(!BuildCompact(beyond, path, *governor, counters, cancel) && counters.refused == 1,
            "one row too many denied before touching disk");
    auto first = BuildCompact(key, path, *governor, counters, cancel);
    Require(first && counters.peak == charge + kCompactScratch, "exact fit");
    auto old = first;
    first.reset();
    Require(!BuildCompact(key, path, *governor, counters, cancel) && counters.resident == charge,
            "old reference delays quota release");
    old.reset();
    stop = true;
    Require(!BuildCompact(key, path, *governor, counters, cancel) && counters.cancelled == 1,
            "cancelled optional build");
    stop = false;
    key.graph[0] ^= std::byte{1};
    Require(!BuildCompact(key, path, *governor, counters, cancel) && counters.failed == 1,
            "wrong replica digest cannot bind");
    Require(!counters.resident && MemoryAccountedBytes(*governor) == baseline, "all charges returned");
}

void TestSettleRuleIsAblatable() {
    const EngineOptions on = PolicyOptions(8, 15, true, 0);
    const EngineOptions off = PolicyOptions(8, 15, false, 0);
    EngineStats with_rule{};
    EngineStats without_rule{};
    {
        auto fixture = Prepare("settle-on");
        auto engine = OpenFixture(fixture, on);
        if (!engine) return;
        for (std::uint32_t index = 0; index < 3; ++index)
            Require(std::holds_alternative<WriteReceipt>(
                        engine->Insert(990000 + index, FarVector(fixture, index), WriteOptions{})),
                    "settle fixture write");
        // Three records never reach a trigger of eight; only the pause rule can
        // turn them into a segment.
        const bool flushed = WaitFor(
            [&] {
                const auto stats = engine->Stats();
                return std::holds_alternative<EngineStats>(stats) &&
                       std::get<EngineStats>(stats).checkpoint_sequence == 3;
            },
            std::chrono::seconds(20));
        Require(flushed, "the settle rule flushes a paused stream below the trigger");
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats)) with_rule = std::get<EngineStats>(stats);
        static_cast<void>(engine->Close());
    }
    {
        auto fixture = Prepare("settle-off");
        auto engine = OpenFixture(fixture, off);
        if (!engine) return;
        for (std::uint32_t index = 0; index < 3; ++index)
            Require(std::holds_alternative<WriteReceipt>(
                        engine->Insert(990000 + index, FarVector(fixture, index), WriteOptions{})),
                    "settle fixture write");
        // Give the loop the same wall clock as the arm above before deciding.
        std::this_thread::sleep_for(std::chrono::seconds(1));
        const auto stats = engine->Stats();
        if (std::holds_alternative<EngineStats>(stats)) without_rule = std::get<EngineStats>(stats);
        static_cast<void>(engine->Close());
    }
    Require(with_rule.checkpoint_sequence == 3, "with the rule the records reach a segment");
    Require(without_rule.checkpoint_sequence == 0, "without the rule they stay in the delta");
    Require(without_rule.merge_backlog_bytes > 0, "without the rule the backlog is still open");
    Require(with_rule.merge_backlog_bytes == 0, "with the rule the backlog is closed");
    std::printf("settle-rule on: ckpt=%llu backlog=%llu | off: ckpt=%llu backlog=%llu\n",
                static_cast<unsigned long long>(with_rule.checkpoint_sequence),
                static_cast<unsigned long long>(with_rule.merge_backlog_bytes),
                static_cast<unsigned long long>(without_rule.checkpoint_sequence),
                static_cast<unsigned long long>(without_rule.merge_backlog_bytes));
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--budget-modes") {
        TestMaintenanceBudgetModes();
        TestMaintenanceRejectsInsufficientResources();
        std::printf("maintenance: %d checks, %d failures\n", g_checks, g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    // Per-case counts are reported so a reviewer can tell which case a change
    // in the total belongs to.
    const auto run = [](const char* name, void (*body)()) {
        const int before = g_checks;
        const int failed_before = g_failures;
        body();
        std::printf("case %-46s checks=%d failures=%d\n", name, g_checks - before,
                    g_failures - failed_before);
    };
    if (argc == 2 && std::string_view(argv[1]) == "--compact") {
        compact_cases = true;
        run("CompactMixed", &TestCompactMixed);
        run("CompactBudget", &TestCompactBudget);
        run("HiddenReplacement", &TestCheckpointHidesUnrecalledReplacement);
        run("PublishBoundaries", &TestCheckpointPublicationFailureBoundaries);
        run("StagedTimeout", &TestCheckpointTimesOutWhileStaged);
        run("CurrentReplaced", &TestCheckpointFinishesAfterCurrentReplacement);
        run("Reclaim", &TestReclamationRetriesAfterSharingViolation);
        run("MergeRestart", &TestMergeSurvivesRestart);
        run("MergeTruth", &TestQueriesStayExactAfterMerge);
        return g_failures ? 1 : 0;
    }
    if (argc == 2 && std::string_view(argv[1]) == "--segment-reuse") {
        run("CheckpointReusesVerifiedSegments", &TestCheckpointReusesVerifiedSegments);
        run("SegmentReuseRequiresIdentityAndFingerprints", &TestSegmentReuseRequiresIdentityAndFingerprints);
        run("CheckpointPublicationFailureBoundaries", &TestCheckpointPublicationFailureBoundaries);
        std::printf("maintenance: %d checks, %d failures\n", g_checks, g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    if (argc == 2 && std::string_view(argv[1]) == "--merge-rename") {
        run("CompactionRenameFailure", &TestCompactionRenameFailure);
        std::printf("maintenance: %d checks, %d failures\n", g_checks, g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    run("CheckpointTimesOutWaitingForMaintenance", &TestCheckpointTimesOutWaitingForMaintenance);
    run("CheckpointTimesOutWhileStaged", &TestCheckpointTimesOutWhileStaged);
    run("CheckpointFinishesAfterCurrentReplacement", &TestCheckpointFinishesAfterCurrentReplacement);
    run("CloseStopsMaintenanceBetweenTasks", &TestCloseStopsMaintenanceBetweenTasks);
    if (argc == 2 && std::string_view(argv[1]) == "--checkpoint-deadline") {
        std::printf("maintenance: %d checks, %d failures\n", g_checks, g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    run("CheckpointPublishesWithoutChangingAnswers",
        &TestCheckpointPublishesWithoutChangingAnswers);
    run("CheckpointReusesVerifiedSegments", &TestCheckpointReusesVerifiedSegments);
    run("SegmentReuseRequiresIdentityAndFingerprints", &TestSegmentReuseRequiresIdentityAndFingerprints);
    run("CheckpointHidesUnrecalledReplacement", &TestCheckpointHidesUnrecalledReplacement);
    run("CheckpointRetriesAfterFailedCurrentWrite", &TestCheckpointRetriesAfterFailedCurrentWrite);
    run("CheckpointPublicationFailureBoundaries", &TestCheckpointPublicationFailureBoundaries);
    run("EngineApiFailureBoundaries", &TestEngineApiFailureBoundaries);
    run("MaintenanceDrainsFullManifest", &TestMaintenanceDrainsFullManifest);
    run("CompactionKeepsSubthresholdWalTail", &TestCompactionKeepsSubthresholdWalTail);
    run("CompactionRenameFailure", &TestCompactionRenameFailure);
    run("CompactionMergesSmallestPair", &TestCompactionMergesSmallestPair);
    run("RestartAfterCheckpointDoesNotReplay", &TestRestartAfterCheckpointDoesNotReplay);
    run("MergesKeepSegmentsBounded", &TestMergesKeepSegmentsBounded);
    run("FullDeltaBelowTrigger", &TestFullDeltaBelowTrigger);
    run("MergeSurvivesRestart", &TestMergeSurvivesRestart);
    run("MaintenanceRejectsInsufficientResources", &TestMaintenanceRejectsInsufficientResources);
    run("MaintenanceBudgetModes", &TestMaintenanceBudgetModes);
    run("ReclamationRetriesAfterSharingViolation", &TestReclamationRetriesAfterSharingViolation);
    run("RestartRediscoversRetiredSegments", &TestRestartRediscoversRetiredSegments);
    run("DiskSegmentBudgetIncludesRetiredFiles", &TestDiskSegmentBudgetIncludesRetiredFiles);
    run("QueryResultsSurviveMerge", &TestQueryResultsSurviveMerge);
    run("QueriesAnswerAcrossGenerationSwitches", &TestQueriesAnswerAcrossGenerationSwitches);
    run("QueriesStayExactAfterMerge", &TestQueriesStayExactAfterMerge);
    run("CheckpointDoesNotReturnStaleVersions", &TestCheckpointDoesNotReturnStaleVersions);
    run("BackgroundMaintenanceFlushesWithoutACall",
        &TestBackgroundMaintenanceFlushesWithoutACall);
    run("MaintenancePolicyAblation", &TestMaintenancePolicyAblation);
    run("WritersProgressUnderContinuousReads", &TestWritersProgressUnderContinuousReads);
    run("SustainedWriteRate", &TestSustainedWriteRate);
    run("SettleRuleIsAblatable", &TestSettleRuleIsAblatable);

    std::printf("maintenance: %d checks, %d failures\n", g_checks, g_failures);
    if (g_failures != 0) {
        std::fprintf(stderr, "%d maintenance checks failed\n", g_failures);
        return 1;
    }
    return 0;
}
