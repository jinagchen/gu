"""Standard-library client for one local RecallFlow service."""

import argparse
import http.client
import json
from urllib.parse import urlsplit


class Client:
    def __init__(self, address: str):
        url = urlsplit(address)
        if (url.scheme != "http" or url.netloc != f"127.0.0.1:{url.port}"
                or not url.port or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("Expected http://127.0.0.1:<port>")
        self.port = url.port

    def request(self, operation: str, fields: dict | None = None, *, stop_token=None):
        if operation not in {"ready", "stats", "search", "get", "insert", "upsert", "shutdown"}:
            raise ValueError("Unknown RecallFlow operation")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            headers = {"Content-Type": "application/json"}
            if stop_token is not None:
                headers["X-RecallFlow-Stop-Token"] = stop_token
            data = None if operation in {"ready", "stats"} else json.dumps(fields or {}, allow_nan=False)
            connection.request("GET" if data is None else "POST",
                               "/v1/" + operation, data, headers)
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address")
    parser.add_argument("operation", choices=("ready", "stats", "search", "get", "insert", "upsert"))
    parser.add_argument("fields", nargs="?", default="{}")
    args = parser.parse_args()
    try:
        status, reply = Client(args.address).request(args.operation, json.loads(args.fields))
        print(json.dumps(reply))
        return 0 if status == 200 else 1
    except (OSError, http.client.HTTPException) as error:
        effect = "may_have_applied" if args.operation in ("insert", "upsert") else "none"
        print(json.dumps({"status": "error", "code": "transport_error",
                          "message": str(error), "write_effect": effect}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
