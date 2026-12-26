#include "engine-json.hpp"

#include <boost/asio.hpp>
#include <boost/beast/core.hpp>
#include <boost/beast/http.hpp>

#include <chrono>
#include <csignal>
#include <cstdlib>
#include <filesystem>
#include <iostream>

namespace {

using namespace recallflow_agent;
using namespace std::chrono_literals;
namespace asio = boost::asio;
namespace beast = boost::beast;
namespace http = beast::http;
using asio::ip::tcp;
using Response = http::response<http::string_body>;
using Request = http::request<http::string_body>;
constexpr std::uint64_t body_limit = 256 * 1024;
constexpr unsigned header_limit = 8192;

Response Reply(http::status status, const json::object& payload) {
    Response result{status, 11};
    result.keep_alive(false);
    result.set(http::field::content_type, "application/json");
    result.set(http::field::cache_control, "no-store");
    result.body() = json::serialize(payload);
    result.prepare_payload();
    return result;
}

Response Reject(http::status status, ErrorCode code, std::string message) {
    return Reply(status, ErrorReply({code, std::move(message)}));
}

http::status EngineStatus(const json::object& payload) {
    using enum http::status;
    if (payload.at("status") == "ok") return ok;
    const auto& code = payload.at("code").as_string();
    if (code == "invalid_argument") return bad_request;
    if (code == "not_found") return not_found;
    if (code == "already_exists") return conflict;
    if (code == "deadline_exceeded") return gateway_timeout;
    if (code == "resource_exhausted" || code == "recovery_required" ||
        code == "closed" || code == "search_incomplete") return service_unavailable;
    return internal_server_error;
}

class Service {
public:
    Service(Engine& engine, unsigned short port, unsigned workers, unsigned queue,
            std::string stop_token)
        : engine_(engine), workers_(workers), acceptor_(io_, {asio::ip::address_v4::loopback(), port}),
          signals_(io_, SIGINT, SIGTERM), capacity_(workers + queue),
          host_("127.0.0.1:" + std::to_string(acceptor_.local_endpoint().port())),
          stop_token_(std::move(stop_token)) {}

    void Run() {
        signals_.async_wait([this](beast::error_code error, int) {
            if (!error) Stop();
        });
        Accept();
        std::cout << "http://" << host_ << '\n' << std::flush;
        io_.run();
        workers_.join();
    }

private:
    class Session : public std::enable_shared_from_this<Session> {
    public:
        Session(Service& service, tcp::socket socket, bool admitted)
            : service_(service), stream_(std::move(socket)),
              work_(asio::make_work_guard(service.io_)), admitted_(admitted) {}

        void Start() {
            if (!admitted_) {
                Send(Reject(http::status::service_unavailable, ErrorCode::resource_exhausted,
                            "HTTP admission capacity reached"), 1s);
                return;
            }
            parser_.header_limit(header_limit);
            parser_.body_limit(body_limit);
            stream_.expires_after(5s);
            http::async_read(stream_, buffer_, parser_,
                [self = shared_from_this()](beast::error_code error, std::size_t) {
                    if (!error) self->Dispatch(self->parser_.release());
                    else if (error == http::error::body_limit)
                        self->Send(Reject(http::status::payload_too_large,
                                          ErrorCode::invalid_argument, "Request body limit exceeded"));
                    else if (error == http::error::header_limit)
                        self->Send(Reject(http::status::request_header_fields_too_large,
                                          ErrorCode::invalid_argument, "Request header limit exceeded"));
                    else if (error.category() == http::make_error_code(http::error::bad_method).category())
                        self->Send(Reject(http::status::bad_request, ErrorCode::invalid_argument,
                                          "Malformed HTTP request"));
                    else self->Finish();
                });
        }

    private:
        void Dispatch(Request request) {
            if (request.version() != 11 || request.count(http::field::host) != 1 ||
                request[http::field::host] != service_.host_ ||
                request.count(http::field::origin) || request.count(http::field::expect)) {
                Send(Reject(http::status::bad_request, ErrorCode::invalid_argument,
                            "Expected HTTP/1.1 with the service Host and no Origin or Expect"));
                return;
            }
            const auto path = request.target();
            if (path == "/v1/ready" && request.method() == http::verb::get && request.body().empty()) {
                Send(Reply(http::status::ok, {{"status", "ok"}, {"protocol", "RecallFlow-HTTP/1"}}));
                return;
            }
            const bool stats = path == "/v1/stats";
            if (!stats && path != "/v1/search" && path != "/v1/get" && path != "/v1/insert" &&
                path != "/v1/upsert" && path != "/v1/shutdown" && path != "/v1/ready") {
                Send(Reject(http::status::not_found, ErrorCode::not_found, "Unknown endpoint"));
                return;
            }
            const auto method = stats ? http::verb::get : http::verb::post;
            if (path == "/v1/ready" || request.method() != method || (stats && !request.body().empty())) {
                Send(Reject(http::status::method_not_allowed, ErrorCode::invalid_argument,
                            "Method is not supported for this endpoint"));
                return;
            }
            if (!stats && (request.count(http::field::content_type) != 1 ||
                request[http::field::content_type] != "application/json")) {
                Send(Reject(http::status::unsupported_media_type, ErrorCode::invalid_argument,
                            "Expected Content-Type: application/json"));
                return;
            }
            if (path == "/v1/shutdown") {
                if (service_.stop_token_.empty() || request["X-RecallFlow-Stop-Token"] != service_.stop_token_ ||
                    request.body() != "{}") {
                    Send(Reject(http::status::forbidden, ErrorCode::invalid_argument,
                                "Shutdown capability is required"));
                    return;
                }
                service_.Stop();
                Send(Reply(http::status::ok, {{"status", "ok"}, {"state", "draining"}}));
                return;
            }
            std::string operation(path.substr(4));
            asio::post(service_.workers_, [self = shared_from_this(), operation = std::move(operation),
                                           body = std::move(request.body())] {
                auto response = self->Execute(operation, body);
                asio::post(self->service_.io_, [self, response = std::move(response)]() mutable {
                    self->Send(std::move(response));
                });
            });
        }

        Response MaintenanceStats() {
            const auto result = service_.engine_.Stats();
            if (const auto* error = std::get_if<Error>(&result)) {
                auto payload = ErrorReply(*error);
                return Reply(EngineStatus(payload), payload);
            }
            const auto& stats = std::get<EngineStats>(result);
            return Reply(http::status::ok, {
                {"status", "ok"},
                {"published_sequence", std::to_string(stats.published_sequence)},
                {"checkpoint_sequence", std::to_string(stats.checkpoint_sequence)},
                {"delta_records", std::to_string(stats.published_sequence - stats.checkpoint_sequence)},
                {"compactions_completed", std::to_string(stats.compactions_completed)},
                {"maintenance_failures", std::to_string(stats.maintenance_failures)}});
        }

        Response Execute(const std::string& operation, const std::string& body) {
            json::object request;
            try {
                if (operation == "stats") return MaintenanceStats();
                request = json::parse(body).as_object();
                const auto keys = request.size();
                const bool search = operation == "search";
                const bool get = operation == "get";
                const bool valid = search
                    ? request.contains("vector") && keys == (request.contains("k") ? 2 : 1)
                    : request.contains("id") && (get ? keys == 1 : keys == 2 && request.contains("vector"));
                if (!valid) throw std::invalid_argument("Unknown or missing request fields");
                request["operation"] = operation;
                auto payload = Invoke(service_.engine_, request, true);
                return Reply(EngineStatus(payload), payload);
            } catch (const boost::system::system_error& error) {
                return Reject(http::status::bad_request, ErrorCode::invalid_argument, error.what());
            } catch (const std::invalid_argument& error) {
                return Reject(http::status::bad_request, ErrorCode::invalid_argument, error.what());
            } catch (const std::exception&) {
                // A transport/internal error after dispatch cannot certify that a write did not apply.
                Error error{ErrorCode::io_error, "Unexpected failure while processing the request"};
                if (operation == "insert" || operation == "upsert")
                    error.write_effect = WriteEffect::may_have_applied;
                return Reply(http::status::internal_server_error, ErrorReply(error));
            }
        }

        void Send(Response response, std::chrono::seconds timeout = 5s) {
            response_ = std::move(response);
            stream_.expires_after(timeout);
            http::async_write(stream_, response_,
                [self = shared_from_this()](beast::error_code error, std::size_t) {
                    if (error || self->admitted_) {
                        self->Finish();
                        return;
                    }
                    // A TCP close with unread request bytes can reset the socket
                    // and hide the overload reply from the client on Windows.
                    self->stream_.socket().shutdown(tcp::socket::shutdown_send, error);
                    if (error) { self->Finish(); return; }
                    self->stream_.expires_after(1s);
                    self->DrainRejectedInput();
                });
        }

        void DrainRejectedInput() {
            stream_.async_read_some(asio::buffer(discard_),
                [self = shared_from_this()](beast::error_code error, std::size_t bytes) {
                    self->discarded_ += bytes;
                    if (error || self->discarded_ >= header_limit + body_limit) self->Finish();
                    else self->DrainRejectedInput();
                });
        }

        void Finish() {
            beast::error_code ignored;
            stream_.socket().shutdown(tcp::socket::shutdown_send, ignored);
            stream_.socket().close(ignored);
            if (admitted_) --service_.active_;
            else service_.reject_in_progress_ = false;
            work_.reset();
        }

        Service& service_;
        beast::tcp_stream stream_;
        asio::executor_work_guard<asio::io_context::executor_type> work_;
        bool admitted_;
        beast::flat_buffer buffer_{header_limit + body_limit};
        http::request_parser<http::string_body> parser_;
        Response response_;
        std::array<char, 4096> discard_{};
        std::size_t discarded_ = 0;
    };

    void Accept() {
        acceptor_.async_accept([this](beast::error_code error, tcp::socket socket) {
            if (!error) {
                if (active_ < capacity_) {
                    ++active_;
                    std::make_shared<Session>(*this, std::move(socket), true)->Start();
                } else if (!reject_in_progress_) {
                    reject_in_progress_ = true;
                    std::make_shared<Session>(*this, std::move(socket), false)->Start();
                }
            }
            if (acceptor_.is_open()) Accept();
        });
    }

    void Stop() {
        beast::error_code ignored;
        acceptor_.close(ignored);
        signals_.cancel(ignored);
    }

    Engine& engine_;
    asio::io_context io_{1};
    asio::thread_pool workers_;
    tcp::acceptor acceptor_;
    asio::signal_set signals_;
    unsigned capacity_;
    std::string host_;
    std::string stop_token_;
    unsigned active_ = 0;
    bool reject_in_progress_ = false;
};

unsigned Argument(std::wstring_view text, unsigned maximum, bool allow_zero) {
    unsigned value = 0;
    if (text.empty()) throw std::invalid_argument("Missing numeric argument");
    for (const auto digit : text) {
        if (digit < L'0' || digit > L'9' || value > maximum / 10)
            throw std::invalid_argument("Numeric argument out of range");
        value = value * 10 + static_cast<unsigned>(digit - L'0');
    }
    if ((!allow_zero && value == 0) || value > maximum)
        throw std::invalid_argument("Numeric argument out of range");
    return value;
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    if (argc < 3 || argc > 5) {
        std::cerr << "usage: vector_service <index-directory> <port|0> [workers=4] [queue=16]\n";
        return 2;
    }
    try {
        const auto port = static_cast<unsigned short>(Argument(argv[2], 65535, true));
        const auto workers = argc >= 4 ? Argument(argv[3], 32, false) : 4;
        const auto queue = argc >= 5 ? Argument(argv[4], 128, true) : 16;
        constexpr std::uint64_t mib = 1u << 20;
        EngineOptions options;
        options.memory = MemoryBudget{96 * mib, 8 * mib, 8 * mib, 8 * mib, 64 * mib, 8 * mib};
        options.rebuild_memory = options.memory;
        options.resources.background_workspace_bytes = 56 * mib;
        options.preserve_base_on_merge = true;
        options.checkpoint_trigger_vectors = 1024;
        options.maintenance_settle_flush = false;
        options.max_queries = workers;
        options.direct_reads = false;
        auto opened = Engine::Open(argv[1], options);
        if (const auto* error = std::get_if<Error>(&opened)) {
            std::cerr << json::serialize(ErrorReply(*error)) << '\n';
            return 1;
        }
        auto engine = std::move(std::get<std::unique_ptr<Engine>>(opened));
        char* token = nullptr;
        size_t token_size = 0;
        const auto env_status = _dupenv_s(&token, &token_size, "RECALLFLOW_STOP_TOKEN");
        const std::unique_ptr<char, decltype(&std::free)> token_owner(token, &std::free);
        if (env_status != 0) throw std::runtime_error("Cannot read shutdown capability");
        Service service(*engine, port, workers, queue, token ? token : "");
        service.Run();
        const auto closed = engine->Close();
        if (const auto* error = std::get_if<Error>(&closed)) {
            std::cerr << json::serialize(ErrorReply(*error)) << '\n';
            return 1;
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
