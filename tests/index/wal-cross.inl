// Child entry points for wal-cross.py. Only the parent opens the transcript
// for writing. It waits for process exit before inspecting the index bytes.
namespace wal_cross {
using namespace std::chrono_literals;
constexpr VectorId X = 940001, Y = 940002, Z = 940003;
const std::vector<float> old_x(8, 100), new_x(8, -100), y(8, 99), z(8, -99);

void Check(bool ok, const char* what) {
    if (!ok) throw std::runtime_error(what);
}

template<class T> T Value(Result<T> result) {
    if (const auto* e = AsError(result)) throw std::runtime_error(e->message);
    return std::get<T>(std::move(result));
}

// In particular, the K marker must survive TerminateProcess. The stdout
// handle is a separate parent-owned file, never routed through NativeIo.
void Persist() {
    std::cout.flush();
    Check(std::cout.good() && FlushFileBuffers(GetStdHandle(STD_OUTPUT_HANDLE)), "transcript flush");
}

struct Injection {
    bool armed = false, kill = false;
    unsigned writes = 0, hits = 0;
    HANDLE tail = INVALID_HANDLE_VALUE;
    HANDLE target = INVALID_HANDLE_VALUE;
    std::uint64_t file_id = 0;
};
thread_local Injection injection;

std::uint64_t FileId(HANDLE file) {
    BY_HANDLE_FILE_INFORMATION info{};
    if (!GetFileInformationByHandle(file, &info)) return 0;
    return (std::uint64_t{info.nFileIndexHigh} << 32) | info.nFileIndexLow;
}

BOOL WINAPI ObserveWrite(HANDLE file, LPCVOID data, DWORD bytes, LPDWORD done, LPOVERLAPPED io) {
    auto& s = injection;
    if (s.armed) ++s.writes;
    const auto ok = WriteFile(file, data, bytes, done, io);
    if (!ok || !done || *done != bytes || bytes != 104 || io) return ok;
    const auto decoded = DecodeWalFrame({static_cast<const std::byte*>(data), bytes}, 8, 104);
    const auto* f = std::get_if<DecodedWalFrame>(&decoded);
    if (!f || f->status != WalDecodeStatus::complete || f->consumed_bytes != bytes) return ok;
    const auto identity = FileId(file);
    if (!s.armed && f->sequence == 2 && f->id == Y && f->operation == WalOperation::insert) {
        s.tail = file;
        s.file_id = identity;
    }
    LARGE_INTEGER size{};
    if (s.armed && s.writes == 1 && file == s.tail && identity && identity == s.file_id &&
        f->sequence == 3 && f->id == X && f->operation == WalOperation::upsert &&
        std::ranges::equal(f->payload, std::as_bytes(std::span(new_x))) &&
        GetFileSizeEx(file, &size) && size.QuadPart == 64 + 2 * 104) {
        s.target = file;
        std::cout << "append " << identity << ' ' << f->sequence << ' ' << f->id << " upsert "
                  << bytes << ' ' << *done << ' ' << size.QuadPart << '\n';
    }
    return ok;
}

BOOL WINAPI ObserveFlush(HANDLE file) {
    auto& s = injection;
    if (!s.armed || file != s.target || FileId(file) != s.file_id || s.writes != 1 || s.hits)
        return FlushFileBuffers(file);
    ++s.hits;
    if (!s.kill) {
        std::cout << "hit F " << s.hits << ' ' << s.file_id << " before_return_false " << ERROR_WRITE_FAULT << '\n';
        Persist();
        SetLastError(ERROR_WRITE_FAULT);
        return FALSE;
    }
    if (!FlushFileBuffers(file)) return FALSE;
    std::cout << "hit K " << s.hits << ' ' << s.file_id << " after_real_flush_before_return 73\n";
    Persist();
    TerminateProcess(GetCurrentProcess(), 73);
    std::abort(); // Never acknowledge a K write if termination fails.
}

void Observe(Engine& engine, bool enabled, bool recovering) {
    const auto deadline = std::chrono::steady_clock::now() + 5s;
    for (;;) {
        const auto stats = Value(engine.Stats());
        if (!enabled || !recovering || stats.compact_bound || std::chrono::steady_clock::now() >= deadline) {
            std::cout << "stats " << enabled << ' ' << stats.compact_delta << ' ' << stats.published_sequence
                      << ' ' << stats.checkpoint_sequence << ' ' << stats.view_generation << ' '
                      << stats.active_disk_segments << ' ' << stats.compact_built << ' ' << stats.compact_bound
                      << ' ' << stats.compact_cold_rows << ' ' << stats.compact_bytes << ' ' << stats.live_vectors << '\n';
            Check(stats.compact_delta == enabled && stats.compact_bound == unsigned(enabled), "binding");
            break;
        }
        std::this_thread::sleep_for(1ms);
    }
    for (const auto* query : {&old_x, &new_x}) {
        const auto result = Value(engine.Search(*query, {}));
        const auto& m = result.metrics;
        std::cout << "search " << query->front() << ' ' << result.snapshot_sequence << ' ' << result.view_generation
                  << ' ' << m.disk_delta_rows << ' ' << m.scanned_rows << ' ' << m.scanned_segments
                  << ' ' << m.graph_segments << ' ' << m.logical_block_demands << '\n';
        for (const auto& n : result.neighbors)
            std::cout << "neighbor " << n.id << ' ' << n.version << ' ' << n.squared_distance << '\n';
    }
}

void Read(Engine& engine, VectorId id) {
    const auto value = Value(engine.Get(id));
    std::cout << "get " << value.id << ' ' << value.version << ' ' << value.snapshot_sequence;
    for (float v : value.values) std::cout << ' ' << v;
    std::cout << '\n';
}

void Insert(Engine& engine, VectorId id, const std::vector<float>& values, Sequence seq) {
    const auto receipt = Value(engine.Insert(id, values, {}));
    std::cout << "receipt " << receipt.id << ' ' << receipt.sequence << '\n';
    Check(receipt.id == id && receipt.sequence == seq, "wrong receipt");
}

void ErrorEvent(const char* phase, const Error& e) {
    const auto* code = e.code == ErrorCode::io_error ? "io_error" :
                       e.code == ErrorCode::recovery_required ? "recovery_required" : "unexpected";
    std::cout << phase << ' ' << code << ' ' << e.system_error << ' '
              << (e.write_effect == WriteEffect::none ? "none" : "may_have_applied") << ' '
              << (e.attempted_sequence ? std::to_string(*e.attempted_sequence) : "absent") << '\n';
}

void Fault(const EngineOptions& options, bool kill) {
    auto fixture = Prepare("cross", "fixture");
    Check(!g_failures, "first build");
    WalFaultScope scope(NativeFault::none);
    auto& io = wal_detail::CurrentNativeIo();
    io.write = ObserveWrite;
    io.flush = ObserveFlush;
    auto engine = Value(Engine::Open(fixture.index, options));
    Insert(*engine, X, old_x, 1);
    const auto cp = Value(engine->Checkpoint(5s));
    std::cout << "checkpoint " << cp.target_sequence << ' ' << cp.checkpoint_sequence << ' '
              << cp.manifest_generation << '\n';
    Check(cp.target_sequence == 1 && cp.checkpoint_sequence == 1 && cp.manifest_generation == 2, "checkpoint");
    Insert(*engine, Y, y, 2);
    Read(*engine, X);
    Read(*engine, Y);
    Observe(*engine, options.compact_delta, false);
    Check(injection.file_id != 0, "tail writer not observed");
    injection.kill = kill;
    std::cout << "arm " << (kill ? 'K' : 'F') << ' ' << injection.file_id << " 3 " << X << '\n';
    Persist();
    injection.armed = true;
    const auto attempt = engine->Upsert(X, new_x, {});
    if (!AsError(attempt)) {
        const auto& r = std::get<WriteReceipt>(attempt);
        std::cout << "unexpected_receipt " << r.id << ' ' << r.sequence << '\n';
        throw std::runtime_error("target acknowledged");
    }
    ErrorEvent("target", *AsError(attempt));
    Check(!kill && injection.hits == 1, "fault missed");
    Read(*engine, X);
    Read(*engine, Y);
    const auto probe = engine->Insert(Z, z, {});
    Check(AsError(probe) != nullptr, "probe accepted");
    ErrorEvent("probe", *AsError(probe));
    std::cout << "blocked " << injection.writes << ' ' << Value(engine->Stats()).published_sequence << '\n';
    const auto closed = engine->Close();
    Check(AsError(closed) != nullptr, "prior sync error lost at close");
    ErrorEvent("close", *AsError(closed));
}

int Run(std::string_view phase, std::string_view mode) try {
    std::cout << std::setprecision(17);
    Check(mode == "0" || mode == "1", "compact setting");
    auto options = Options();
    options.compact_delta = mode == "1";
    options.rebuild_memory.reset();
    options.maintenance_settle_flush = false;
    if (phase == "recover") {
        auto engine = Value(Engine::Open("copy", options));
        Observe(*engine, options.compact_delta, true);
        Read(*engine, X);
        Read(*engine, Y);
        Insert(*engine, Z, z, 4);
        for (auto id : {X, Y, Z}) Read(*engine, id);
        Value(engine->Close());
        std::cout << "close ok\n";
    } else {
        Check(phase == "F" || phase == "K", "fault setting");
        Fault(options, phase == "K");
    }
    Persist();
    return 0;
} catch (const std::exception& e) {
    std::cerr << "WAL cross child: " << e.what() << '\n';
    return 2;
}
} // namespace wal_cross
