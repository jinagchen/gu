#include "reader.hpp"
#include "compact.hpp"
#include "../benchmark/observation.hpp"

#include "digest.hpp"
#include "search_scratch.hpp"

#include "agent_io/synchronous_storage.hpp"

#include <windows.h>

#include <algorithm>
#include <array>
#include <cstring>
#include <fstream>
#include <limits>
#include <map>
#include <queue>
#include <unordered_map>
#include <unordered_set>

namespace agent_io {
namespace {

constexpr const char* kAdapterName = "agent_io_native_graph";
constexpr std::uint64_t kMaxMetadataBytes = 1u << 20;

Error Invalid(std::string message) {
    return Error{ErrorCode::invalid_argument, std::move(message)};
}

Error Corrupt(std::string message) {
    return Error{ErrorCode::corruption, std::move(message)};
}

Result<std::string> ReadSmallFile(const std::filesystem::path& path, std::uint64_t maximum) {
    std::error_code error;
    const auto size = std::filesystem::file_size(path, error);
    if (error) return Error{ErrorCode::io_error, "Cannot stat index file: " + path.string()};
    if (size > maximum) return Corrupt("Index metadata file exceeds its bound: " + path.string());
    std::ifstream input(path, std::ios::binary);
    if (!input) return Error{ErrorCode::io_error, "Cannot open index file: " + path.string()};
    std::string text(static_cast<std::size_t>(size), '\0');
    if (size) input.read(text.data(), static_cast<std::streamsize>(size));
    if (!input) return Error{ErrorCode::io_error, "Cannot read index file: " + path.string()};
    return text;
}

std::uint64_t AlignedBytes(std::uint64_t logical, std::uint64_t block) {
    const auto remainder = logical % block;
    return remainder == 0 ? logical : logical + (block - remainder);
}

double SquaredL2(const float* left, const float* right, std::uint32_t dimension) {
    double total = 0.0;
    for (std::uint32_t index = 0; index < dimension; ++index) {
        const double delta = static_cast<double>(left[index]) - static_cast<double>(right[index]);
        total += delta * delta;
    }
    return total;
}

// Version directory with a bounded sparse index: one first-ID per block page,
// pages fetched through BlockReader on demand. Never loads the whole file.
class PagedVersionDirectory final : public VersionDirectory {
public:
    PagedVersionDirectory(std::shared_ptr<BlockReader> reader,
                          std::shared_ptr<const FileLease> file,
                          std::uint64_t entry_count, std::uint32_t block_bytes)
        : reader_(std::move(reader)), file_(std::move(file)), entries_(entry_count),
          block_bytes_(block_bytes) {}

    std::uint64_t EntryCount() const noexcept override { return entries_; }
    std::uint64_t PageIndexBytes() const noexcept {
        return static_cast<std::uint64_t>(first_ids_.size()) * sizeof(VectorId);
    }

    Result<Success> BuildIndex(std::chrono::steady_clock::time_point deadline) {
        if (entries_ == 0) return Corrupt("Empty version directory");
        if (block_bytes_ % kVersionRecordBytes != 0 || !EntriesPerPage())
            return Corrupt("Version directory block must hold whole records");
        const std::uint64_t pages = 1 + (entries_ - 1) / EntriesPerPage();
        first_ids_.reserve(static_cast<std::size_t>(pages));
        for (std::uint64_t page = 0; page < pages; ++page) {
            auto block = ReadPage(page, deadline);
            if (const auto* error = std::get_if<Error>(&block)) return *error;
            const auto bytes = std::get<BlockLeasePtr>(block)->Bytes();
            const auto record = DecodeVersionRecord(bytes.first(kVersionRecordBytes));
            if (const auto* error = std::get_if<Error>(&record)) return *error;
            const auto value = std::get<VersionRecord>(record);
            if (!first_ids_.empty() && value.id <= first_ids_.back())
                return Corrupt("Version directory is not sorted by logical ID");
            first_ids_.push_back(value.id);
        }
        return Success{};
    }

    Result<std::optional<VersionDirectoryEntry>> Find(VectorId id) override {
        return Find(id, (std::chrono::steady_clock::time_point::max)());
    }

    Result<std::optional<VersionDirectoryEntry>> Find(
        VectorId id, std::chrono::steady_clock::time_point deadline) {
        if (first_ids_.empty() || id < first_ids_.front()) return std::nullopt;
        const auto iterator = std::upper_bound(first_ids_.begin(), first_ids_.end(), id);
        const auto index = static_cast<std::uint64_t>(iterator - first_ids_.begin()) - 1;
        if (deadline == (std::chrono::steady_clock::time_point::max)())
            deadline = std::chrono::steady_clock::now() + std::chrono::seconds(30);
        auto block = ReadPage(index, deadline);
        if (const auto* error = std::get_if<Error>(&block)) return *error;
        const auto bytes = std::get<BlockLeasePtr>(block)->Bytes();
        const std::uint64_t first = index * EntriesPerPage();
        const std::uint64_t last = first + (std::min)(EntriesPerPage(), entries_ - first);
        for (std::uint64_t entry = first; entry < last; ++entry) {
            const auto record = DecodeVersionRecord(
                bytes.subspan(static_cast<std::size_t>((entry - first) * kVersionRecordBytes),
                              kVersionRecordBytes));
            if (const auto* error = std::get_if<Error>(&record)) return *error;
            const auto value = std::get<VersionRecord>(record);
            if (value.id == id) {
                VersionDirectoryEntry match;
                match.id = value.id;
                match.version = value.version;
                match.node = value.node;
                return std::optional<VersionDirectoryEntry>(match);
            }
            if (value.id > id) break;
        }
        return std::nullopt;
    }

private:
    std::uint64_t EntriesPerPage() const noexcept { return block_bytes_ / kVersionRecordBytes; }

    Result<BlockLeasePtr> ReadPage(std::uint64_t page,
                                   std::chrono::steady_clock::time_point deadline) {
        const std::uint64_t offset = page * block_bytes_;
        if (offset >= file_->SizeBytes()) return Corrupt("Version directory page outside the file");
        if (block_bytes_ > file_->SizeBytes() - offset)
            return Corrupt("Version directory page crosses the file end");
        BlockLocation location{BlockKey{file_->Id(), offset, block_bytes_}, file_};
        const std::span<const BlockLocation> locations(&location, 1);
        auto lease = reader_->ReadBatch(locations, BlockReadOptions{ReadPriority::demand, deadline});
        if (const auto* error = std::get_if<Error>(&lease)) return *error;
        auto blocks = std::get<std::vector<BlockLeasePtr>>(std::move(lease));
        if (blocks.size() != 1) return Corrupt("Block reader returned an unexpected batch size");
        return blocks.front();
    }

    std::shared_ptr<BlockReader> reader_;
    std::shared_ptr<const FileLease> file_;
    std::uint64_t entries_ = 0;
    std::uint32_t block_bytes_ = 0;
    std::vector<VectorId> first_ids_;
};

struct SegmentState {
    std::shared_ptr<const CompactRows> compact;
    SegmentDescriptor descriptor;
    SegmentMetadata metadata;
    std::shared_ptr<const FileLease> graph;
    std::shared_ptr<const FileLease> versions;
    std::shared_ptr<PagedVersionDirectory> directory;
};

bool SameSegment(const ManifestEntry& a, const ManifestEntry& b) {
    return a.id == b.id && a.uuid == b.uuid && a.generation == b.generation &&
        a.kind == b.kind && a.covered_sequence == b.covered_sequence &&
        a.node_count == b.node_count && a.file_bytes == b.file_bytes &&
        a.content_sha256 == b.content_sha256 && a.metadata.sha256 == b.metadata.sha256 &&
        a.metadata.logical_bytes == b.metadata.logical_bytes &&
        a.metadata.physical_bytes == b.metadata.physical_bytes &&
        ManifestTextView(a.metadata.path) == ManifestTextView(b.metadata.path);
}

struct Scored {
    double distance = 0.0;
    VectorId id = 0;
    Sequence version = 0;
    std::uint32_t node = 0;
};

struct FrontierEntry {
    double distance = 0.0;
    std::uint32_t node = 0;
    bool operator<(const FrontierEntry& other) const {
        return distance > other.distance;  // min heap
    }
};

struct NodeReadScratch {
    std::vector<float> values;
    std::vector<std::byte> row;
    std::vector<BlockLocation> locations;
};

class GraphAdapter final : public IndexAdapter, public VectorAccess {
public:
    GraphAdapter(IndexGeometry geometry, std::vector<SegmentState> segments,
                 std::shared_ptr<BlockReader> reader, std::uint32_t max_batch_blocks,
                 std::filesystem::path source_directory, std::weak_ptr<FileRegistry> registry)
        : geometry_(geometry), segments_(std::move(segments)), reader_(std::move(reader)),
          max_batch_blocks_(max_batch_blocks), source_directory_(std::move(source_directory)),
          registry_(std::move(registry)) {}

    bool Bind(const Manifest& manifest, const ManifestEntry& entry, CompactPtr rows) noexcept {
        if (!rows || !rows->key.Matches(manifest, entry) || entry.id != rows->segment ||
            entry.generation != rows->generation) return false;
        for (auto& state : segments_) {
            const auto& d = state.descriptor;
            if (d.id == entry.id && d.generation == entry.generation && d.kind == entry.kind &&
                d.node_count == entry.node_count && d.content_sha256 == entry.content_sha256 &&
                state.metadata.uuid == entry.uuid && !state.compact) {
                state.compact = std::move(rows);
                return true;
            }
        }
        return false;
    }

    Result<IndexGeometry> Geometry() const override { return geometry_; }

    Result<NodeLocation> Locate(SegmentId segment, NativeNodeId node,
                                const ReadViewLease& view) const override {
        const auto* state = FindSegment(segment);
        if (state == nullptr) return Error{ErrorCode::not_found, "Segment is not in this index"};
        bool visible = false;
        for (std::uint32_t index = 0; index < view.view.segment_count; ++index)
            visible = visible || view.view.segments[index].id == segment;
        if (!visible) return Invalid("Segment is not part of the supplied view");
        if (state->descriptor.node_count == 0 ||
            node >= state->descriptor.node_count)
            return Invalid("Node id is outside the segment");
        const auto& layout = state->descriptor.layout;
        const std::uint64_t offset = static_cast<std::uint64_t>(node) * layout.row_bytes;
        if (layout.row_bytes != 0 && offset / layout.row_bytes != node)
            return Invalid("Node offset overflows");
        NodeLocation location;
        location.segment = segment;
        location.node = node;
        location.block_index = offset / state->descriptor.block_bytes;
        location.offset_in_block =
            static_cast<std::uint32_t>(offset % state->descriptor.block_bytes);
        location.bytes = layout.row_bytes;
        return location;
    }

    Result<ExpansionResult> Expand(const ExpansionRequest& request) override {
        if (request.k == 0 || request.k > request.budget.total_limit)
            return Invalid("Expand: k must be within the candidate budget");
        if (request.query.size() != geometry_.dimension)
            return Invalid("Expand: query dimension mismatch");
        const auto* query = request.query.data();
        ExpansionResult result;
        result.candidates.reserve(request.budget.total_limit);

        struct Merged {
            double distance;
            VectorId id;
            Sequence version;
            std::uint32_t node;
            SegmentId segment;
        };
        std::map<VectorId, Merged> merged;

        for (const auto& state : segments_) {
            bool visible = false;
            for (std::uint32_t index = 0; index < request.view.view.segment_count; ++index)
                visible = visible || request.view.view.segments[index].id == state.descriptor.id;
            if (!visible) continue;
            observation::Step(state.descriptor.kind == SegmentKind::base ?
                              observation::base : observation::incremental);
            const auto* compact = state.compact.get();
            if (state.descriptor.kind != SegmentKind::base) {
                result.disk_delta_rows += state.descriptor.node_count;
                if (compact) {
                    result.scanned_rows += compact->key.rows;
                    ++result.scanned_segments;
                } else ++result.graph_segments;
            }
            auto scored = compact ? Scan(*compact, request, result) :
                                    SearchSegment(state, query, request, result);
            if (const auto* error = std::get_if<Error>(&scored)) return *error;
            auto candidates = std::get<std::vector<Scored>>(std::move(scored));
            if (candidates.size() > request.budget.per_segment_limit) {
                candidates.resize(request.budget.per_segment_limit);
                result.candidate_limit_reached = true;
            }
            for (const auto& candidate : candidates) {
                if (candidate.version > request.view.view.snapshot_sequence) continue;
                const auto existing = merged.find(candidate.id);
                if (existing == merged.end() ||
                    existing->second.version < candidate.version) {
                    merged[candidate.id] = Merged{candidate.distance, candidate.id,
                                                  candidate.version, candidate.node,
                                                  state.descriptor.id};
                }
            }
        }

        std::vector<Merged> ordered;
        ordered.reserve(merged.size());
        for (const auto& item : merged) ordered.push_back(item.second);
        std::sort(ordered.begin(), ordered.end(), [](const Merged& left, const Merged& right) {
            if (left.distance != right.distance) return left.distance < right.distance;
            return left.id < right.id;
        });
        if (ordered.size() > request.budget.total_limit) {
            ordered.resize(request.budget.total_limit);
            result.candidate_limit_reached = true;
        }
        for (const auto& item : ordered) {
            Candidate candidate;
            candidate.id = item.id;
            candidate.version = item.version;
            candidate.segment = item.segment;
            candidate.node = item.node;
            candidate.compressed_distance = item.distance;
            result.candidates.push_back(candidate);
        }
        return result;
    }

    Result<std::vector<Candidate>> Refine(const RefinementRequest& request) override {
        if (request.candidates.size() > request.budget.total_limit)
            return Invalid("Refine: candidate count exceeds the budget");
        if (request.query.size() != geometry_.dimension)
            return Invalid("Refine: query dimension mismatch");
        const auto deadline = request.deadline;
        struct Refined {
            Sequence version;
            double distance;
            SegmentId segment;
        };
        std::map<VectorId, Refined> best;
        NodeReadScratch scratch;
        for (const auto& candidate : request.candidates) {
            if (std::chrono::steady_clock::now() > deadline)
                return Error{ErrorCode::deadline_exceeded, "Refine deadline exceeded"};
            const auto* state = FindSegment(candidate.segment);
            if (state == nullptr) return Corrupt("Candidate segment is unknown");
            const auto row = ReadNode(*state, candidate.node,
                                      BlockReadOptions{ReadPriority::demand, deadline}, scratch);
            if (const auto* error = std::get_if<Error>(&row)) return *error;
            const auto& node_row = std::get<NodeRow>(row);
            if (node_row.id != candidate.id)
                return Corrupt("Node row id disagrees with the version directory");
            if (node_row.version > request.view.view.snapshot_sequence)
                continue;
            const double distance = SquaredL2(request.query.data(), scratch.values.data(),
                                              geometry_.dimension);
            const auto existing = best.find(node_row.id);
            if (existing == best.end() || existing->second.version < node_row.version)
                best[node_row.id] = {node_row.version, distance, candidate.segment};
        }
        std::vector<Candidate> output;
        output.reserve(best.size());
        for (const auto& item : best) {
            Candidate candidate;
            candidate.id = item.first;
            candidate.version = item.second.version;
            candidate.segment = item.second.segment;
            candidate.exact_distance = item.second.distance;
            candidate.compressed_distance = item.second.distance;
            output.push_back(candidate);
        }
        std::sort(output.begin(), output.end(), [](const Candidate& left, const Candidate& right) {
            const double left_distance = left.exact_distance.value_or(
                left.compressed_distance);
            const double right_distance = right.exact_distance.value_or(
                right.compressed_distance);
            if (left_distance != right_distance) return left_distance < right_distance;
            return left.id < right.id;
        });
        return output;
    }

    Result<StoredVector> ReadVector(SegmentId segment, NativeNodeId node,
                                   Sequence snapshot, const BlockReadOptions& options) override {
        const auto* state = FindSegment(segment);
        if (state == nullptr) return Error{ErrorCode::not_found, "Unknown segment"};
        const auto deadline = (std::min)(options.deadline,
            std::chrono::steady_clock::now() + std::chrono::seconds(30));
        NodeReadScratch scratch;
        const auto row = ReadNode(*state, node, BlockReadOptions{options.priority, deadline},
                                  scratch);
        if (const auto* error = std::get_if<Error>(&row)) return *error;
        const auto& node_row = std::get<NodeRow>(row);
        if (node_row.version > snapshot)
            return Error{ErrorCode::not_found, "Vector is not visible at this snapshot"};
        StoredVector stored;
        stored.id = node_row.id;
        stored.version = node_row.version;
        stored.snapshot_sequence = snapshot;
        stored.values = std::move(scratch.values);
        return stored;
    }

    Result<std::optional<VersionDirectoryEntry>> FindId(
        SegmentId segment, VectorId id, std::chrono::steady_clock::time_point deadline) override {
        const auto* state = FindSegment(segment);
        if (state == nullptr) return Error{ErrorCode::not_found, "Unknown segment"};
        return state->directory->Find(id, deadline);
    }

    std::uint64_t DirectoryBytes() const noexcept {
        std::uint64_t total = 0;
        for (const auto& state : segments_)
            total += state.directory->PageIndexBytes();
        return total;
    }

    std::vector<FileId> SegmentFiles(SegmentId segment) const override {
        std::vector<FileId> files;
        if (const auto* state = FindSegment(segment)) {
            if (state->graph) files.push_back(state->graph->Id());
            if (state->versions) files.push_back(state->versions->Id());
        }
        return files;
    }

    bool SharesSource(const std::filesystem::path& directory, const BlockReader& reader,
                      const FileRegistry& registry) const {
        return !directory.empty() && source_directory_ == directory &&
            reader_.get() == &reader && registry_.lock().get() == &registry;
    }

    const SegmentState* Reuse(SegmentId id) const {
        const auto* state = FindSegment(id);
        if (!state || !state->graph || !state->versions || !state->directory ||
            ReadFileRetired(*state->graph) || ReadFileRetired(*state->versions))
            return nullptr;
        // Only the graph and version file have leases. Recheck any other files.
        if (state->metadata.files.size() != 2) return nullptr;
        return state;
    }

private:
    const SegmentState* FindSegment(SegmentId id) const {
        for (const auto& state : segments_)
            if (state.descriptor.id == id) return &state;
        return nullptr;
    }

    Result<std::uint32_t> BlocksPerNode(const SegmentState& state) const {
        const auto& layout = state.descriptor.layout;
        const auto block_bytes = state.descriptor.block_bytes;
        if (block_bytes == 0 || layout.row_bytes == 0 || layout.row_bytes % block_bytes != 0)
            return Corrupt("Segment layout cannot be read in whole blocks");
        return layout.row_bytes / block_bytes;
    }

    Result<std::uint64_t> NodeOffset(const SegmentState& state, NativeNodeId node) const {
        if (node >= state.descriptor.node_count) return Invalid("Node id is outside the segment");
        const auto row_bytes = state.descriptor.layout.row_bytes;
        const auto offset = static_cast<std::uint64_t>(node) * row_bytes;
        if (state.graph->SizeBytes() < offset ||
            row_bytes > state.graph->SizeBytes() - offset)
            return Corrupt("Node row is outside the segment file");
        return offset;
    }

    BlockLocation GraphBlock(const SegmentState& state, std::uint64_t offset) const {
        return {{state.graph->Id(), offset, state.descriptor.block_bytes}, state.graph};
    }

    Result<std::vector<BlockLeasePtr>> ReadGraphBatch(
        std::span<const BlockLocation> locations, const BlockReadOptions& options,
        ExpansionResult* counters) const {
        if (std::chrono::steady_clock::now() >= options.deadline)
            return Error{ErrorCode::deadline_exceeded, "Graph read deadline exceeded"};
        auto leases = reader_->ReadBatch(locations, options);
        if (const auto* error = std::get_if<Error>(&leases)) return *error;
        const auto& batch = std::get<std::vector<BlockLeasePtr>>(leases);
        if (batch.size() != locations.size()) return Corrupt("Short graph batch from the reader");
        for (std::size_t index = 0; index < batch.size(); ++index) {
            const auto& key = locations[index].key;
            if (!batch[index] || batch[index]->Key() != key ||
                batch[index]->Bytes().size() < key.byte_count)
                return Corrupt("Graph block lease does not match the request");
        }
        if (counters) {
            counters->logical_blocks_read += batch.size();
            for (const auto& location : locations)
                counters->logical_bytes_read += location.key.byte_count;
        }
        return leases;
    }

    Result<NodeRow> ReadNode(const SegmentState& state, NativeNodeId node,
                             const BlockReadOptions& options, NodeReadScratch& scratch,
                             ExpansionResult* counters = nullptr) const {
        const auto blocks_per_node = BlocksPerNode(state);
        if (const auto* error = std::get_if<Error>(&blocks_per_node)) return *error;
        const auto start = NodeOffset(state, node);
        if (const auto* error = std::get_if<Error>(&start)) return *error;
        const auto offset = std::get<std::uint64_t>(start);
        const auto blocks = std::get<std::uint32_t>(blocks_per_node);
        const auto block_bytes = state.descriptor.block_bytes;
        const auto& layout = state.descriptor.layout;
        if (blocks == 1) {
            const auto location = GraphBlock(state, offset);
            const auto leases = ReadGraphBatch(std::span(&location, 1), options, counters);
            if (const auto* error = std::get_if<Error>(&leases)) return *error;
            return DecodeNodeRow(std::get<std::vector<BlockLeasePtr>>(leases).front()->Bytes(),
                                 layout, geometry_.dimension, scratch.values);
        }

        const auto width = (std::min)(max_batch_blocks_, blocks);
        scratch.row.resize(layout.row_bytes);
        scratch.locations.reserve(width);
        for (std::uint32_t begin = 0; begin < blocks;) {
            const auto count = (std::min)(width, blocks - begin);
            scratch.locations.clear();
            for (std::uint32_t index = 0; index < count; ++index)
                scratch.locations.push_back(GraphBlock(state,
                    offset + static_cast<std::uint64_t>(begin + index) * block_bytes));
            auto leases = ReadGraphBatch(scratch.locations, options, counters);
            if (const auto* error = std::get_if<Error>(&leases)) return *error;
            const auto& batch = std::get<std::vector<BlockLeasePtr>>(leases);
            for (std::uint32_t index = 0; index < count; ++index) {
                const auto bytes = batch[index]->Bytes();
                std::memcpy(scratch.row.data() + static_cast<std::size_t>(begin + index) * block_bytes,
                            bytes.data(), block_bytes);
            }
            begin += count;
        }
        return DecodeNodeRow(scratch.row, layout, geometry_.dimension, scratch.values);
    }

    static Result<std::vector<Scored>> Scan(const CompactRows& rows,
                                             const ExpansionRequest& request,
                                             ExpansionResult& result) {
        const auto earlier = [](const Scored& a, const Scored& b) {
            return a.distance != b.distance ? a.distance < b.distance : a.id < b.id;
        };
        const auto limit = (std::min)(request.budget.per_segment_limit, request.budget.total_limit);
        if (!limit) return Invalid("Empty segment budget");
        std::vector<Scored> best;
        best.reserve(limit);
        for (std::uint32_t node = 0; node < rows.key.rows; ++node) {
            if (node % 64 == 0 && std::chrono::steady_clock::now() >= request.deadline)
                return Error{ErrorCode::deadline_exceeded, "Compact scan timed out"};
            const auto& tag = rows.tags[node];
            if (tag.version > request.view.view.snapshot_sequence) continue;
            const auto dim = rows.key.layout.dimension;
            const auto d = SquaredL2(request.query.data(), rows.vectors + node * dim, dim);
            const Scored item{d, tag.id, tag.version, node};
            if (best.size() == limit) {
                result.candidate_limit_reached = true;
                if (!earlier(item, best.front())) continue;
                std::pop_heap(best.begin(), best.end(), earlier);
                best.pop_back();
            }
            best.push_back(item);
            std::push_heap(best.begin(), best.end(), earlier);
        }
        std::sort_heap(best.begin(), best.end(), earlier);
        if (std::chrono::steady_clock::now() >= request.deadline)
            return Error{ErrorCode::deadline_exceeded, "Compact scan timed out"};
        return best;
    }

    Result<std::vector<Scored>> SearchSegment(const SegmentState& state, const float* query,
                                             const ExpansionRequest& request,
                                             ExpansionResult& counters) {
        const auto& layout = state.descriptor.layout;
        const std::uint32_t limit = request.budget.total_limit;
        const std::uint32_t per_segment = request.budget.per_segment_limit;
        const std::uint32_t working = (std::max)(per_segment, request.k);
        std::vector<Scored> results;
        results.reserve(working);
        std::priority_queue<FrontierEntry> frontier;
        std::unordered_map<std::uint32_t, float> visited;
        const auto visited_cap = static_cast<std::size_t>(SearchVisitedLimit(limit, layout.max_degree));
        visited.reserve((std::max)(visited_cap, std::size_t{kSearchEntrySeeds + 1}));
        NodeReadScratch scratch;
        if (state.descriptor.node_count == 0) return std::vector<Scored>{};
        const auto blocks_per_node = BlocksPerNode(state);
        if (const auto* error = std::get_if<Error>(&blocks_per_node)) return *error;
        const auto row_blocks = std::get<std::uint32_t>(blocks_per_node);
        const auto block_bytes = state.descriptor.block_bytes;
        const BlockReadOptions read_options{ReadPriority::demand, request.deadline};

        // Best-first search prunes every frontier node whose distance exceeds the
        // working set's worst entry. With tight clusters that dead-ends inside the
        // entry cluster, because any cross-cluster hop is farther than the whole
        // local neighbourhood. A fixed deterministic spread of entry seeds (the
        // baseline stands in for hierarchical upper layers) keeps every region
        // reachable without inflating the visited set.
        //
        // The seeds are evenly spaced over the node ids rather than stepped by a
        // hashed stride: a stride that shares a factor with the number of
        // clusters only ever lands in a few of them, and every query in the
        // unseeded clusters then answers from the wrong region. Even spacing
        // does not care how the data is clustered.
        std::vector<NativeNodeId> seeds;
        seeds.reserve(kSearchEntrySeeds + 1);
        const std::uint64_t count = state.descriptor.node_count;
        for (std::uint32_t index = 0; index < kSearchEntrySeeds && seeds.size() < count; ++index) {
            const auto candidate = static_cast<NativeNodeId>(
                static_cast<std::uint64_t>(index) * count / kSearchEntrySeeds);
            if (std::find(seeds.begin(), seeds.end(), candidate) != seeds.end()) continue;
            seeds.push_back(candidate);
        }
        if (state.descriptor.id == geometry_.entry_segment &&
            geometry_.entry_point < count &&
            std::find(seeds.begin(), seeds.end(), geometry_.entry_point) == seeds.end())
            seeds.push_back(geometry_.entry_point);

        const auto score = [&](const NodeRow& row, NativeNodeId node) {
            const double distance = SquaredL2(query, scratch.values.data(), geometry_.dimension);
            const Scored candidate{distance, row.id, row.version, node};
            if (!visited.emplace(node, static_cast<float>(distance)).second) return;
            frontier.push(FrontierEntry{distance, node});
            if (results.size() < working) {
                results.push_back(candidate);
            } else {
                auto worst_iterator = std::max_element(results.begin(), results.end(),
                    [](const Scored& left, const Scored& right) {
                        return left.distance < right.distance;
                    });
                if (distance < worst_iterator->distance) *worst_iterator = candidate;
            }
        };

        const auto hint_block = [&](const BlockLocation& location) {
            const auto hint = reader_->TryPrefetch(location, request.deadline);
            const auto* disposition = std::get_if<PrefetchDisposition>(&hint);
            if (!disposition || *disposition != PrefetchDisposition::admitted) return false;
            ++counters.prefetch_admitted;
            return true;
        };
        const auto read_and_score = [&](std::span<const NativeNodeId> nodes,
                                        bool lookahead) -> Result<Success> {
            const std::uint32_t prefetch = lookahead ? request.prefetch_blocks : 0;
            std::size_t admitted_for_batch = 0;
            if (row_blocks > 1) {
                for (std::size_t index = 0; index < nodes.size(); ++index) {
                    const auto row = ReadNode(state, nodes[index], read_options, scratch, &counters);
                    if (const auto* error = std::get_if<Error>(&row)) return *error;
                    counters.prefetched_keys_used += admitted_for_batch;
                    admitted_for_batch = 0;
                    // Speculate only on the next row's first demand batch.
                    if (prefetch && index + 1 < nodes.size()) {
                        const auto start = NodeOffset(state, nodes[index + 1]);
                        if (const auto* error = std::get_if<Error>(&start)) return *error;
                        const auto offset = std::get<std::uint64_t>(start);
                        const auto window = (std::min)({row_blocks, max_batch_blocks_, prefetch});
                        for (std::uint32_t block = 0; block < window; ++block)
                            admitted_for_batch += hint_block(GraphBlock(state,
                                offset + static_cast<std::uint64_t>(block) * block_bytes));
                    }
                    score(std::get<NodeRow>(row), nodes[index]);
                }
                return Success{};
            }

            // A single block holds each row, so score several rows per read batch.
            std::array<BlockLocation, 8> locations;
            const auto width = (std::min)(locations.size(), static_cast<std::size_t>(max_batch_blocks_));
            for (std::size_t begin = 0; begin < nodes.size(); begin += width) {
                const auto count = (std::min)(width, nodes.size() - begin);
                for (std::size_t index = 0; index < count; ++index) {
                    const auto start = NodeOffset(state, nodes[begin + index]);
                    if (const auto* error = std::get_if<Error>(&start)) return *error;
                    locations[index] = GraphBlock(state, std::get<std::uint64_t>(start));
                }
                auto leases = ReadGraphBatch(std::span(locations).first(count), read_options, &counters);
                if (const auto* error = std::get_if<Error>(&leases)) return *error;
                const auto& blocks = std::get<std::vector<BlockLeasePtr>>(leases);
                counters.prefetched_keys_used += admitted_for_batch;
                admitted_for_batch = 0;
                // Start I/O for the next adjacent-neighbour batch before scoring this one.
                const auto next = begin + count;
                const auto window = (std::min)({width, nodes.size() - next,
                                                static_cast<std::size_t>(prefetch)});
                for (std::size_t index = 0; index < window; ++index) {
                    const auto start = NodeOffset(state, nodes[next + index]);
                    if (const auto* error = std::get_if<Error>(&start)) return *error;
                    admitted_for_batch += hint_block(
                        GraphBlock(state, std::get<std::uint64_t>(start)));
                }
                for (std::size_t index = 0; index < count; ++index) {
                    const auto row = DecodeNodeRow(blocks[index]->Bytes(), layout,
                                                   geometry_.dimension, scratch.values);
                    if (const auto* error = std::get_if<Error>(&row)) return *error;
                    score(std::get<NodeRow>(row), nodes[begin + index]);
                }
            }
            return Success{};
        };
        auto seeded = read_and_score(seeds, false);
        if (const auto* error = std::get_if<Error>(&seeded)) return *error;

        while (!frontier.empty()) {
            if (std::chrono::steady_clock::now() > request.deadline) {
                if (results.size() >= request.k) {
                    counters.state = ExpansionState::more_available;
                } else {
                    return Error{ErrorCode::deadline_exceeded, "Expand deadline exceeded"};
                }
                break;
            }
            const auto current = frontier.top();
            const auto worst = results.empty() ? std::numeric_limits<double>::infinity() :
                std::max_element(results.begin(), results.end(),
                    [](const Scored& left, const Scored& right) {
                        return left.distance < right.distance;
                    })->distance;
            if (results.size() >= working && current.distance > worst) break;
            frontier.pop();
            auto row = ReadNode(state, current.node, read_options, scratch, &counters);
            if (const auto* error = std::get_if<Error>(&row)) return *error;
            const auto& node_row = std::get<NodeRow>(row);
            const auto& neighbours = node_row.neighbors;
            if (neighbours.empty()) continue;

            std::vector<NativeNodeId> pending;
            pending.reserve(neighbours.size());
            for (const NativeNodeId neighbour : neighbours) {
                if (neighbour >= state.descriptor.node_count) continue;  // truncated edge
                if (visited.find(neighbour) != visited.end()) continue;
                if (visited.size() + pending.size() + 1 > visited_cap) {
                    counters.state = ExpansionState::budget_exhausted;
                    break;
                }
                pending.push_back(neighbour);
            }
            if (pending.empty()) continue;
            auto scored = read_and_score(pending, true);
            if (const auto* error = std::get_if<Error>(&scored)) return *error;
        }
        std::sort(results.begin(), results.end(), [](const Scored& left, const Scored& right) {
            if (left.distance != right.distance) return left.distance < right.distance;
            return left.id < right.id;
        });
        return results;
    }

    IndexGeometry geometry_;
    std::vector<SegmentState> segments_;
    std::shared_ptr<BlockReader> reader_;
    const std::uint32_t max_batch_blocks_;
    std::filesystem::path source_directory_;
    std::weak_ptr<FileRegistry> registry_;
};

}  // namespace

void BindCompact(IndexAdapter& adapter, const Manifest& manifest, const ManifestEntry& entry,
                 CompactPtr rows, CompactCounters& counters) noexcept {
    auto* graph = dynamic_cast<GraphAdapter*>(&adapter);
    if (graph && graph->Bind(manifest, entry, std::move(rows))) ++counters.bound;
    else ++counters.mismatch;
}

Result<OpenedIndex> OpenIndexDirectory(const std::filesystem::path& directory,
                                       std::shared_ptr<BlockReader> reader,
                                       std::shared_ptr<FileRegistry> registry,
                                       std::uint32_t block_bytes,
                                       std::uint32_t max_batch_blocks,
                                       const PriorGeneration* previous) {
    if (!reader || !registry || !max_batch_blocks)
        return Invalid("Open needs a block reader, file registry and nonzero batch capacity");
    std::error_code path_error;
    auto source_directory = std::filesystem::absolute(directory, path_error);
    if (path_error) source_directory.clear();
    else source_directory = source_directory.lexically_normal();
    auto current_text = ReadSmallFile(directory / "CURRENT", kMaxCurrentBytes);
    if (const auto* error = std::get_if<Error>(&current_text)) return *error;
    const auto current = DecodeCurrent(std::get<std::string>(current_text));
    if (const auto* error = std::get_if<Error>(&current)) return *error;
    const auto& record = std::get<CurrentRecord>(current);
    const auto manifest_path = (directory / record.manifest).lexically_normal();
    auto manifest_text = ReadSmallFile(manifest_path, kMaxManifestBytes);
    if (const auto* error = std::get_if<Error>(&manifest_text)) return *error;
    const auto& bytes = std::get<std::string>(manifest_text);
    {
        const auto hashed = HashFile(manifest_path);
        if (const auto* error = std::get_if<Error>(&hashed)) return *error;
        if (std::get<Digest>(hashed) != record.manifest_sha256)
            return Corrupt("CURRENT manifest hash does not match the file");
    }
    auto manifest = DecodeManifest(std::span<const std::byte>(
        reinterpret_cast<const std::byte*>(bytes.data()), bytes.size()));
    if (const auto* error = std::get_if<Error>(&manifest)) return *error;
    Manifest decoded = std::get<Manifest>(manifest);
    if (std::memcmp(decoded.instance_id.data(), record.instance_id.data(),
                    decoded.instance_id.size()) != 0)
        return Corrupt("CURRENT instance id differs from the manifest");
    if (decoded.block_bytes != block_bytes)
        return Error{ErrorCode::unsupported,
                     "Configured block_bytes differs from the published manifest"};
    if (ManifestTextView(decoded.adapter.name) != kAdapterName)
        return Error{ErrorCode::unsupported,
                     "Unsupported index adapter: " + std::string(ManifestTextView(decoded.adapter.name))};

    IndexGeometry geometry;
    geometry.dimension = decoded.dimension;
    geometry.metric = decoded.metric;
    geometry.max_degree = decoded.layout.max_degree;
    geometry.entry_point = 0;
    geometry.entry_segment = decoded.segment_count ? decoded.segments[0].id : 0;
    geometry.pq_bytes_per_vector = 0;
    geometry.unbudgeted_metadata_bytes = 0;

    std::vector<SegmentState> segments;
    segments.reserve(decoded.segment_count);
    const auto same_layout = [](const NodeRecordLayout& a, const NodeRecordLayout& b) {
        return a.row_bytes == b.row_bytes && a.max_degree == b.max_degree &&
            a.dimension == b.dimension && a.vector_offset == b.vector_offset &&
            a.neighbor_offset == b.neighbor_offset && a.metadata_offset == b.metadata_offset;
    };
    const GraphAdapter* reusable = nullptr;
    if (previous && previous->manifest.instance_id == decoded.instance_id &&
        previous->manifest.format_version == decoded.format_version &&
        previous->manifest.dimension == decoded.dimension &&
        previous->manifest.metric == decoded.metric &&
        previous->manifest.block_bytes == decoded.block_bytes &&
        same_layout(previous->manifest.layout, decoded.layout)) {
        const auto* old = dynamic_cast<const GraphAdapter*>(&previous->adapter);
        if (old && old->SharesSource(source_directory, *reader, *registry)) reusable = old;
    }
    for (std::uint32_t index = 0; index < decoded.segment_count; ++index) {
        const auto& entry = decoded.segments[index];
        if (reusable) {
            const auto begin = previous->manifest.segments.begin();
            const auto end = begin + previous->manifest.segment_count;
            if (std::find_if(begin, end, [&entry](const auto& old) {
                    return SameSegment(old, entry);
                }) != end) {
                if (const auto* state = reusable->Reuse(entry.id)) {
                    segments.push_back(*state);
                    continue;
                }
            }
        }
        const auto segment_directory = directory / "segments" / FormatUuid(entry.uuid);
        const auto metadata_path = directory / std::string(ManifestTextView(entry.metadata.path));
        auto segment_text = ReadSmallFile(metadata_path, kMaxMetadataBytes);
        if (const auto* error = std::get_if<Error>(&segment_text)) return *error;
        {
            const auto hashed = HashFile(metadata_path);
            if (const auto* error = std::get_if<Error>(&hashed)) return *error;
            if (std::get<Digest>(hashed) != entry.metadata.sha256)
                return Corrupt("segment.json hash does not match the manifest");
        }
        auto metadata = DecodeSegmentMetadata(std::get<std::string>(segment_text));
        if (const auto* error = std::get_if<Error>(&metadata)) return *error;
        SegmentMetadata segment = std::get<SegmentMetadata>(metadata);
        if (std::memcmp(segment.uuid.data(), entry.uuid.data(), segment.uuid.size()) != 0)
            return Corrupt("segment.json uuid differs from the manifest");
        if (segment.dimension != decoded.dimension || segment.node_count != entry.node_count)
            return Corrupt("segment.json disagrees with the manifest about size or dimension");
        if (segment.layout.row_bytes != decoded.layout.row_bytes ||
            segment.layout.max_degree != decoded.layout.max_degree ||
            segment.layout.vector_offset != decoded.layout.vector_offset ||
            segment.layout.neighbor_offset != decoded.layout.neighbor_offset ||
            segment.layout.metadata_offset != decoded.layout.metadata_offset)
            return Error{ErrorCode::unsupported, "Segment layout differs from the manifest layout"};

        SegmentState state;
        state.metadata = std::move(segment);
        state.descriptor.id = entry.id;
        state.descriptor.generation = entry.generation;
        state.descriptor.kind = entry.kind;
        state.descriptor.covered_sequence = entry.covered_sequence;
        state.descriptor.node_count = entry.node_count;
        state.descriptor.file_bytes = entry.file_bytes;
        state.descriptor.block_bytes = decoded.block_bytes;
        state.descriptor.layout = decoded.layout;
        state.descriptor.has_version_directory = true;
        state.descriptor.content_sha256 = entry.content_sha256;

        for (const auto& file : state.metadata.files) {
            const auto path = segment_directory / file.path;
            std::shared_ptr<const FileLease>* lease = nullptr;
            if (file.path == "graph.bin") lease = &state.graph;
            else if (file.path == state.metadata.version_directory_file) lease = &state.versions;
            std::uintmax_t size = 0;
            // Pin the file before hashing so its bytes stay immutable from validation onward.
            if (lease) {
                auto opened = registry->Open(path);
                if (const auto* error = std::get_if<Error>(&opened)) return *error;
                *lease = std::get<std::shared_ptr<const FileLease>>(std::move(opened));
                size = (*lease)->SizeBytes();
            } else {
                std::error_code size_error;
                size = std::filesystem::file_size(path, size_error);
                if (size_error)
                    return Error{ErrorCode::io_error, "Missing segment file: " + file.path};
            }
            if (size != file.physical_bytes)
                return Corrupt("Segment file length differs from segment.json: " + file.path);
            const auto hashed = HashFile(path);
            if (const auto* error = std::get_if<Error>(&hashed)) return *error;
            if (std::get<Digest>(hashed) != file.sha256)
                return Corrupt("Segment file hash mismatch: " + file.path);
            if (file.path == "graph.bin" &&
                (file.logical_bytes != entry.file_bytes || file.sha256 != entry.content_sha256))
                return Corrupt("Manifest content hash disagrees with segment.json");
        }
        if (!state.graph || !state.versions)
            return Corrupt("Segment is missing its graph or version directory file");
        state.directory = std::make_shared<PagedVersionDirectory>(
            reader, state.versions, state.metadata.version_entry_count, decoded.block_bytes);
        const auto built = state.directory->BuildIndex(
            std::chrono::steady_clock::now() + std::chrono::seconds(60));
        if (const auto* error = std::get_if<Error>(&built)) return *error;
        segments.push_back(std::move(state));
    }

    std::uint64_t directory_bytes = 0;
    std::uint64_t metadata_bytes = sizeof(Manifest);
    for (const auto& state : segments) {
        directory_bytes += state.directory->PageIndexBytes();
        metadata_bytes += state.directory->PageIndexBytes();
        for (const auto& file : state.metadata.files)
            metadata_bytes += file.path.size() + sizeof(SegmentFileRecord);
    }
    auto adapter = std::make_unique<GraphAdapter>(geometry, std::move(segments), reader,
                                                  max_batch_blocks, std::move(source_directory),
                                                  registry);
    OpenedIndex opened;
    opened.registered_metadata_bytes = directory_bytes;
    opened.unbudgeted_metadata_bytes = metadata_bytes;
    opened.adapter = std::move(adapter);
    opened.manifest = decoded;
    return opened;
}

Result<IndexDescription> DescribeIndex(const std::filesystem::path& directory) {
    auto current_text = ReadSmallFile(directory / "CURRENT", kMaxCurrentBytes);
    if (const auto* error = std::get_if<Error>(&current_text)) return *error;
    const auto current = DecodeCurrent(std::get<std::string>(current_text));
    if (const auto* error = std::get_if<Error>(&current)) return *error;
    const auto& record = std::get<CurrentRecord>(current);
    auto manifest_text = ReadSmallFile(directory / record.manifest, kMaxManifestBytes);
    if (const auto* error = std::get_if<Error>(&manifest_text)) return *error;
    const auto& bytes = std::get<std::string>(manifest_text);
    auto manifest = DecodeManifest(std::span<const std::byte>(
        reinterpret_cast<const std::byte*>(bytes.data()), bytes.size()));
    if (const auto* error = std::get_if<Error>(&manifest)) return *error;
    const Manifest decoded = std::get<Manifest>(manifest);
    IndexDescription description;
    description.generation = decoded.generation;
    description.checkpoint_sequence = decoded.checkpoint_sequence;
    description.live_count = decoded.live_count;
    description.dimension = decoded.dimension;
    description.segment_count = decoded.segment_count;
    description.adapter_name = std::string(ManifestTextView(decoded.adapter.name));
    std::uint64_t metadata_bytes = sizeof(Manifest);
    for (std::uint32_t index = 0; index < decoded.segment_count; ++index) {
        const auto& entry = decoded.segments[index];
        const auto path = directory / std::string(ManifestTextView(entry.metadata.path));
        auto segment_text = ReadSmallFile(path, kMaxMetadataBytes);
        if (const auto* error = std::get_if<Error>(&segment_text)) return *error;
        auto metadata = DecodeSegmentMetadata(std::get<std::string>(segment_text));
        if (const auto* error = std::get_if<Error>(&metadata)) return *error;
        const auto& segment = std::get<SegmentMetadata>(metadata);
        const std::uint64_t pages = (segment.version_entry_count * kVersionRecordBytes +
            decoded.block_bytes - 1) / decoded.block_bytes;
        metadata_bytes += pages * sizeof(VectorId);
        for (const auto& file : segment.files)
            metadata_bytes += file.path.size() + sizeof(SegmentFileRecord);
    }
    description.unbudgeted_metadata_bytes = metadata_bytes;
    return description;
}

}  // namespace agent_io
