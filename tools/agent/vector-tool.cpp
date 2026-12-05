#include "engine-json.hpp"

#include <iostream>

namespace {
using namespace recallflow_agent;

json::object Run(const std::filesystem::path& directory) {
    constexpr std::size_t input_limit = 4u << 20;
    std::string line;
    for (char byte = 0; std::cin.get(byte) && byte != '\n';) {
        if (line.size() == input_limit)
            throw std::invalid_argument("request exceeds the 4 MiB input limit");
        line.push_back(byte);
    }
    const auto request = json::parse(line);
    constexpr std::uint64_t mib = 1u << 20;
    EngineOptions options;
    options.memory = MemoryBudget{96 * mib, 8 * mib, 8 * mib, 8 * mib, 64 * mib, 8 * mib};
    options.max_queries = 1;
    options.direct_reads = false;
    auto opened = Engine::Open(directory, options);
    if (const auto* error = std::get_if<Error>(&opened)) return ErrorReply(*error);
    return Invoke(*std::get<std::unique_ptr<Engine>>(opened), request.as_object());
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    if (argc != 2) {
        std::cerr << "usage: vector_tool <index-directory>\n";
        return 2;
    }
    json::object response;
    try {
        response = Run(argv[1]);
    } catch (const std::invalid_argument& error) {
        response = ErrorReply({ErrorCode::invalid_argument, error.what()});
    } catch (const std::out_of_range& error) {
        response = ErrorReply({ErrorCode::invalid_argument, error.what()});
    } catch (const boost::system::system_error& error) {
        response = ErrorReply({ErrorCode::invalid_argument, error.what()});
    }
    std::cout << json::serialize(response) << '\n';
    return std::cout ? 0 : 1;
}
