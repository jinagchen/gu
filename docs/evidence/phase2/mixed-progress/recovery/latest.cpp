// Test-only process. The caller supplies an independent copy as cwd.
#include "config.hpp"
#include <fstream>
#include <iostream>
using namespace agent_io;
template<class T> T take(Result<T> result) {
    if (const auto* e = std::get_if<Error>(&result)) throw std::runtime_error(e->message);
    return std::get<T>(std::move(result));
}
int main() try {
    const auto config = bench_cli::ReadConfig(std::filesystem::absolute("run-config.json"));
    std::ifstream input("latest.txt"), data(config.updates, std::ios::binary);
    Sequence last, version;
    VectorId fresh, id;
    unsigned count, row;
    if (!(input >> last >> fresh >> count) || !count || !last) return 2;
    auto engine = take(Engine::Open(config.directory, config.engine));
    const auto s = take(engine->Stats());
    if (s.published_sequence != last || s.compact_delta) return 3;
    std::cout << "prefix " << last << ' ' << s.checkpoint_sequence << '\n';
    std::vector<float> values(config.dimension);
    const auto bytes = values.size() * sizeof(float);
    for (unsigned i = 0; i < count; ++i) {
        if (!(input >> id >> version >> row)) return 4;
        data.seekg(row * bytes);
        if (!data.read(reinterpret_cast<char*>(values.data()), bytes)) return 5;
        const auto stored = take(engine->Get(id));
        if (stored.version != version || stored.values != values || stored.snapshot_sequence != last) return 6;
        std::cout << "verified " << id << ' ' << version << ' ' << row << '\n';
    }
    const auto ack = take(engine->Insert(fresh, values, {}));
    if (ack.id != fresh || ack.sequence != last + 1) return 7;
    std::cout << "insert " << ack.id << ' ' << ack.sequence << '\n';
    take(engine->Close());
    engine = take(Engine::Open(config.directory, config.engine));
    const auto x = take(engine->Get(fresh));
    if (x.version != last + 1 || x.values != values) return 8;
    take(engine->Close());
    std::cout << "reopened " << x.version << std::endl;
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << std::endl;
    return 9;
}
