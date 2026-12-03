#pragma once

#include <atomic>
#include <chrono>

namespace agent_io::maintenance_test {

enum class Event {
    checkpoint_started,
    compaction_started,
    checkpoint_staged,
    current_replaced,
    background_checkpoint_finished,
    stop_requested,
    count,
};

using Observer = void (*)(Event, std::chrono::steady_clock::time_point) noexcept;
inline std::atomic<Observer> observer{nullptr};

inline void Observe(Event event, std::chrono::steady_clock::time_point deadline = {}) noexcept {
    if (const auto callback = observer.load()) callback(event, deadline);
}

}  // namespace agent_io::maintenance_test
