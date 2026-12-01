#pragma once

#include "builder.hpp"
#include "format.hpp"

namespace agent_io {

Result<std::uint64_t> ImportDiskannRows(const FirstBuildRequest& request,
    const NodeRecordLayout& layout, const std::filesystem::path& graph_path,
    const std::filesystem::path& versions_path);

}  // namespace agent_io
