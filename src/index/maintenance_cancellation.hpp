#pragma once

#include "agent_io/engine.hpp"

#include <atomic>
#include <chrono>
#include <optional>

namespace agent_io {

struct MaintenanceCancellation {
    using Clock = std::chrono::steady_clock;

    Clock::time_point deadline;
    const std::atomic<bool>& stopping;

    std::optional<Error> Check(const char* expired = "Maintenance deadline expired") const {
        if (stopping.load()) return Error{ErrorCode::closed, "Engine is closing"};
        if (Clock::now() >= deadline) return Error{ErrorCode::deadline_exceeded, expired};
        return std::nullopt;
    }
};

inline std::optional<Error> CheckCancellation(const MaintenanceCancellation* cancellation) {
    return cancellation ? cancellation->Check() : std::nullopt;
}

}  // namespace agent_io
