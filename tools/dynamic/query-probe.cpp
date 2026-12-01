// Query probe: open an index, run a few query rows, print what the engine
// answered. Used when a measured run disagrees with an independently computed
// answer and the difference has to be attributed to a segment or a generation.

#include "agent_io/engine.hpp"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace {

using namespace agent_io;

MemoryBudget Partitions(std::uint64_t total) {
    MemoryBudget budget{};
    budget.total_bytes = total;
    budget.cache_bytes = total * 30 / 100;
    budget.delta_bytes = total / 5;
    budget.metadata_bytes = total / 5;
    budget.workspace_bytes = total * 25 / 100;
    budget.reserve_bytes = total - budget.cache_bytes - budget.delta_bytes -
                           budget.metadata_bytes - budget.workspace_bytes;
    return budget;
}

std::vector<float> ReadQueries(const std::filesystem::path& path, std::uint32_t dimension) {
    std::ifstream input(path, std::ios::binary);
    std::vector<float> values;
    if (!input) return values;
    input.seekg(0, std::ios::end);
    const auto end = input.tellg();
    if (end <= 0 || dimension == 0) return values;
    const auto bytes = static_cast<std::uint64_t>(end);
    if (bytes % (std::uint64_t{dimension} * sizeof(float)) != 0) return values;
    input.seekg(0);
    values.resize(static_cast<std::size_t>(bytes / sizeof(float)));
    if (!input.read(reinterpret_cast<char*>(values.data()), static_cast<std::streamsize>(bytes)))
        values.clear();
    return values;
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    std::filesystem::path index;
    std::filesystem::path queries;
    std::uint32_t dimension = 128;
    std::uint32_t k = 10;
    std::uint32_t candidate_limit = 128;
    std::vector<std::uint64_t> rows;
    for (int arg = 1; arg + 1 < argc; arg += 2) {
        const std::wstring name = argv[arg];
        const std::wstring value = argv[arg + 1];
        if (name == L"--index") index = value;
        else if (name == L"--queries") queries = value;
        else if (name == L"--dimension") dimension = static_cast<std::uint32_t>(std::stoul(value));
        else if (name == L"--k") k = static_cast<std::uint32_t>(std::stoul(value));
        else if (name == L"--candidates") candidate_limit = static_cast<std::uint32_t>(std::stoul(value));
        else if (name == L"--rows") {
            std::wstring text = value;
            std::size_t begin = 0;
            while (begin <= text.size()) {
                const auto end = text.find(L',', begin);
                rows.push_back(std::stoull(text.substr(begin, end - begin)));
                if (end == std::wstring::npos) break;
                begin = end + 1;
            }
        }
    }
    if (index.empty() || queries.empty() || rows.empty()) {
        std::fprintf(stderr, "usage: query_probe --index DIR --queries FILE --rows 1,2,3 "
                             "[--dimension 128] [--k 10]\n");
        return 2;
    }
    const auto values = ReadQueries(queries, dimension);
    if (values.empty()) {
        std::fprintf(stderr, "cannot read queries\n");
        return 2;
    }
    EngineOptions options;
    options.memory = Partitions(std::uint64_t{256} << 20);
    options.rebuild_memory = Partitions(std::uint64_t{256} << 20);
    options.resources.background_workspace_bytes = std::uint64_t{63} << 20;
    options.io_backend = IoBackend::windows_iocp;
    options.cache_policy = CachePolicy::clock;
    auto engine = Engine::Open(index, options);
    if (const auto* error = std::get_if<Error>(&engine)) {
        std::fprintf(stderr, "open failed: %s\n", error->message.c_str());
        return 1;
    }
    auto& opened = *std::get<std::unique_ptr<Engine>>(engine);
    const auto stats = opened.Stats();
    if (std::holds_alternative<EngineStats>(stats)) {
        const auto& value = std::get<EngineStats>(stats);
        std::printf("index: live=%llu published=%llu checkpoint=%llu generation=%llu\n",
                    static_cast<unsigned long long>(value.live_vectors),
                    static_cast<unsigned long long>(value.published_sequence),
                    static_cast<unsigned long long>(value.checkpoint_sequence),
                    static_cast<unsigned long long>(value.view_generation));
    }
    for (const auto row : rows) {
        if (row >= values.size() / dimension) {
            std::printf("row %llu: outside the query file\n", static_cast<unsigned long long>(row));
            continue;
        }
        SearchOptions search;
        search.k = k;
        search.candidate_limit = candidate_limit;
        search.prefetch_blocks = 4;
        const std::span<const float> query(values.data() + row * dimension, dimension);
        auto result = opened.Search(query, search);
        if (const auto* error = std::get_if<Error>(&result)) {
            std::printf("row %llu: error %s\n", static_cast<unsigned long long>(row),
                        error->message.c_str());
            continue;
        }
        const auto& found = std::get<SearchResult>(result);
        std::printf("row %llu: snapshot=%llu generation=%llu neighbors=%zu\n",
                    static_cast<unsigned long long>(row),
                    static_cast<unsigned long long>(found.snapshot_sequence),
                    static_cast<unsigned long long>(found.view_generation),
                    found.neighbors.size());
        for (const auto& neighbor : found.neighbors)
            std::printf("  %llu v%llu %.6f\n",
                        static_cast<unsigned long long>(neighbor.id),
                        static_cast<unsigned long long>(neighbor.version),
                        neighbor.squared_distance);
    }
    return 0;
}
