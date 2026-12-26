#pragma once

// Stage 6 B-side: WAL recovery.
//
// A side owns the FORMAT-1 codec and the writer; deciding what a directory of
// files means is B's job. This module answers three questions without trusting
// a file name:
//
// * which files belong to this instance,
// * how far each one got, and whether an incomplete tail is legitimate,
// * which records still need replaying above the checkpoint sequence.
//
// The rules are deliberately asymmetric. The newest file may end in a partial
// frame: that is a write that was never acknowledged. The read-only scan
// records where the caller can repair it. Since rotation happens between
// synchronised groups, a short tail in an older file means durable bytes
// were lost.

#include "agent_io/engine.hpp"
#include "agent_io/index.hpp"
#include "agent_io/storage.hpp"
#include "../storage/wal_native.hpp"

#include <filesystem>
#include <functional>
#include <limits>
#include <optional>
#include <string>
#include <vector>

namespace agent_io {

struct WalFileSummary {
    std::filesystem::path path;
    Sequence start_sequence = 0;
    Sequence highest_sequence = 0;
    std::uint64_t frames = 0;
    std::uint64_t bytes_read = 0;
    std::uint64_t file_bytes = 0;
    // Bytes of the incomplete trailing frame that were discarded.
    std::uint64_t discarded_tail_bytes = 0;
};

struct LatestWalRecovery {
    wal_detail::WalFileSnapshot file;
    WalFileHeader header;
    std::uint64_t valid_bytes = 0;
};

struct RecoveryReport {
    std::vector<WalFileSummary> files;
    std::size_t replayed_records = 0;
    // Highest complete sequence found anywhere, whether or not it was replayed.
    Sequence highest_sequence = 0;
    std::uint64_t discarded_tail_bytes = 0;
    std::uint64_t ignored_checkpointed_records = 0;
    std::optional<LatestWalRecovery> latest;
};

struct WalRecoveryLimits {
    std::size_t max_files = 65536;
    std::size_t max_records = 65536;
    std::uint64_t max_workspace_bytes = (std::numeric_limits<std::uint64_t>::max)();
};

// Check before publishing a new log, including an empty checkpoint successor.
Result<Success> CheckWalRecoveryGrowth(const std::filesystem::path& directory,
                                       std::uint32_t dimension, WalRecoveryLimits limits);

// Records above the checkpoint borrow one reusable buffer. The visitor must
// only mutate private state that can be discarded if a later frame fails.
// Without a visitor the scan only validates. A missing directory is
// an empty history, not an error. Any ambiguity -- a foreign instance, a
// duplicate start sequence, a gap after the checkpoint, a truncated non-final
// file -- is corruption.
Result<RecoveryReport> ScanWalDirectory(const std::filesystem::path& wal_directory,
                                        const InstanceId& instance_id,
                                        std::uint32_t dimension,
                                        Sequence checkpoint_sequence,
                                        const WalOptions& options,
                                        WalRecoveryLimits limits = {},
                                        const std::function<Result<Success>(const WalRecord&)>& replay = {});

// Removes WAL files whose header start sequence is at or below `up_to`.
//
// Callers must have published those records in a segment *and* rotated the
// writer, so every eligible file is closed and holds nothing newer. A file that
// cannot be removed -- a foreign instance, an unreadable header, a handle still
// open -- is left in place and counted in `failed`: keeping a file costs disk,
// deleting the wrong one costs data.
Result<std::uint64_t> RecycleWalFiles(const std::filesystem::path& wal_directory,
                                      const InstanceId& instance_id, Sequence up_to,
                                      std::uint64_t* failed);

}  // namespace agent_io
