"""Aggregate stage 8 cells into the report tables and figures.

Reads every ``cell.json`` under a matrix root, groups the repetitions of one
configuration and reports mean, spread and worst case. Nothing here re-runs a
measurement; it only summarises artifacts that already exist.

Usage:
    python tools/evaluation/stage8-aggregate.py --root D:/agent-io-stage8/matrix \
        --output D:/agent-io-stage8/report
"""

import argparse
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

GROUPS = ("main", "concurrency", "shape")


def load_cells(root):
    cells = []
    for path in sorted(root.glob("*/cell.json")):
        try:
            cell = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # Older cells predate the maintenance block; the benchmark summary next
        # to them still carries it, so read the backlog from there.
        if not cell.get("maintenance"):
            summary = path.parent / "summary.json"
            if summary.is_file():
                try:
                    cell["maintenance"] = json.loads(
                        summary.read_text(encoding="utf-8")).get("maintenance", {})
                except (OSError, ValueError):
                    pass
        # The benchmark reports writes per operation kind; the cell keeps the
        # sum, but a cell written before that change carries null.
        confirmed = (cell.get("writes") or {}).get("confirmed_per_second")
        if confirmed is None:
            summary = path.parent / "summary.json"
            if summary.is_file():
                try:
                    written = json.loads(summary.read_text(encoding="utf-8")).get("writes") or {}
                except (OSError, ValueError):
                    written = {}
                total = 0.0
                for kind in ("insert", "upsert"):
                    total += float((written.get(kind) or {}).get(
                        "drained_confirmed_per_second") or 0.0)
                cell.setdefault("writes", {})["confirmed_per_second"] = total or None
        cells.append(cell)
    return cells


def base_label(cell):
    label = cell.get("label", "")
    if "-r" in label:
        head, _, tail = label.rpartition("-r")
        if tail.isdigit():
            return head
    return label


def bound(latency, fraction, field):
    value = (latency or {}).get(str(fraction))
    return None if value is None else value[field] / 1e6


def upper(latency, fraction):
    """Upper bound of the bucket holding ``fraction`` (keys are 0.5/0.95/0.99)."""
    return bound(latency, fraction, "high_ns")


def lower(latency, fraction):
    return bound(latency, fraction, "low_ns")


def number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def summarise(cell):
    engine = cell.get("engine", {}) or {}
    configuration = cell.get("configured", {}) or {}
    latency_ok = ((cell.get("latency_ms") or {}).get("ok") or {}).get("end_to_end")
    payload_bytes = (number(cell.get("requests", {}).get("insert", {}).get("succeeded")) +
                     number(cell.get("requests", {}).get("upsert", {}).get("succeeded"))) * \
        configuration.get("dimension", 0) * 4
    written = number(engine.get("wal_bytes_written")) + \
        number(engine.get("checkpoint_bytes_written")) + number(engine.get("merge_bytes_written"))
    # A full compaction rewrites every live vector no matter how few bytes were
    # written, so a single ratio would only report the schedule, not the cost of
    # one write. Report the incremental cost and the compaction cost apart.
    live_bytes = number((cell.get("maintenance") or {}).get("live_vectors")) * \
        configuration.get("dimension", 0) * 4
    incremental = number(engine.get("wal_bytes_written")) + \
        number(engine.get("checkpoint_bytes_written"))
    return {
        "recall": cell["evaluation"].get("recall_mean"),
        "query_succeeded": number(cell.get("requests", {}).get("query", {}).get("succeeded")),
        "query_scheduled": number(cell.get("requests", {}).get("query", {}).get("scheduled")),
        "query_rejected": number(cell.get("requests", {}).get("query", {}).get("rejected")),
        "writes_ok": number(cell.get("requests", {}).get("insert", {}).get("succeeded")) +
            number(cell.get("requests", {}).get("upsert", {}).get("succeeded")),
        "writes_scheduled": number(cell.get("requests", {}).get("insert", {}).get("scheduled")) +
            number(cell.get("requests", {}).get("upsert", {}).get("scheduled")),
        "query_qps": cell.get("throughput", {}).get("drained_qps"),
        "write_qps": (cell.get("writes") or {}).get("confirmed_per_second"),
        "p50_ms": upper(latency_ok, 0.5),
        "p95_ms": upper(latency_ok, 0.95),
        "p99_ms": upper(latency_ok, 0.99),
        "p99_low_ms": lower(latency_ok, 0.99),
        "write_p99_ms": upper(((cell.get("latency_ms") or {}).get("ok") or {}).get("service"), 0.99),
        "total_qps": ((cell.get("throughput", {}).get("drained_qps") or 0.0) +
                      ((cell.get("writes") or {}).get("confirmed_per_second") or 0.0)),
        "peak_commit": cell.get("job", {}).get("kernel_peak_job_commit_bytes"),
        "read_bytes": number(engine.get("io_read_bytes_completed")),
        "wal_bytes": number(engine.get("wal_bytes_written")),
        "checkpoint_bytes": number(engine.get("checkpoint_bytes_written")),
        "merge_bytes": number(engine.get("merge_bytes_written")),
        "write_amplification": (written / payload_bytes) if payload_bytes else None,
        "incremental_amplification": (incremental / payload_bytes) if payload_bytes else None,
        "compaction_amplification": (number(engine.get("merge_bytes_written")) / live_bytes)
        if live_bytes else None,
        "merge_backlog": number((cell.get("maintenance") or {}).get("merge_backlog_bytes")),
        "maintenance_failures": number((cell.get("maintenance") or {}).get("maintenance_failures")),
        "segments_pending": number((cell.get("maintenance") or {}).get("segments_pending_reclamation")),
        "error_rate": ((number(cell.get("requests", {}).get("query", {}).get("failed")) +
                        number(cell.get("requests", {}).get("query", {}).get("rejected"))) /
                       max(1, number(cell.get("requests", {}).get("query", {}).get("scheduled")))),
        "verdict": cell.get("evaluation", {}).get("verdict"),
        "check_exit": cell.get("exit_codes", {}).get("check"),
        "snapshots": cell.get("evaluation", {}).get("snapshots"),
        "acknowledged": cell.get("evaluation", {}).get("acknowledged_writes"),
    }


def group(cells):
    grouped = {}
    for cell in cells:
        grouped.setdefault(base_label(cell), []).append(cell)
    return grouped


def stats(values):
    clean = [value for value in values if value is not None]
    if not clean:
        return None
    return {"count": len(clean), "mean": statistics.fmean(clean),
            "min": min(clean), "max": max(clean),
            "stdev": statistics.stdev(clean) if len(clean) > 1 else 0.0}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    cells = load_cells(root)
    if not cells:
        raise SystemExit(f"no cell.json under {root}")
    grouped = group(cells)

    report = {"schema_version": 1, "purpose": "stage8_b_validation",
              "root": str(root), "configurations": [], "cells": []}
    for label in sorted(grouped):
        runs = grouped[label]
        first = runs[0]
        metrics = [summarise(cell) for cell in runs]
        entry = {
            "label": label,
            "configured": first.get("configured", {}),
            "runs": len(runs),
            "verdicts": sorted({item["verdict"] for item in metrics}),
            "metrics": {key: stats([item[key] for item in metrics])
                        for key in ("recall", "query_qps", "write_qps", "total_qps",
                                    "p50_ms", "p95_ms",
                                    "p99_ms", "p99_low_ms", "peak_commit", "read_bytes",
                                    "write_amplification", "checkpoint_bytes", "merge_bytes",
                                    "incremental_amplification", "compaction_amplification",
                                    "merge_backlog", "maintenance_failures", "error_rate")},
            "requests": {"query_succeeded": [item["query_succeeded"] for item in metrics],
                         "query_scheduled": [item["query_scheduled"] for item in metrics],
                         "writes_ok": [item["writes_ok"] for item in metrics],
                         "writes_scheduled": [item["writes_scheduled"] for item in metrics]},
        }
        report["configurations"].append(entry)
        report["cells"].extend({**item, "label": cell["label"]} for item, cell in zip(metrics, runs))

    (output / "summary.json").write_text(json.dumps(report, indent=2) + "\n",
                                         encoding="utf-8", newline="\n")

    with (output / "table.csv").open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("configuration,runs,verdict,recall_mean,recall_min,recall_max,"
                     "query_qps_mean,p50_ms_mean,p95_ms_mean,p99_low_ms_mean,p99_high_ms_mean,"
                     "peak_commit_max,write_amp_mean,merge_bytes_mean\n")
        for entry in report["configurations"]:
            metrics = entry["metrics"]

            def value(key, field="mean", digits=3):
                stat = metrics.get(key)
                return "" if not stat else f"{stat[field]:.{digits}f}"
            handle.write(",".join([
                entry["label"], str(entry["runs"]), "+".join(entry["verdicts"]),
                value("recall"), value("recall", "min"), value("recall", "max"),
                value("query_qps", digits=2), value("p50_ms", digits=2),
                value("p95_ms", digits=2), value("p99_low_ms", digits=2),
                value("p99_ms", digits=2),
                value("peak_commit", "max", 0), value("write_amplification"),
                value("merge_bytes", digits=0)]) + "\n")

    # The markdown table is the one pasted into the delivery document: it lists
    # every metric the protocol demands, with the spread next to the mean.
    def cell_text(metrics, key, field="mean", digits=3, scale=1.0):
        stat = metrics.get(key)
        if not stat:
            return "—"
        return f"{stat[field] / scale:.{digits}f}"

    with (output / "table.md").open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("| 配置 | 次数 | 判定 | Recall@10 | 门槛 | σ(Recall) | 查询 QPS | 写入 QPS | "
                     "总 ops/s | P50 ms | P95 ms | P99 ms | 峰值提交 MiB | 读取 MiB | 增量写放大 | "
                     "压实放大 | 合并 MiB | 合并积压 KiB | 维护失败 | 错误率 |\n")
        handle.write("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | "
                     "--- | --- | --- | --- | --- | --- | --- | --- |\n")
        for entry in report["configurations"]:
            metrics = entry["metrics"]
            p99 = metrics.get("p99_ms")
            p99_low = metrics.get("p99_low_ms")
            span = (f"{p99_low['mean']:.0f}–{p99['mean']:.0f}"
                    if p99 and p99_low else "—")
            handle.write("| " + " | ".join([
                entry["label"], str(entry["runs"]), "+".join(entry["verdicts"]),
                cell_text(metrics, "recall", digits=4),
                # The checker's verdict only means the artifacts are complete
                # and scorable; the 0.85 recall gate is a separate acceptance
                # criterion and has to be shown next to it.
                "是" if (metrics.get("recall") and metrics["recall"]["mean"] >= 0.85)
                else ("否" if metrics.get("recall") else "—"),
                cell_text(metrics, "recall", "stdev", 4),
                cell_text(metrics, "query_qps", digits=2),
                cell_text(metrics, "write_qps", digits=2),
                cell_text(metrics, "total_qps", digits=2),
                cell_text(metrics, "p50_ms", digits=1),
                cell_text(metrics, "p95_ms", digits=1),
                span,
                cell_text(metrics, "peak_commit", "max", 1, 1 << 20),
                cell_text(metrics, "read_bytes", digits=1, scale=1 << 20),
                cell_text(metrics, "incremental_amplification", digits=2),
                cell_text(metrics, "compaction_amplification", digits=2),
                cell_text(metrics, "merge_bytes", digits=1, scale=1 << 20),
                cell_text(metrics, "merge_backlog", "max", 1, 1 << 10),
                cell_text(metrics, "maintenance_failures", "max", 0),
                f"{metrics['error_rate']['mean'] * 100:.2f}%" if metrics.get("error_rate")
                else "—",
            ]) + " |\n")

    print(f"{len(report['configurations'])} configurations from {len(cells)} runs")
    for entry in report["configurations"]:
        metrics = entry["metrics"]
        recall = metrics.get("recall")
        qps = metrics.get("query_qps")
        p99 = metrics.get("p99_ms")
        p99_low = metrics.get("p99_low_ms")
        recall_text = f"{recall['mean']:.4f}" if recall else "n/a"
        qps_text = f"{qps['mean']:.2f}" if qps else "n/a"
        p99_text = (f"[{p99_low['mean']:.0f},{p99['mean']:.0f})"
                    if p99 and p99_low else "n/a")
        print(f"{entry['label']:<28} runs={entry['runs']} "
              f"verdict={'+'.join(entry['verdicts'])} recall={recall_text} "
              f"qps={qps_text} p99={p99_text}ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
