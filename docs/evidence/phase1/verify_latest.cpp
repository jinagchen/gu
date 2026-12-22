// Separate post-failure probe, run ONLY on a disposable copy. Never issues a write.
#include "config.hpp"

#include <charconv>
#include <cstdio>
#include <fstream>

namespace {
using namespace agent_io;

template<class T> T take(Result<T> item) {
    if (auto* error = std::get_if<Error>(&item)) throw std::runtime_error(error->message);
    return std::get<T>(std::move(item));
}

std::uint64_t number(const boost::json::value& item) {
    const auto& text = item.as_string();
    const char* end = text.data() + text.size();
    std::uint64_t n = 0;
    const auto result = std::from_chars(text.data(), end, n);
    if (result.ec != std::errc{} || result.ptr != end) throw std::runtime_error("Bad number");
    return n;
}
} // namespace

int main() try {
    using namespace agent_io;
    const auto cfg = bench_cli::ReadConfig(std::filesystem::absolute("run-config.json"));
    std::ifstream input("latest-receipts.jsonl", std::ios::binary);
    std::ifstream updates(cfg.updates, std::ios::binary | std::ios::ate);
    const auto width = static_cast<std::streamsize>(cfg.dimension) * 4;
    const std::streamoff size = updates.tellg();
    std::string line;
    if (!std::getline(input, line) || !updates || width <= 0 || size <= 0 || size % width)
        throw std::runtime_error("Bad ledger or updates");
    const auto latest = number(boost::json::parse(line).as_object().at("latest_sequence"));
    auto engine = take(Engine::Open(cfg.directory, cfg.engine));
    if (take(engine->Stats()).published_sequence != latest)
        throw std::runtime_error("Wrong latest sequence");
    std::vector<float> expected(cfg.dimension);
    std::uint64_t previous = 0, count = 0;
    while (std::getline(input, line)) {
        const auto row = boost::json::parse(line).as_object();
        const auto id = number(row.at("id"));
        const auto version = number(row.at("sequence"));
        const auto index = number(row.at("payload_row"));
        if (id <= previous || !version || version > latest ||
            index >= static_cast<std::uint64_t>(size / width))
            throw std::runtime_error("Invalid ID, version or payload row");
        updates.seekg(static_cast<std::streamoff>(index) * width);
        if (!updates.read(reinterpret_cast<char*>(expected.data()), width))
            throw std::runtime_error("Truncated update");
        const auto stored = take(engine->Get(id));
        if (stored.version != version || stored.values != expected)
            throw std::runtime_error("Mismatch: " + std::to_string(id));
        previous = id;
        ++count;
    }
    if (!count || !input.eof()) throw std::runtime_error("Incomplete ledger");
    take(engine->Close());
    std::printf("{\"latest_sequence\":%llu,\"checked_latest_ids\":%llu,"
                "\"continued_sequence\":null,\"purpose\":\"get_only\"}\n", latest, count);
    return std::fflush(stdout) || std::ferror(stdout) ? 1 : 0;
} catch (const std::exception& e) {
    std::fprintf(stderr, "%s\n", e.what());
    return 1;
}
