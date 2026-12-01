#include "diskann_import.hpp"

#include <array>
#include <cmath>
#include <cstring>
#include <fstream>

namespace agent_io {
namespace {

constexpr std::uint64_t sector_bytes = 4096;

template<class T>
T Load(const char* input) {
    T value;
    std::memcpy(&value, input, sizeof(value));  // Windows x64 and DiskANN are little endian.
    return value;
}

Error Corrupt(const char* message) { return Error{ErrorCode::corruption, message}; }
Error IoError(const char* message) { return Error{ErrorCode::io_error, message}; }

}  // namespace

Result<std::uint64_t> ImportDiskannRows(const FirstBuildRequest& request,
    const NodeRecordLayout& layout, const std::filesystem::path& graph_path,
    const std::filesystem::path& versions_path) {
    std::ifstream native(request.diskann_graph_path, std::ios::binary | std::ios::ate);
    std::ifstream vectors(request.vectors_path, std::ios::binary);
    std::ifstream ids(request.ids_path, std::ios::binary);
    if (!native || !vectors || !ids) return IoError("Cannot open the DiskANN import inputs");
    const auto file_size = native.tellg();
    native.seekg(0);
    std::array<char, sector_bytes> sector{};
    if (!native.read(sector.data(), sector.size())) return Corrupt("Missing DiskANN header");
    const auto count = Load<std::uint64_t>(sector.data() + 8);
    const auto dimension = Load<std::uint64_t>(sector.data() + 16);
    const auto medoid = Load<std::uint64_t>(sector.data() + 24);
    const auto stride = Load<std::uint64_t>(sector.data() + 32);
    const auto per_sector = Load<std::uint64_t>(sector.data() + 40);
    const auto vector_bytes = dimension * sizeof(float);
    if (Load<std::uint32_t>(sector.data()) != 9 || Load<std::uint32_t>(sector.data() + 4) != 1 ||
        count != request.vector_count || dimension != layout.dimension || medoid >= count ||
        stride < vector_bytes + 8 || stride > vector_bytes + 4 + 4ull * layout.max_degree ||
        stride > sector_bytes || per_sector != sector_bytes / stride ||
        Load<std::uint64_t>(sector.data() + 48) != 0 ||
        Load<std::uint64_t>(sector.data() + 64) != 0)
        return Corrupt("Unsupported DiskANN 0.6.1 packed graph geometry");
    const auto expected = (1 + (count + per_sector - 1) / per_sector) * sector_bytes;
    if (file_size < 0 || static_cast<std::uint64_t>(file_size) != expected ||
        Load<std::uint64_t>(sector.data() + 72) != expected)
        return Corrupt("DiskANN file length disagrees with its packed graph geometry");

    std::ofstream graph(graph_path, std::ios::binary | std::ios::trunc);
    std::ofstream versions(versions_path, std::ios::binary | std::ios::trunc);
    if (!graph || !versions) return IoError("Cannot stage the converted graph");
    auto remap = [medoid](NativeNodeId node) -> NativeNodeId {
        if (node == 0) return static_cast<NativeNodeId>(medoid);
        if (node == medoid) return 0;
        return node;
    };
    std::vector<float> values(layout.dimension);
    std::vector<std::byte> row(layout.row_bytes);
    std::vector<std::byte> medoid_row;
    std::array<std::byte, kVersionRecordBytes> version{};
    NodeRow record;
    record.neighbors.reserve(layout.max_degree);
    for (std::uint64_t source_node = 0; source_node < count; ++source_node) {
        if (source_node % per_sector == 0 && !native.read(sector.data(), sector.size()))
            return Corrupt("Truncated DiskANN sector");
        const auto* node = sector.data() + (source_node % per_sector) * stride;
        if (!vectors.read(reinterpret_cast<char*>(values.data()), vector_bytes) ||
            std::memcmp(values.data(), node, vector_bytes) != 0)
            return Corrupt("DiskANN vectors disagree with raw vectors in input row order");
        for (const auto value : values)
            if (!std::isfinite(value)) return Corrupt("Non-finite DiskANN vector");
        const auto previous_id = record.id;
        if (!ids.read(reinterpret_cast<char*>(&record.id), sizeof(record.id)) ||
            record.id <= previous_id)
            return Corrupt("DiskANN import requires strictly increasing positive logical IDs");
        const auto degree = Load<std::uint32_t>(node + vector_bytes);
        if (degree == 0 || degree > layout.max_degree || vector_bytes + 4ull * (degree + 1) > stride)
            return Corrupt("DiskANN node degree exceeds its layout");
        record.neighbors.clear();
        for (std::uint32_t edge = 0; edge < degree; ++edge) {
            const auto neighbor = Load<std::uint32_t>(node + vector_bytes + 4ull * (edge + 1));
            if (neighbor >= count) return Corrupt("DiskANN neighbor is outside the graph");
            record.neighbors.push_back(remap(neighbor));
        }
        const auto dest_node = remap(static_cast<NativeNodeId>(source_node));
        auto encoded = EncodeNodeRow(record, values, layout, row);
        if (const auto* error = std::get_if<Error>(&encoded)) return *error;
        if (medoid != 0 && source_node == 0) {
            medoid_row = row;
            graph.write(reinterpret_cast<const char*>(row.data()), row.size());
        } else if (medoid != 0 && source_node == medoid) {
            graph.seekp(0);
            graph.write(reinterpret_cast<const char*>(row.data()), row.size());
            graph.seekp(static_cast<std::streamoff>(source_node * layout.row_bytes));
            graph.write(reinterpret_cast<const char*>(medoid_row.data()), medoid_row.size());
        } else {
            graph.write(reinterpret_cast<const char*>(row.data()), row.size());
        }
        encoded = EncodeVersionRecord({record.id, 0, dest_node}, version);
        if (const auto* error = std::get_if<Error>(&encoded)) return *error;
        versions.write(reinterpret_cast<const char*>(version.data()), version.size());
        if (!graph || !versions) return IoError("Cannot write converted DiskANN rows");
    }
    const auto size = count * kVersionRecordBytes;
    const auto pad = AlignUp(size, sector_bytes) - size;
    const std::array<char, sector_bytes> zeros{};
    versions.write(zeros.data(), pad);
    graph.close();
    versions.close();
    if (!graph || !versions) return IoError("Cannot close the converted DiskANN files");
    return count * layout.row_bytes;
}

}  // namespace agent_io
