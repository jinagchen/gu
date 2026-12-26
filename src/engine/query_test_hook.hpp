#pragma once

#include "agent_io/storage.hpp"

namespace agent_io::query_test {

inline thread_local std::shared_ptr<BlockReader> (*wrap_reader)(std::shared_ptr<BlockReader>) = nullptr;

// Installed on the caller thread by the admission regression.
inline thread_local void (*after_admission)() noexcept = nullptr;

inline void ObserveAdmission() noexcept {
    if (after_admission) after_admission();
}

}  // namespace agent_io::query_test
