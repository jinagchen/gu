// Stage 4 B checks: manifest codec, scratch derivation, first build, open,
// search, point reads and the documented error paths.

#include "agent_io/engine.hpp"
#include "agent_io/index.hpp"

#include "../../src/index/builder.hpp"
#include "../../src/index/digest.hpp"
#include "../../src/index/format.hpp"

#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <initializer_list>
#include <limits>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace {

using namespace agent_io;

int g_checks = 0;
int g_failures = 0;

void Require(bool condition, const char* message) {
    ++g_checks;
    if (!condition) {
        ++g_failures;
        std::fprintf(stderr, "FAIL: %s\n", message);
    }
}

template <class T>
const T& Expect(const Result<T>& result, const char* message) {
    Require(std::holds_alternative<T>(result), message);
    static T fallback{};
    if (!std::holds_alternative<T>(result)) return fallback;
    return std::get<T>(result);
}

ErrorCode CodeOf(const Result<Success>& result) {
    return std::holds_alternative<Error>(result) ? std::get<Error>(result).code :
                                                   ErrorCode::closed;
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

void MakeFixture(const std::filesystem::path& vectors, const std::filesystem::path& ids,
                 std::uint32_t count, std::uint32_t dimension, std::uint64_t seed,
                 std::vector<float>& values, std::vector<VectorId>& identifiers) {
    const std::uint32_t clusters = 16;
    std::vector<float> centers(static_cast<std::size_t>(clusters) * dimension);
    for (auto& value : centers) value = static_cast<float>(NextUnit(seed) * 4.0 - 2.0);
    values.assign(static_cast<std::size_t>(count) * dimension, 0.0f);
    identifiers.resize(count);
    for (std::uint32_t index = 0; index < count; ++index) {
        const std::uint32_t cluster = index % clusters;
        for (std::uint32_t component = 0; component < dimension; ++component) {
            const double noise = (NextUnit(seed) - 0.5) * 0.05;
            values[static_cast<std::size_t>(index) * dimension + component] =
                centers[static_cast<std::size_t>(cluster) * dimension + component] +
                static_cast<float>(noise);
        }
        identifiers[index] = 1000u + index * 7u;
    }
    std::ofstream vector_file(vectors, std::ios::binary | std::ios::trunc);
    vector_file.write(reinterpret_cast<const char*>(values.data()),
                      static_cast<std::streamsize>(values.size() * sizeof(float)));
    vector_file.close();
    std::ofstream id_file(ids, std::ios::binary | std::ios::trunc);
    id_file.write(reinterpret_cast<const char*>(identifiers.data()),
                  static_cast<std::streamsize>(identifiers.size() * sizeof(VectorId)));
    id_file.close();
}

double Distance(const float* left, const float* right, std::uint32_t dimension) {
    double total = 0.0;
    for (std::uint32_t index = 0; index < dimension; ++index) {
        const double delta = static_cast<double>(left[index]) - static_cast<double>(right[index]);
        total += delta * delta;
    }
    return total;
}

Manifest SampleManifest() {
    Manifest manifest;
    manifest.instance_id = NewInstanceId();
    manifest.generation = 1;
    manifest.checkpoint_sequence = 0;
    manifest.dimension = 8;
    manifest.block_bytes = 4096;
    manifest.layout = NodeRecordLayout{8, 16, 4096, 0, 32, 100};
    Require(std::holds_alternative<Success>(
        SetManifestText(manifest.adapter.name, "agent_io_native_graph")), "adapter name");
    Require(std::holds_alternative<Success>(
        SetManifestText(manifest.adapter.commit, "0000000000000000000000000000000000000000")),
        "adapter commit");
    Require(std::holds_alternative<Success>(
        SetManifestText(manifest.adapter.native_version, "1.0.0")), "adapter version");
    Require(std::holds_alternative<Success>(
        SetManifestText(manifest.adapter.parameters, "R16")), "adapter parameters");
    return manifest;
}

void TestManifest() {
    auto manifest = SampleManifest();
    manifest.segment_count = 1;
    auto& entry = manifest.segments[0];
    entry.id = 1;
    entry.uuid = NewInstanceId();
    entry.generation = 1;
    entry.kind = SegmentKind::base;
    entry.covered_sequence = 0;
    entry.node_count = 10;
    entry.file_bytes = 40960;
    entry.content_sha256 = Digest{};
    Require(std::holds_alternative<Success>(SetManifestText(
        entry.metadata.path, "segments/" + FormatUuid(entry.uuid) + "/segment.json")),
        "metadata path");
    entry.metadata.logical_bytes = 512;
    entry.metadata.physical_bytes = 512;
    manifest.live_count = 10;

    const auto size = ManifestBytes(manifest);
    Require(std::holds_alternative<std::uint64_t>(size), "manifest bytes");
    const auto bytes = std::get<std::uint64_t>(size);
    std::vector<std::byte> buffer(static_cast<std::size_t>(bytes));
    const auto encoded = EncodeManifest(manifest, buffer);
    Require(std::holds_alternative<std::uint64_t>(encoded) &&
            std::get<std::uint64_t>(encoded) == bytes, "manifest encode length");
    const auto decoded = DecodeManifest(buffer);
    Require(std::holds_alternative<Manifest>(decoded), "manifest round trip");
    if (std::holds_alternative<Manifest>(decoded)) {
        const auto& round = std::get<Manifest>(decoded);
        Require(round.generation == manifest.generation, "generation round trip");
        Require(round.segment_count == 1 && round.segments[0].node_count == 10,
                "segment round trip");
        Require(ManifestTextView(round.adapter.name) == "agent_io_native_graph",
                "adapter round trip");
        Require(round.layout.row_bytes == 4096, "layout round trip");
    }

    // A truncated buffer and an unknown field must both be rejected.
    auto short_buffer = buffer;
    short_buffer.pop_back();
    Require(std::holds_alternative<Error>(DecodeManifest(short_buffer)),
            "truncated manifest is corruption");
    std::string text(reinterpret_cast<const char*>(buffer.data()), buffer.size());
    const auto injected = text.insert(text.size() - 1, ",\"extra\":1");
    const auto injected_bytes = std::span<const std::byte>(
        reinterpret_cast<const std::byte*>(injected.data()), injected.size());
    Require(std::holds_alternative<Error>(DecodeManifest(injected_bytes)),
            "unknown manifest field is rejected");
    std::vector<std::byte> tiny(16);
    Require(std::holds_alternative<Error>(EncodeManifest(manifest, tiny)),
            "small output buffer is rejected");

    Manifest broken = manifest;
    broken.layout.row_bytes = 4000;
    Require(std::holds_alternative<Error>(ManifestBytes(broken)),
            "row_bytes must be a block multiple");
    broken = manifest;
    broken.segments[1].id = 1;
    broken.segment_count = 2;
    Require(std::holds_alternative<Error>(ManifestBytes(broken)), "duplicate segment id");
}

void TestScratch() {
    ScratchRequest request;
    request.dimension = 8;
    request.budget.total_limit = 128;
    request.budget.per_segment_limit = 64;
    request.budget.delta_row_limit = 12288;
    request.budget.workspace_bytes = 1u << 20;
    request.segment_count = 1;
    request.max_degree = 32;
    request.copy_buffer_blocks = 33;
    request.block_bytes = 4096;
    request.pq_scratch_bytes = std::uint64_t{0};
    request.navigation_scratch_bytes = 65536;
    const auto plan = ComputeScratchPlan(request);
    Require(std::holds_alternative<ScratchPlan>(plan), "scratch plan");
    if (std::holds_alternative<ScratchPlan>(plan)) {
        const auto& value = std::get<ScratchPlan>(plan);
        Require(value.total_bytes % 64 == 0, "scratch total is 64-byte aligned");
        Require(value.total_bytes > value.io_buffer_bytes, "scratch includes copy buffers");
    }
    auto tight = request;
    tight.budget.workspace_bytes = 1024;
    Require(std::holds_alternative<Error>(ComputeScratchPlan(tight)),
            "scratch larger than workspace is rejected");
    auto unknown = request;
    unknown.pq_scratch_bytes.reset();
    Require(std::holds_alternative<Error>(ComputeScratchPlan(unknown)),
            "missing upstream scratch is unsupported");
    auto oversized = request;
    oversized.segment_count = 32;
    Require(std::holds_alternative<Error>(ComputeScratchPlan(oversized)),
            "segment count beyond the view capacity is rejected");
}

void TestDeltaOnlyScratch() {
    ScratchRequest request;
    request.dimension = 8;
    request.block_bytes = 4096;
    request.delta_slots = 3;
    request.budget.total_limit = 16;
    request.budget.per_segment_limit = 16;
    request.budget.delta_row_limit = 3;
    request.budget.workspace_bytes = 512;
    const auto computed = ComputeScratchPlan(request);
    const auto* plan = std::get_if<ScratchPlan>(&computed);
    Require(plan && plan->refine_bytes == 0 && plan->pq_scratch_bytes == 0 &&
                plan->navigation_bytes == 0 && plan->io_buffer_bytes == 0 &&
                plan->shadow_table_bytes > 0 &&
                plan->candidate_array_bytes == request.delta_slots * sizeof(Neighbor),
            "delta-only scratch accounts for visible rows and results without a graph");
    request.budget.workspace_bytes = 1;
    const auto tight = ComputeScratchPlan(request);
    const auto* error = std::get_if<Error>(&tight);
    Require(error && error->code == ErrorCode::resource_exhausted,
            "delta-only scratch still enforces the workspace budget");
}

struct Fixture {
    std::filesystem::path root;
    std::filesystem::path vectors;
    std::filesystem::path ids;
    std::filesystem::path index;
    std::filesystem::path staging;
    std::vector<float> values;
    std::vector<VectorId> identifiers;
    std::uint32_t dimension = 8;
    std::uint32_t count = 256;
};

Fixture PreparePaths(const std::string& name) {
    Fixture fixture;
    fixture.root = std::filesystem::temp_directory_path() /
        ("agent_io_index_test_" + name + "_" + std::to_string(GetCurrentProcessId()));
    std::error_code error;
    std::filesystem::remove_all(fixture.root, error);
    std::filesystem::create_directories(fixture.root, error);
    fixture.vectors = fixture.root / "vectors.f32";
    fixture.ids = fixture.root / "ids.u64";
    fixture.index = fixture.root / "index";
    fixture.staging = fixture.root / "index.staging";
    return fixture;
}

Fixture Prepare(const std::string& name, std::uint64_t seed) {
    auto fixture = PreparePaths(name);
    MakeFixture(fixture.vectors, fixture.ids, fixture.count, fixture.dimension, seed,
                fixture.values, fixture.identifiers);
    return fixture;
}

FirstBuildRequest BuildRequestFor(const Fixture& fixture, std::uint32_t degree = 16) {
    FirstBuildRequest request;
    request.vectors_path = fixture.vectors;
    request.ids_path = fixture.ids;
    request.dimension = fixture.dimension;
    request.max_degree = degree;
    request.build_beam = 4;
    request.vector_count = fixture.count;
    request.staging_directory = fixture.staging;
    request.output_directory = fixture.index;
    request.build_id = "index-engine-test";
    request.native_parameters = "R16 exact-knn baseline";
    // The manifest records the base library version next to the adapter's, so a
    // first build without one is a configuration error, not a default.
    request.native_version = "test-native-1.0";
    request.min_free_disk_bytes = 0;
    return request;
}

MemoryBudget TestBudget() {
    MemoryBudget budget;
    budget.total_bytes = 96u << 20;
    budget.cache_bytes = 8u << 20;
    budget.delta_bytes = 8u << 20;
    budget.metadata_bytes = 8u << 20;
    budget.workspace_bytes = 64u << 20;
    budget.reserve_bytes = 8u << 20;
    return budget;
}

void TestBuildAndSearch(Fixture& fixture) {
    // A missing native_version must be refused before anything is written: the
    // manifest has no way to express "unknown base library".
    auto unversioned = BuildRequestFor(fixture, 32);
    unversioned.native_version.clear();
    const auto refused = RunFirstBuild(unversioned);
    Require(std::holds_alternative<Error>(refused) &&
            std::get<Error>(refused).code == ErrorCode::invalid_argument,
            "a first build without native_version is refused");
    Require(!std::filesystem::exists(fixture.staging), "a refused build creates no staging");

    auto request = BuildRequestFor(fixture, 32);
    const auto outcome = RunFirstBuild(request);
    Require(std::holds_alternative<BuildOutcome>(outcome), "first build succeeds");
    if (!std::holds_alternative<BuildOutcome>(outcome)) {
        if (std::holds_alternative<Error>(outcome))
            std::fprintf(stderr, "  build error: %s\n",
                         std::get<Error>(outcome).message.c_str());
        return;
    }
    const auto& built = std::get<BuildOutcome>(outcome);
    Require(built.published, "first build publishes CURRENT");
    Require(std::filesystem::exists(fixture.index / "CURRENT"), "CURRENT exists");
    Require(!std::filesystem::exists(fixture.staging), "staging is moved into place");

    const auto second = RunFirstBuild(request);
    Require(std::holds_alternative<Error>(second) &&
            std::get<Error>(second).code == ErrorCode::already_exists,
            "a first build refuses to overwrite an index");

    EngineOptions options;
    options.memory = TestBudget();
    options.block_bytes = 4096;
    options.max_queries = 4;
    options.max_inflight_reads = 64;
    options.direct_reads = true;
    auto engine_result = Engine::Open(fixture.index, options);
    Require(std::holds_alternative<std::unique_ptr<Engine>>(engine_result), "engine opens");
    if (!std::holds_alternative<std::unique_ptr<Engine>>(engine_result)) {
        if (std::holds_alternative<Error>(engine_result))
            std::fprintf(stderr, "  open error: %s\n",
                         std::get<Error>(engine_result).message.c_str());
        return;
    }
    auto engine = std::get<std::unique_ptr<Engine>>(std::move(engine_result));

    const auto stats = engine->Stats();
    Require(std::holds_alternative<EngineStats>(stats), "engine stats");
    if (std::holds_alternative<EngineStats>(stats))
        Require(std::get<EngineStats>(stats).live_vectors == fixture.count, "live vector count");

    {
        SearchOptions search;
        search.k = 65;
        search.candidate_limit = 80;
        const auto result = engine->Search(
            std::span<const float>(fixture.values).first(fixture.dimension), search);
        const auto* found = std::get_if<SearchResult>(&result);
        Require(found && found->neighbors.size() == 65,
                "a single disk segment can satisfy K above the default segment cap");
    }

    // Exact ground truth for a handful of queries near real points.
    std::uint64_t seed = 99;
    std::uint32_t hits = 0, total = 0;
    for (int round = 0; round < 8; ++round) {
        const std::uint32_t target = NextRandom(seed) % fixture.count;
        std::vector<float> query(fixture.dimension);
        for (std::uint32_t component = 0; component < fixture.dimension; ++component) {
            query[component] =
                fixture.values[static_cast<std::size_t>(target) * fixture.dimension + component] +
                static_cast<float>((NextUnit(seed) - 0.5) * 0.01);
        }
        std::vector<std::pair<double, VectorId>> distances;
        distances.reserve(fixture.count);
        for (std::uint32_t index = 0; index < fixture.count; ++index)
            distances.emplace_back(Distance(query.data(),
                fixture.values.data() + static_cast<std::size_t>(index) * fixture.dimension,
                fixture.dimension), fixture.identifiers[index]);
        std::partial_sort(distances.begin(), distances.begin() + 10, distances.end());
        SearchOptions search;
        search.k = 10;
        search.candidate_limit = 64;
        search.timeout = std::chrono::milliseconds(5000);
        const auto result = engine->Search(query, search);
        Require(std::holds_alternative<SearchResult>(result), "search succeeds");
        if (!std::holds_alternative<SearchResult>(result)) {
            if (std::holds_alternative<Error>(result))
                std::fprintf(stderr, "  search error: %s\n",
                             std::get<Error>(result).message.c_str());
            continue;
        }
        const auto& found = std::get<SearchResult>(result);
        Require(found.neighbors.size() == 10, "search returns K neighbours");
        Require(found.snapshot_sequence == 0, "static snapshot is zero");
        std::vector<VectorId> truth;
        for (int index = 0; index < 10; ++index) truth.push_back(distances[index].second);
        for (const auto& neighbour : found.neighbors) {
            ++total;
            hits += std::find(truth.begin(), truth.end(), neighbour.id) != truth.end() ? 1 : 0;
        }
        for (std::size_t index = 1; index < found.neighbors.size(); ++index)
            Require(found.neighbors[index - 1].squared_distance <=
                    found.neighbors[index].squared_distance + 1e-9,
                    "neighbours are sorted by exact distance");
    }
    if (total) std::printf("recall@10=%.3f (%u/%u)\n",
        static_cast<double>(hits) / total, hits, total);
    Require(total > 0 && hits * 100 >= total * 90, "small-fixture recall is at least 0.90");

    const auto stored = engine->Get(fixture.identifiers[3]);
    Require(std::holds_alternative<StoredVector>(stored), "Get returns a stored vector");
    if (std::holds_alternative<StoredVector>(stored)) {
        const auto& vector = std::get<StoredVector>(stored);
        Require(vector.id == fixture.identifiers[3] && vector.version == 0, "Get identity");
        Require(vector.values.size() == fixture.dimension, "Get dimension");
    }
    const auto missing = engine->Get(424242);
    Require(std::holds_alternative<Error>(missing) &&
            std::get<Error>(missing).code == ErrorCode::not_found, "Get unknown id");

    std::vector<float> wrong_dimension(3, 0.0f);
    SearchOptions search;
    search.k = 10;
    search.candidate_limit = 64;
    const auto bad_query = engine->Search(wrong_dimension, search);
    Require(std::holds_alternative<Error>(bad_query) &&
            std::get<Error>(bad_query).code == ErrorCode::invalid_argument,
            "dimension mismatch is rejected");
    SearchOptions bad_k;
    bad_k.k = 0;
    bad_k.candidate_limit = 64;
    std::vector<float> query(fixture.dimension, 0.0f);
    Require(std::holds_alternative<Error>(engine->Search(query, bad_k)), "K zero is rejected");
    SearchOptions over;
    over.k = 100;
    over.candidate_limit = 64;
    Require(std::holds_alternative<Error>(engine->Search(query, over)),
            "K above the candidate limit is rejected");
    SearchOptions one = search;
    one.k = 1;
    const auto nearest = engine->Search(query, one);
    const auto* nearest_result = std::get_if<SearchResult>(&nearest);
    Require(nearest_result && nearest_result->neighbors.size() == 1,
            "K=1 returns one neighbor");

    // The baseline is now writable: a durable write appended to a static index
    // must be acknowledged and survive as a new version, not be rejected.
    const auto appended = engine->Insert(1, query, WriteOptions{});
    Require(std::holds_alternative<WriteReceipt>(appended),
            "the baseline accepts a durable write");
    if (std::holds_alternative<WriteReceipt>(appended))
        Require(std::get<WriteReceipt>(appended).sequence == 1,
                "the first durable write takes sequence 1");
    Require(std::holds_alternative<StoredVector>(engine->Get(1)),
            "the durable write is readable on the baseline");
    // Stage 7 makes an explicit checkpoint work even without background
    // maintenance: the write above moves from the delta into a new segment.
    const auto checkpointed = engine->Checkpoint(std::chrono::milliseconds(5000));
    Require(std::holds_alternative<CheckpointReceipt>(checkpointed),
            "an explicit checkpoint flushes the delta");
    if (std::holds_alternative<CheckpointReceipt>(checkpointed))
        Require(std::get<CheckpointReceipt>(checkpointed).checkpoint_sequence == 1,
                "the checkpoint covers the acknowledged write");
    Require(std::holds_alternative<StoredVector>(engine->Get(1)),
            "the write stays readable across a checkpoint");

    // A second engine on the same directory must fail through the LOCK file.
    auto locked = Engine::Open(fixture.index, options);
    Require(std::holds_alternative<Error>(locked), "a second instance cannot lock the index");
    if (std::holds_alternative<Error>(locked))
        Require(std::get<Error>(locked).system_error != 0, "lock failure reports the OS error");

    Require(std::holds_alternative<Success>(engine->Close()), "engine closes");
    Require(std::holds_alternative<Error>(engine->Search(query, search)), "closed engine rejects");
}

void WriteEmptyManifest(const std::filesystem::path& empty, const Manifest& manifest) {
    std::filesystem::create_directories(empty / "manifests");
    const auto bytes = Expect(ManifestBytes(manifest), "empty manifest size");
    std::vector<std::byte> encoded(static_cast<std::size_t>(bytes));
    if (Expect(EncodeManifest(manifest, encoded), "empty manifest encodes") != bytes ||
        encoded.empty())
        return;
    CurrentRecord current;
    current.instance_id = manifest.instance_id;
    current.manifest = "manifests/manifest-1.json";
    {
        std::ofstream file(empty / current.manifest, std::ios::binary);
        file.write(reinterpret_cast<const char*>(encoded.data()),
                   static_cast<std::streamsize>(encoded.size()));
    }
    current.manifest_sha256 = Expect(HashFile(empty / current.manifest), "empty manifest hash");
    {
        std::ofstream file(empty / "CURRENT", std::ios::binary);
        file << Expect(EncodeCurrent(current), "empty CURRENT encodes");
    }
}

void TestVersionPages() {
    for (const auto block : {4096u, 8192u}) {
        const auto fixture = PreparePaths("version-pages-" + std::to_string(block));
        auto manifest = SampleManifest();
        manifest.block_bytes = manifest.layout.row_bytes = block;
        WriteEmptyManifest(fixture.index, manifest);
        EngineOptions options;
        options.block_bytes = block;
        options.memory = TestBudget();
        options.resources.min_free_disk_bytes = 0;
        const auto count = block / kVersionRecordBytes + 5;
        auto opened = Engine::Open(fixture.index, options);
        auto* engine = std::get_if<std::unique_ptr<Engine>>(&opened);
        Require(engine != nullptr, "version directory fixture opens");
        if (!engine) continue;
        for (std::uint32_t i = 1; i <= count; ++i) {
            const std::vector<float> values(manifest.dimension, static_cast<float>(i));
            Require(Expect((*engine)->Insert(i * 2, values, {}), "page insert").sequence == i,
                    "page fixture receipt is contiguous");
        }
        Require(Expect((*engine)->Checkpoint(std::chrono::seconds(10)), "page checkpoint")
                    .checkpoint_sequence == count, "all page records are on disk");
        Require(std::holds_alternative<Success>((*engine)->Close()), "page fixture closes");
        opened = Engine::Open(fixture.index, options);
        engine = std::get_if<std::unique_ptr<Engine>>(&opened);
        Require(engine != nullptr, "version directory reopens");
        if (!engine) continue;
        for (std::uint32_t i = 1; i <= count; ++i) {
            const std::vector<float> values(manifest.dimension, static_cast<float>(i));
            const auto result = (*engine)->Get(i * 2);
            const auto* stored = std::get_if<StoredVector>(&result);
            Require(stored && stored->version == i && stored->values == values,
                    "full and partial page records survive reopen");
            const auto duplicate = (*engine)->Insert(i * 2, values, {});
            const auto* error = std::get_if<Error>(&duplicate);
            Require(error && error->code == ErrorCode::already_exists,
                    "duplicate is rejected on every page");
        }
        for (const auto missing : {1u, 257u, count * 2 - 1, count * 2 + 1}) {
            const auto found = (*engine)->Get(missing);
            const auto* error = std::get_if<Error>(&found);
            Require(error && error->code == ErrorCode::not_found,
                    "missing IDs never decode padding as a record");
        }
        engine->reset();
        std::error_code error;
        std::filesystem::remove_all(fixture.root, error);
    }
}

void CheckDeltaOnlySearch(const Fixture& fixture) {
    const auto& empty = fixture.index;
    WriteEmptyManifest(empty, SampleManifest());
    EngineOptions options;
    options.memory = TestBudget();
    options.max_queries = 4;
    const std::vector<float> query(fixture.dimension, 0.0f);
    auto opened = Engine::Open(empty, options);
    Require(std::holds_alternative<std::unique_ptr<Engine>>(opened), "empty index opens");
    auto* engine = std::get_if<std::unique_ptr<Engine>>(&opened);
    if (!engine) return;

    const auto check = [&](std::uint32_t k, Sequence snapshot, std::uint64_t delta_rows,
                           bool has_disk, std::initializer_list<Neighbor> expected,
                           const char* message) {
        SearchOptions search;
        search.k = k;
        search.candidate_limit = 16;
        const auto result = (*engine)->Search(query, search);
        const auto* found = std::get_if<SearchResult>(&result);
        Require(found && found->snapshot_sequence == snapshot &&
                    found->metrics.delta_records_scanned == delta_rows &&
                    (has_disk || (found->metrics.logical_block_demands == 0 &&
                                  !found->metrics.candidate_limit_reached)) &&
                    std::equal(found->neighbors.begin(), found->neighbors.end(),
                               expected.begin(), expected.end(),
                               [](const Neighbor& left, const Neighbor& right) {
                                   return left.id == right.id && left.version == right.version &&
                                          left.squared_distance == right.squared_distance;
                               }),
                message);
    };

    check(10, 0, 0, false, {}, "empty index returns zero neighbors for positive K");
    auto values = query;
    values.front() = 1.0f;
    const auto first = (*engine)->Insert(9, values, WriteOptions{});
    Require(Expect(first, "first insert succeeds").sequence == 1, "first insert takes sequence 1");
    check(1, 1, 1, false, {{9, 1, 1.0}}, "search finds the first insert without a disk segment");

    values.front() = 3.0f;
    const auto updated = (*engine)->Upsert(9, values, WriteOptions{});
    Require(Expect(updated, "upsert succeeds").sequence == 2, "upsert takes sequence 2");
    check(1, 2, 2, false, {{9, 2, 9.0}}, "upsert hides the closer older version");

    values.front() = -3.0f;
    const auto second = (*engine)->Insert(5, values, WriteOptions{});
    Require(Expect(second, "second insert succeeds").sequence == 3, "second insert takes sequence 3");
    const std::initializer_list<Neighbor> nearest{{5, 3, 9.0}};
    const std::initializer_list<Neighbor> tied{{5, 3, 9.0}, {9, 2, 9.0}};
    check(1, 3, 3, false, nearest, "delta-only K=1 breaks a distance tie by ID");
    check(10, 3, 3, false, tied, "delta-only K above live count returns unique rows");

    Require(std::holds_alternative<Success>((*engine)->Close()), "delta-only index closes");
    opened = Engine::Open(empty, options);
    engine = std::get_if<std::unique_ptr<Engine>>(&opened);
    Require(engine != nullptr, "empty manifest reopens with its WAL");
    if (!engine) return;
    check(1, 3, 3, false, nearest, "WAL replay preserves the nearest row");
    check(10, 3, 3, false, tied, "WAL replay preserves both versions and tie order");

    const auto checkpointed = (*engine)->Checkpoint(std::chrono::milliseconds(5000));
    Require(Expect(checkpointed, "first checkpoint succeeds").checkpoint_sequence == 3,
            "first disk segment covers all confirmed writes");
    check(1, 3, 0, true, nearest, "first disk segment preserves the nearest row");
    check(10, 3, 0, true, tied, "first disk segment preserves both versions and tie order");

    values.front() = 4.0f;
    const auto mixed = (*engine)->Upsert(5, values, WriteOptions{});
    Require(Expect(mixed, "mixed-view upsert succeeds").sequence == 4,
            "mixed-view upsert takes sequence 4");
    check(10, 4, 1, true, {{9, 2, 9.0}, {5, 4, 16.0}},
          "mixed view ranks disk rows and replaces a disk version with its delta update");
    Require(std::holds_alternative<Success>((*engine)->Close()), "mixed index closes");
}

void TestDeltaOnlySearch() {
    TestDeltaOnlyScratch();
    const auto fixture = PreparePaths("delta-only");
    CheckDeltaOnlySearch(fixture);
    std::error_code error;
    std::filesystem::remove_all(fixture.root, error);
}

void TestSmallSearchBoundaries() {
    auto fixture = PreparePaths("top-k");
    EngineOptions options;
    options.memory = TestBudget();
    options.max_queries = 4;
    SearchOptions search;
    search.k = 10;
    search.candidate_limit = 16;
    std::vector<float> query(fixture.dimension, 0.0f);
    fixture.count = 2;
    {
        const std::vector<float> zeros(fixture.count * fixture.dimension, 0.0f);
        const VectorId ids[] = {20, 10};
        std::ofstream vectors(fixture.vectors, std::ios::binary | std::ios::trunc);
        vectors.write(reinterpret_cast<const char*>(zeros.data()),
                      static_cast<std::streamsize>(zeros.size() * sizeof(float)));
        std::ofstream identifiers(fixture.ids, std::ios::binary | std::ios::trunc);
        identifiers.write(reinterpret_cast<const char*>(ids), sizeof(ids));
    }
    Require(std::holds_alternative<BuildOutcome>(RunFirstBuild(BuildRequestFor(fixture))),
            "two-row index builds");
    auto opened = Engine::Open(fixture.index, options);
    Require(std::holds_alternative<std::unique_ptr<Engine>>(opened), "two-row index opens");
    if (auto* engine = std::get_if<std::unique_ptr<Engine>>(&opened)) {
        std::vector<Result<SearchResult>> results(4);
        std::vector<std::jthread> workers;
        for (auto& result : results) {
            workers.emplace_back([&, target = &result] {
                *target = (*engine)->Search(query, search);
            });
        }
        workers.clear();
        for (const auto& result : results) {
            const auto* found = std::get_if<SearchResult>(&result);
            Require(found && found->neighbors.size() == 2 &&
                        found->neighbors[0].id == 10 && found->neighbors[1].id == 20 &&
                        found->neighbors[0].squared_distance == 0 &&
                        found->neighbors[1].squared_distance == 0,
                    "concurrent K above live count returns both tied rows in ID order");
        }
        query.front() = (std::numeric_limits<float>::quiet_NaN)();
        const auto invalid = (*engine)->Search(query, search);
        const auto* failure = std::get_if<Error>(&invalid);
        Require(failure && failure->code == ErrorCode::invalid_argument,
                "nonfinite query values are rejected");
        Require(std::holds_alternative<Success>((*engine)->Close()), "two-row index closes");
    }
    std::error_code error;
    std::filesystem::remove_all(fixture.root, error);
}

void TestSearchGraphRowLayouts() {
    struct Case {
        std::uint32_t dimension;
        std::uint32_t row_blocks;
        std::uint32_t batch_limit;
    };
    for (const auto layout : {Case{8, 1, 16}, Case{1024, 2, 16}, Case{4096, 5, 4}}) {
        auto fixture = PreparePaths("row-layout-" + std::to_string(layout.dimension));
        fixture.dimension = layout.dimension;
        fixture.count = 64;
        fixture.values.resize(static_cast<std::size_t>(fixture.count) * fixture.dimension);
        fixture.identifiers.resize(fixture.count);
        for (std::uint32_t node = 0; node < fixture.count; ++node) {
            fixture.identifiers[node] = 3000u + node;
            fixture.values[static_cast<std::size_t>(node + 1) * fixture.dimension - 1] =
                static_cast<float>(node * 10);
        }
        {
            std::ofstream vectors(fixture.vectors, std::ios::binary);
            const auto bytes = std::as_bytes(std::span(fixture.values));
            vectors.write(reinterpret_cast<const char*>(bytes.data()),
                          static_cast<std::streamsize>(bytes.size()));
            std::ofstream ids(fixture.ids, std::ios::binary);
            const auto id_bytes = std::as_bytes(std::span(fixture.identifiers));
            ids.write(reinterpret_cast<const char*>(id_bytes.data()),
                      static_cast<std::streamsize>(id_bytes.size()));
            Require(vectors.good() && ids.good(), "write the graph row fixture");
        }
        const auto built = RunFirstBuild(BuildRequestFor(fixture));
        const auto* outcome = std::get_if<BuildOutcome>(&built);
        Require(outcome && outcome->published && outcome->artifacts.file_bytes ==
                    static_cast<std::uint64_t>(fixture.count) * layout.row_blocks * 4096,
                "first build publishes the requested row layout");
        if (outcome && outcome->published) {
            for (const auto backend : {IoBackend::synchronous, IoBackend::windows_iocp}) {
                EngineOptions options;
                options.memory = TestBudget();
                options.max_inflight_reads = layout.batch_limit;
                options.io_backend = backend;
                options.max_prefetch_reads = 2;
                options.read_scheduling.demand_reserve = 1;
                auto opened = Engine::Open(fixture.index, options);
                auto* engine = std::get_if<std::unique_ptr<Engine>>(&opened);
                Require(engine != nullptr, "open the row layout with the selected backend");
                if (!engine) continue;

                SearchOptions search;
                search.k = 1;
                search.candidate_limit = 8;
                search.prefetch_blocks = backend == IoBackend::windows_iocp ? 2 : 0;
                std::vector<float> query(fixture.dimension);
                // The 32 seeds for 64 nodes are the even IDs. Row 1 can only
                // enter the results through a neighbour of a visited row.
                for (const std::uint32_t node : {0u, 1u}) {
                    query.back() = static_cast<float>(node * 10 + 1);
                    const auto result = (*engine)->Search(query, search);
                    if (const auto* error = std::get_if<Error>(&result))
                        std::fprintf(stderr, "  graph row search: %s\n", error->message.c_str());
                    const auto* found = std::get_if<SearchResult>(&result);
                    Require(found && found->neighbors.size() == 1 &&
                                found->neighbors[0].id == fixture.identifiers[node] &&
                                found->neighbors[0].version == 0 &&
                                found->neighbors[0].squared_distance == 1.0,
                            node == 0 ? "search scores the complete entry row" :
                                        "search scores a complete unseeded neighbour row");
                    // The single base segment makes every query demand a graph block.
                    // Even the minimum path reads 32 seeds, one expansion row and
                    // one refinement row.
                    Require(found && found->metrics.logical_block_demands >= 34u * layout.row_blocks &&
                                found->metrics.logical_block_demands % layout.row_blocks == 0,
                            "block demands include whole rows for seeds, traversal and refinement");
                }
                if (backend == IoBackend::windows_iocp && layout.row_blocks > 1) {
                    const auto result = (*engine)->Stats();
                    const auto* stats = std::get_if<EngineStats>(&result);
                    Require(stats && stats->prefetch_submitted > 0 && stats->prefetch_consumed > 0,
                            "IOCP prefetches blocks for a subsequent multi-block neighbour");
                }
            }
        }
        std::error_code error;
        std::filesystem::remove_all(fixture.root, error);
    }
}

void TestBuildRejections() {
    auto fixture = Prepare("reject", 7);
    auto request = BuildRequestFor(fixture, 32);

    auto duplicate = request;
    duplicate.ids_path = fixture.root / "duplicate.u64";
    {
        std::vector<VectorId> ids(fixture.count, 5);
        std::ofstream out(duplicate.ids_path, std::ios::binary | std::ios::trunc);
        out.write(reinterpret_cast<const char*>(ids.data()),
                  static_cast<std::streamsize>(ids.size() * sizeof(VectorId)));
    }
    const auto duplicate_result = RunFirstBuild(duplicate);
    Require(std::holds_alternative<Error>(duplicate_result) &&
            std::get<Error>(duplicate_result).code == ErrorCode::invalid_argument,
            "duplicate IDs are rejected");

    auto short_vectors = request;
    short_vectors.vectors_path = fixture.root / "short.f32";
    {
        std::ofstream out(short_vectors.vectors_path, std::ios::binary | std::ios::trunc);
        const float value = 0.0f;
        out.write(reinterpret_cast<const char*>(&value), sizeof(value));
    }
    Require(std::holds_alternative<Error>(RunFirstBuild(short_vectors)),
            "a short vector file is rejected");

    auto nested = request;
    nested.staging_directory = fixture.index / "staging";
    Require(std::holds_alternative<Error>(RunFirstBuild(nested)),
            "staging inside the output is rejected");

    auto bad_hash = request;
    bad_hash.vectors_sha256 = std::string(64, '0');
    Require(std::holds_alternative<Error>(RunFirstBuild(bad_hash)),
            "input hash mismatch is rejected");

    std::error_code error;
    std::filesystem::remove_all(fixture.root, error);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--delta-only-search") {
        TestDeltaOnlySearch();
        std::printf("checks=%d failures=%d\n", g_checks, g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    if (argc == 2 && std::string_view(argv[1]) == "--graph-row-layouts") {
        TestSearchGraphRowLayouts();
        std::printf("checks=%d failures=%d\n", g_checks, g_failures);
        return g_failures == 0 ? 0 : 1;
    }
    TestManifest();
    TestScratch();
    auto fixture = Prepare("build", 20261121);
    TestBuildAndSearch(fixture);
    std::error_code error;
    std::filesystem::remove_all(fixture.root, error);
    TestDeltaOnlySearch();
    TestVersionPages();
    TestSmallSearchBoundaries();
    TestSearchGraphRowLayouts();
    TestBuildRejections();
    std::printf("checks=%d failures=%d\n", g_checks, g_failures);
    return g_failures == 0 ? 0 : 1;
}
