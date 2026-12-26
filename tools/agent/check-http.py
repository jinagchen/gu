"""Run two clients through one Engine, then verify receipts across restarts."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from uuid import uuid4

from http_client import Client

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from evaluation import check, static_fixture as fixture


def sustained(directory, service, ok):
    latest = {}
    receipts = []
    samples = []
    retries = 0

    def sample(client):
        point = ok(client.request("stats"))
        samples.append(point)
        assert int(point["published_sequence"]) == len(receipts), point
        assert int(point["delta_records"]) == len(receipts) - int(point["checkpoint_sequence"])
        assert int(point["maintenance_failures"]) == 0, point
        return point

    def update(client, sequence):
        nonlocal retries
        # Leave some IDs in older segments, and overwrite others across epochs.
        identifier = str(960000 + (sequence if sequence <= 64 else sequence % 32))
        fields = {"id": identifier, "vector": [float(sequence)] * 384}
        deadline = time.monotonic() + 30
        while True:
            result = client.request("upsert", fields)
            if result[0] != 503 or time.monotonic() >= deadline:
                break
            assert result[1]["code"] == "resource_exhausted" and result[1]["write_effect"] == "none"
            retries += 1
            time.sleep(.025)
        receipt = ok(result)
        assert receipt["id"] == identifier and int(receipt["sequence"]) == sequence, receipt
        receipts.append(receipt)
        latest[identifier] = (receipt["sequence"], fields["vector"])

    try:
        with service() as client:
            for sequence in range(1, 5633):
                update(client, sequence)
                if sequence % 128 == 0 or sequence in (5295, 5296):
                    sample(client)
            deadline = time.monotonic() + 15
            while int(samples[-1]["compactions_completed"]) == 0 and time.monotonic() < deadline:
                time.sleep(.05)
                sample(client)
            assert int(samples[-1]["compactions_completed"]) > 0, samples[-1]
            assert any(int(b["checkpoint_sequence"]) > int(a["checkpoint_sequence"]) and
                       int(b["delta_records"]) < int(a["delta_records"])
                       for a, b in zip(samples, samples[1:]))
        before_restart = int(samples[-1]["checkpoint_sequence"])
        with service() as client:
            assert int(sample(client)["checkpoint_sequence"]) >= before_restart
            for identifier, (version, vector) in latest.items():
                point = ok(client.request("get", {"id": identifier}))
                assert point["version"] == version and point["vector"] == vector
            update(client, len(receipts) + 1)
            sample(client)
        print(f"HTTP sustained: receipts={len(receipts)}, ids={len(latest)}, retries={retries}, "
              f"evidence={directory}")
    finally:
        fixture.dump_rows(directory / "service-receipts.jsonl", receipts)
        fixture.dump_rows(directory / "maintenance.jsonl", samples)


def run(args, directory):
    dimension = "384" if args.sustained else "4"
    fixture.main(["--output", str(directory), "--vectors", "48", "--dimension", dimension,
                  "--duration-ms", "1000", "--ops-per-second", "12"])
    subprocess.run([args.build, "--config", directory / "build.json"], check=True)
    token = secrets.token_urlsafe(24)
    index = directory / "index"
    vector = [30.0, 31.0, 32.0, 33.0]
    replacement = [-30.0, -31.0, -32.0, -33.0]
    receipts = []

    def start(workers, queue):
        return subprocess.Popen(
            [args.binary, index, "0", str(workers), str(queue)],
            stdout=subprocess.PIPE, text=True,
            env={**os.environ, "RECALLFLOW_STOP_TOKEN": token})

    def ready(process):
        with ThreadPoolExecutor(max_workers=1) as executor:
            line = executor.submit(process.stdout.readline)
            try:
                address = line.result(timeout=15).strip()
            except TimeoutError:
                process.kill()
                raise
        client = Client(address)
        assert client.request("ready") == (200, {"status": "ok", "protocol": "RecallFlow-HTTP/1"})
        return address, client

    def ok(result):
        status, payload = result
        assert status == 200 and payload["status"] == "ok", result
        return payload

    def stop(process, client):
        ok(client.request("shutdown", stop_token=token))
        assert process.wait(timeout=15) == 0

    @contextmanager
    def service():
        with start(4, 8) as process:
            try:
                _, client = ready(process)
                yield client
                stop(process, client)
            finally:
                if process.poll() is None:
                    process.kill()

    if args.sustained:
        return sustained(directory, service, ok)

    with start(4, 8) as process:
        try:
            address, first = ready(process)
            second = Client(address)
            if args.langchain:
                from langchain_adapter import create_http_tools
                tools = {tool.name: tool for tool in create_http_tools(address)}
                write = lambda op, fields: tools[op].invoke(fields)
            else:
                write = lambda op, fields: ok(second.request(op, fields))
            identifier = "18446744073709551600"
            fields = {"id": identifier, "vector": vector}
            first_started = time.perf_counter_ns()
            with ThreadPoolExecutor(max_workers=2) as executor:
                query = executor.submit(first.request, "search", {"vector": vector, "k": 3})
                insert = executor.submit(write, "insert", fields)
                overlapping_search = ok(query.result())
                receipt = insert.result()
            http_ns = time.perf_counter_ns() - first_started
            assert receipt["status"] == "ok"
            receipts.append(receipt)
            point = ok(first.request("get", {"id": identifier}))
            assert point["vector"] == vector and point["version"] == receipt["sequence"]
            status, duplicate = first.request("insert", fields)
            assert status == 409 and duplicate["code"] == "already_exists"
            assert duplicate["write_effect"] == "none"
            status, invalid = first.request("upsert", {**fields, "extra": 1})
            assert status == 400 and invalid["write_effect"] == "none"
            update = write("upsert", {**fields, "vector": replacement})
            assert int(update["sequence"]) == int(receipt["sequence"]) + 1
            receipts.append(update)
            answer = ok(first.request("search", {"vector": replacement, "k": 1}))
            assert answer["neighbors"][0]["id"] == identifier
            assert answer["neighbors"][0]["version"] == update["sequence"]
            fixture.dump_rows(directory / "service-receipts.jsonl", receipts)
            stop(process, first)
        finally:
            if process.poll() is None:
                process.kill()

    with start(1, 0) as process:
        try:
            _, client = ready(process)
            point = ok(client.request("get", {"id": identifier}))
            assert point["version"] == update["sequence"] and point["vector"] == replacement
            with socket.create_connection(("127.0.0.1", client.port), timeout=5) as stalled:
                stalled.sendall(b"GET /v1/ready HTTP/1.1\r\n")
                status, rejected = client.request("upsert", fields)
                assert status == 503 and rejected["code"] == "resource_exhausted"
                assert rejected["write_effect"] == "none"
            deadline = time.monotonic() + 5
            while True:
                confirmed = client.request("upsert", fields)
                if confirmed[0] != 503 or time.monotonic() >= deadline:
                    break
                time.sleep(.01)
            continued = ok(confirmed)
            assert int(continued["sequence"]) == int(update["sequence"]) + 1
            receipts.append(continued)
            fixture.dump_rows(directory / "service-receipts.jsonl", receipts)
            process.kill()
            process.wait(timeout=15)
        finally:
            if process.poll() is None:
                process.kill()

    with start(2, 1) as process:
        try:
            _, client = ready(process)
            point = ok(client.request("get", {"id": identifier}))
            assert point["version"] == continued["sequence"] and point["vector"] == vector
            last = ok(client.request("upsert", {**fields, "vector": replacement}))
            assert int(last["sequence"]) == int(continued["sequence"]) + 1
            receipts.append(last)
            fixture.dump_rows(directory / "service-receipts.jsonl", receipts)
            stop(process, client)
        finally:
            if process.poll() is None:
                process.kill()
    print(f"HTTP and Engine timing (ns): client pair={http_ns}, "
          f"Engine search={overlapping_search['engine_elapsed_ns']}; evidence={directory}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--output-parent", required=True, type=Path)
    parser.add_argument("--langchain", action="store_true")
    parser.add_argument("--sustained", action="store_true")
    args = parser.parse_args()
    args.binary, args.build = args.binary.resolve(), args.build.resolve()
    parent = args.output_parent.resolve()
    directory = parent / f"service-{uuid4().hex}"
    directory.mkdir(parents=True)
    run(args, directory)


if __name__ == "__main__":
    main()
