#pragma once

namespace agent_io::query_test {

// Installed on the caller thread by the admission regression.
inline thread_local void (*after_admission)() noexcept = nullptr;

inline void ObserveAdmission() noexcept {
    if (after_admission) after_admission();
}

}  // namespace agent_io::query_test
