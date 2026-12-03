#pragma once

#include "agent_io/engine.hpp"

#include <utility>

namespace agent_io::shutdown_test {

enum class Step { wal_close, reader_drain };

// Tests can substitute a result after the real operation has released its resources.
inline thread_local Result<Success> (*after_step)(Step, Result<Success>) = nullptr;

inline Result<Success> Report(Step step, Result<Success> result) {
    if (after_step) return after_step(step, std::move(result));
    return result;
}

}  // namespace agent_io::shutdown_test
