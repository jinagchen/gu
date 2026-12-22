#include "recover.hpp"

#include <chrono>
#include <charconv>
#include <cstdio>
#include <fstream>

namespace agent_io::bench_cli {
namespace {

template<class T>
T Take(Result<T> result) {
    if (const auto* error = std::get_if<Error>(&result)) throw ConfigError(error->message);
    return std::get<T>(std::move(result));
}

std::uint64_t Number(const boost::json::value& value) {
    const auto& string = value.as_string();
    std::uint64_t number = 0;
    const auto end = string.data() + string.size();
    const auto parsed = std::from_chars(string.data(), end, number);
    if (parsed.ec != std::errc{} || parsed.ptr != end)
        throw ConfigError("Invalid decimal field in the recovery ledger");
    return number;
}

}  // namespace

void CheckRecovery(const Config& config, const std::filesystem::path& expected) {
    using boost::json::object;
    std::ifstream ledger(expected, std::ios::binary);
    std::ifstream payloads(config.updates, std::ios::binary | std::ios::ate);
    if (!ledger || !payloads) throw ConfigError("Cannot open the recovery input");
    const auto end = payloads.tellg();
    const auto stride = std::uint64_t{config.dimension} * 4;
    if (end < 0 || static_cast<std::uint64_t>(end) % stride)
        throw ConfigError("Invalid recovery payload size");
    const auto payload_rows = static_cast<std::uint64_t>(end) / stride;
    std::string line;
    if (!std::getline(ledger, line) || line.size() > 512)
        throw ConfigError("Missing recovery ledger header");
    const auto latest = Number(boost::json::parse(line).as_object().at("latest_sequence"));
    if (latest == UINT64_MAX) throw ConfigError("The write sequence is exhausted");
    const auto started = std::chrono::steady_clock::now();
    auto engine = Take(Engine::Open(config.directory, config.engine));
    const auto open_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now() - started).count();
    const auto stats = Take(engine->Stats());
    if (latest != stats.published_sequence)
        throw ConfigError("Recovered sequence disagrees with the success receipts");
    std::vector<float> values(config.dimension);
    VectorId prior_id = 0;
    std::uint64_t checked = 0;
    while (std::getline(ledger, line)) {
        if (line.size() > 512) throw ConfigError("Recovery ledger row is too large");
        const auto row = boost::json::parse(line).as_object();
        const auto id = Number(row.at("id"));
        const auto sequence = Number(row.at("sequence"));
        const auto payload_row = Number(row.at("payload_row"));
        if (id <= prior_id || sequence == 0 || sequence > latest || payload_row >= payload_rows)
            throw ConfigError("Invalid recovery ledger row");
        payloads.seekg(static_cast<std::streamoff>(payload_row * stride));
        if (!payloads.read(reinterpret_cast<char*>(values.data()), stride))
            throw ConfigError("Cannot read expected recovery payload");
        const auto stored = Take(engine->Get(id));
        if (stored.version != sequence || stored.values != values)
            throw ConfigError("Recovered vector disagrees with the latest success receipt");
        prior_id = id;
        ++checked;
    }
    if (!ledger.eof() || (latest != 0 && checked == 0))
        throw ConfigError("Recovery ledger is missing confirmed writes");
    std::optional<Sequence> continued;
    if (checked) {
        continued = Take(engine->Upsert(prior_id, values, {})).sequence;
        if (*continued != latest + 1)
            throw ConfigError("Recovered engine did not resume at the next sequence");
    }
    const auto final = Take(engine->Stats());
    Take(engine->Close());
    const object report{{"compact_requested", config.engine.compact_delta},
                        {"compact_effective", final.compact_delta}, {"cold_rows", final.compact_cold_rows},
                        {"build_ns", final.compact_build_ns}, {"peak", final.compact_peak},
                        {"bound", final.compact_bound}, {"refused", final.compact_refused},
                        {"failed", final.compact_failed}, {"mismatch", final.compact_mismatch},
                        {"open_ns", std::to_string(open_ns)},
                        {"latest_sequence", std::to_string(latest)},
                        {"checked_latest_ids", std::to_string(checked)},
                        {"continued_sequence", continued ?
                            boost::json::value(std::to_string(*continued)) : boost::json::value(nullptr)}};
    // The continuation may already be durable. Report output failure before
    // returning success, even when the CRT buffers the entire JSON line.
    const auto line_out = boost::json::serialize(report) + '\n';
    if (std::fwrite(line_out.data(), 1, line_out.size(), stdout) != line_out.size() ||
        std::fflush(stdout) != 0 || std::ferror(stdout))
        throw ConfigError("Cannot write recovery report after engine close; check the WAL before retrying");
}

}  // namespace agent_io::bench_cli
