#pragma once

// Single-run CLI only. No pointer to this synchronous context crosses an I/O boundary.
#include "agent_io/engine.hpp"
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <string_view>

namespace agent_io::observation {
using U = std::uint64_t;
using Clock = std::chrono::steady_clock;
inline U Now() noexcept {
    return static_cast<U>(std::chrono::duration_cast<std::chrono::nanoseconds>(
        Clock::now().time_since_epoch()).count());
}
inline std::atomic<U> origin{0};
inline bool enabled = false, detail = false;  // Set before creating any threads.
inline std::atomic<unsigned> streams{0}, dropped{0};

// Each worker and the maintenance coordinator have separate streams. The CLI
// reserves 16 KiB per stream including stdio, TLS and formatting overhead.
struct Stream {
    std::FILE* file = nullptr;
    explicit Stream(const char* prefix = "observation") noexcept {
        char name[48];
        std::snprintf(name, sizeof name, "%s-%u.csv", prefix, streams.fetch_add(1));
        if (fopen_s(&file, name, "wx") != 0) file = nullptr;
    }
    ~Stream() {
        if (file && std::fclose(file)) ++dropped;
    }
};
inline thread_local QueryMetrics demand;
inline void RecordDemand(U id) noexcept {
    thread_local Stream stream("demand");
    if (!stream.file) { ++dropped; return; }
    const auto& d = demand;
    if (std::fprintf(stream.file, "%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu\n",
        id, d.logical_block_demands, d.cache_hits, d.cache_misses, d.disk_delta_rows,
        d.scanned_rows, d.scanned_segments, d.graph_segments, d.refine_demands,
        d.version_demands) < 0) ++dropped;
}
inline void RecordResources(U ns, U cpu, const EngineStats& s) noexcept {
    thread_local Stream stream("resources");
    if (!stream.file) { ++dropped; return; }
    if (std::fprintf(stream.file, "%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu\n",
        ns, cpu, s.memory_accounted_bytes, s.cache_resident_bytes, s.delta_resident_bytes,
        s.compact_bytes, s.compact_peak, s.compact_old_peak, s.compact_built, s.compact_build_ns,
        s.compact_refused, s.compact_unsupported, s.compact_failed, s.compact_cancelled,
        s.compact_mismatch, s.compact_bound) < 0) ++dropped;
}
enum Phase { admission, lock, base, incremental, refine, delta, versions, append, sync,
             publish, background, phases };
struct Metric {
    U ns = 0, hits = 0, shared = 0, issued = 0, bytes = 0, dispatch_ns = 0;
};
struct Event {
    std::array<Metric, phases> metrics{};
    Phase phase = admission;
    U since = 0, start = 0, seq = 0, checkpoint = 0, pending = 0, reclaimed = 0;
    U input = 0, output = 0, requested = 0, granted = 0, stage = 0, retired = 0;
    U workspace = 0, available = 0;
    std::array<U, 16> rows{};
    unsigned count = 0;
    const char* reason = "ok";
    void Step(Phase next) noexcept {
        const auto now = Now();
        metrics[phase].ns += now - since;
        since = now;
        phase = next;
    }
};
inline thread_local Event* active = nullptr;
inline void Step(Phase next) noexcept {
    if (active) active->Step(next);
}
inline Metric* Current() noexcept {
    return active && detail ? &active->metrics[active->phase] : nullptr;
}

struct Scope {
    Event event;
    const char* kind;
    U ordinal;
    Scope(const char* type, U id = 0) noexcept : kind(type), ordinal(id) {
        active = &event;
        event.start = event.since = Now();
    }
    void Failure(std::string_view text) noexcept {
        if (text.find("No eligible segment pair fits the maintenance") == 0)
            event.reason = "no_pair";
        else if (text.find("workspace is unavailable") != text.npos)
            event.reason = "workspace_busy";
        else if (text.find("disk segment budget") != text.npos)
            event.reason = "slots";
        else event.reason = "failure";
    }
    ~Scope() noexcept {
        event.Step(admission);
        active = nullptr;
        const auto zero = origin.load();
        if (!zero || event.start < zero) return;
        thread_local Stream stream;
        auto* out = stream.file;
        if (!out) {
            ++dropped;
            return;
        }
        std::fprintf(out, "%s,%llu,%s", kind, ordinal, event.reason);
        for (auto value : {event.start - zero, event.since - zero, event.seq, event.checkpoint,
                           event.pending, event.retired, event.reclaimed, event.input, event.output,
                           event.requested, event.granted, event.stage, event.workspace, event.available})
            std::fprintf(out, ",%llu", value);
        std::fputc(',', out);
        for (unsigned i = 0; i < event.count; ++i)
            std::fprintf(out, "%s%llu", i ? ":" : "", event.rows[i]);
        if (detail) {
            for (const auto& m : event.metrics)
                std::fprintf(out, ",%llu,%llu,%llu,%llu,%llu,%llu",
                             m.ns, m.hits, m.shared, m.issued, m.bytes, m.dispatch_ns);
        }
        std::fputc('\n', out);
        if (std::ferror(out)) ++dropped;
    }
};
}  // namespace agent_io::observation
