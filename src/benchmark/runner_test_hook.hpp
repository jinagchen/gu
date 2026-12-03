#pragma once

#include "agent_io/benchmark_runner.hpp"

namespace agent_io::benchmark_detail {

// Lets the regression hold a completed write immediately before the worker
// takes the publication lock. Production runs leave the hook unset.
using BeforeWritePublication = void (*)(std::stop_token) noexcept;

Result<BenchmarkReport> RunMixedWithPublicationHook(
    const BenchmarkOptions& options, const BenchmarkTrace& trace, BenchmarkTarget& target,
    BenchmarkSink& sink, std::shared_ptr<ResourceGovernor> governor,
    BeforeWritePublication before_write_publication);

}  // namespace agent_io::benchmark_detail
