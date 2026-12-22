// Diagnostic only: disposable checkpoint clone without WAL tail, no write calls.
#include "config.hpp"
#include <chrono>
#include <cstdio>
#include <fstream>
#include <thread>

namespace {
using namespace agent_io;
template<class T> T take(Result<T> value) {
    if (auto* error = std::get_if<Error>(&value)) throw std::runtime_error(error->message);
    return std::get<T>(std::move(value));
}
}

int main(int argc, char** argv) try {
    using namespace agent_io;
    using namespace std::chrono_literals;
    if (argc != 3) return 2;
    auto cfg = bench_cli::ReadConfig(std::filesystem::absolute("run-config.json"));
    cfg.engine.compact_delta = std::string_view(argv[1]) == "on";
    // This experiment must hold the exact checkpoint for both arms. No WAL
    // tail or maintenance publisher. Cold rebuild still runs in query budget.
    cfg.engine.rebuild_memory.reset();
    const auto snapshot = std::stoull(argv[2]);
    auto engine = take(Engine::Open(cfg.directory, cfg.engine));
    const auto initial = take(engine->Stats());
    if (initial.published_sequence != snapshot || initial.checkpoint_sequence != snapshot)
        throw std::runtime_error("wrong checkpoint or WAL tail");
    const auto until = std::chrono::steady_clock::now() + 30s;
    while (cfg.engine.compact_delta && take(engine->Stats()).compact_bound + 1 < initial.active_disk_segments) {
        if (std::chrono::steady_clock::now() >= until) throw std::runtime_error("incomplete cold rebuild");
        std::this_thread::sleep_for(5ms);
    }
    std::ifstream input(cfg.queries, std::ios::binary);
    std::vector<float> query(cfg.dimension);
    for (unsigned i = 0; i < 512; ++i) {
        if (!input.read(reinterpret_cast<char*>(query.data()), cfg.dimension * 4LL)) return 3;
        auto r = take(engine->Search(query, cfg.benchmark.search));
        if (r.snapshot_sequence != snapshot || r.view_generation != initial.view_generation ||
            r.neighbors.size() != 10) throw std::runtime_error("changed view or incomplete search");
        std::printf("%u,%llu,%llu,%llu,%llu", i, r.snapshot_sequence, r.metrics.disk_delta_rows,
                    r.metrics.scanned_rows, r.metrics.logical_block_demands);
        for (const auto& n : r.neighbors) std::printf(",%llu:%llu", n.id, n.version);
        std::puts("");
    }
    take(engine->Close());
    return std::fflush(stdout) || std::ferror(stdout) ? 4 : 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "%s\n", e.what());
    return 1;
}
