"""Draw the stage 8 comparison and ablation figures from ``summary.json``.

Every figure is derived from the aggregated artifact only, so the pictures and
the tables in the report cannot drift apart. Missing groups are skipped instead
of drawn empty.

Usage:
    python tools/evaluation/stage8-figures.py --report D:/agent-io-stage8/report
"""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

COLORS = {"rw100": "#1f77b4", "rw95": "#d62728", "rw80": "#2ca02c"}
LABELS = {"rw100": "纯查询 rw100", "rw95": "5% 写入 rw95", "rw80": "20% 写入 rw80"}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def series(configurations, prefix):
    """Return configurations of one group keyed by their varying parameter."""
    picked = []
    for entry in configurations:
        label = entry["label"]
        if not label.startswith(prefix):
            continue
        suffix = label[len(prefix):].lstrip("-")
        picked.append((suffix, entry))
    return picked


def mean(entry, key):
    stat = entry["metrics"].get(key)
    return None if not stat else stat["mean"]


def spread(entry, key):
    stat = entry["metrics"].get(key)
    return None if not stat else (stat["min"], stat["max"])


def bar_by_ratio(entries, key, title, ylabel, path, scale=1.0, annotate="{:.2f}"):
    """One group of bars per write ratio, one bar per memory limit."""
    order = ("rw100", "rw95", "rw80")
    present = {suffix.split("-")[1] for suffix, _ in entries}
    ratios = [name for name in order if name in present] + \
        sorted(present - set(order))
    memories = sorted({int(suffix.split("-")[0].replace("mem", ""))
                       for suffix, _ in entries})
    figure, axes = plt.subplots(figsize=(7.2, 4.0))
    width = 0.8 / max(1, len(memories))
    for index, memory in enumerate(memories):
        values, lows, highs = [], [], []
        for ratio in ratios:
            entry = next((e for suffix, e in entries
                          if suffix == f"mem{memory}-{ratio}"), None)
            value = mean(entry, key) if entry else None
            bound = spread(entry, key) if entry else None
            values.append((value or 0) * scale)
            lows.append(((value or 0) - (bound[0] if bound else value or 0)) * scale)
            highs.append(((bound[1] if bound else value or 0) - (value or 0)) * scale)
        offset = index * width - width * (len(memories) - 1) / 2
        positions = [position + offset for position in range(len(ratios))]
        bars = axes.bar(positions, values, width, label=f"{memory} MiB",
                        color=plt.cm.Blues(0.35 + 0.2 * index),
                        yerr=[[max(0.0, item) for item in lows],
                              [max(0.0, item) for item in highs]], capsize=3,
                        error_kw={"elinewidth": 1, "ecolor": "#444444"})
        for bar, value in zip(bars, values):
            if value:
                axes.annotate(annotate.format(value),
                              (bar.get_x() + bar.get_width() / 2, value),
                              textcoords="offset points", xytext=(0, 3),
                              ha="center", fontsize=7)
    axes.set_xticks(list(range(len(ratios))))
    axes.set_xticklabels([LABELS.get(ratio, ratio) for ratio in ratios])
    axes.set_ylabel(ylabel)
    axes.set_title(title)
    if key == "recall":
        axes.set_ylim(0.9, 1.005)
    axes.legend(fontsize=8)
    axes.grid(axis="y", alpha=0.3)
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def latency_figure(entries, path):
    memories = sorted({int(suffix.split("-")[0].replace("mem", ""))
                       for suffix, _ in entries})
    figure, axes = plt.subplots(figsize=(7.2, 4.2))
    series_keys = (("p50_ms", "P50"), ("p95_ms", "P95"), ("p99_ms", "P99"))
    width = 0.8 / max(1, len(memories))
    for index, memory in enumerate(memories):
        positions, low_err, high_err, values = [], [], [], []
        offset = index * width - width * (len(memories) - 1) / 2
        for position, (key, _) in enumerate(series_keys):
            entry = next((e for suffix, e in entries
                          if suffix.startswith(f"mem{memory}-rw80")), None)
            value = mean(entry, key) if entry else None
            values.append(value or 0)
            lower = mean(entry, "p99_low_ms") if key == "p99_ms" and entry else value
            low_err.append(max(0.0, (value or 0) - (lower or 0)))
            high_err.append(0.0)
            positions.append(position + offset)
        bars = axes.bar(positions, values, width, label=f"{memory} MiB",
                        color=plt.cm.Oranges(0.35 + 0.2 * index),
                        yerr=[[max(0.0, item) for item in low_err],
                              [max(0.0, item) for item in high_err]], capsize=3,
                        error_kw={"elinewidth": 1, "ecolor": "#444444"})
        for bar, value in zip(bars, values):
            if value:
                axes.annotate(f"{value:.0f}", (bar.get_x() + bar.get_width() / 2, value),
                              textcoords="offset points", xytext=(0, 3),
                              ha="center", fontsize=7)
    if all(value > 0 for _, entry in entries for value in
           [mean(entry, key) or 0 for key, _ in series_keys]):
        axes.set_yscale("log")
    axes.set_xticks(list(range(len(series_keys))))
    axes.set_xticklabels([name for _, name in series_keys])
    axes.set_ylabel("端到端延迟 (ms，对数轴)")
    axes.set_title("20% 写入下的查询延迟（柱顶为直方图桶上界，误差棒下延至桶下界）")
    axes.legend(fontsize=8)
    axes.grid(axis="y", alpha=0.3, which="both")
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def peak_memory_figure(entries, limits_mib, path):
    labels, peaks, limits = [], [], []
    for limit in limits_mib:
        for suffix, entry in entries:
            if not suffix.startswith(f"mem{limit}-"):
                continue
            peak = entry["metrics"].get("peak_commit")
            labels.append(suffix)
            peaks.append((peak["max"] if peak else 0) / (1 << 20))
            limits.append(limit)
    figure, axes = plt.subplots(figsize=(7.2, 4.0))
    positions = range(len(labels))
    axes.bar(positions, peaks, 0.6, color="#4c72b0", label="实测峰值提交")
    for position, limit in zip(positions, limits):
        axes.hlines(limit, position - 0.35, position + 0.35, color="#d62728",
                    linewidth=1.6, label="预算" if position == 0 else None)
    for position, peak in zip(positions, peaks):
        axes.annotate(f"{peak:.0f}", (position, peak), textcoords="offset points",
                      xytext=(0, 3), ha="center", fontsize=7)
    axes.set_xticks(list(positions))
    axes.set_xticklabels(labels, rotation=30, ha="right", fontsize=8)
    axes.set_ylabel("峰值提交 (MiB)")
    axes.set_title("进程峰值提交与内存预算对比（Job Object 采样）")
    axes.legend(fontsize=8)
    axes.grid(axis="y", alpha=0.3)
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def single_axis(entries, key, title, ylabel, path, scale=1.0, digits="{:.2f}"):
    labels = [suffix for suffix, _ in entries]
    values = [(mean(entry, key) or 0) * scale for _, entry in entries]
    lows, highs = [], []
    for _, entry in entries:
        bound = spread(entry, key)
        value = (mean(entry, key) or 0) * scale
        lows.append(max(0.0, value - (bound[0] * scale if bound else value)))
        highs.append(max(0.0, (bound[1] * scale if bound else value) - value))
    figure, axes = plt.subplots(figsize=(7.2, 3.8))
    bars = axes.bar(range(len(labels)), values, 0.6, color="#55a868",
                    yerr=[lows, highs], capsize=3,
                    error_kw={"elinewidth": 1, "ecolor": "#444444"})
    for bar, value in zip(bars, values):
        axes.annotate(digits.format(value), (bar.get_x() + bar.get_width() / 2, value),
                      textcoords="offset points", xytext=(0, 3), ha="center", fontsize=8)
    axes.set_xticks(range(len(labels)))
    axes.set_xticklabels(labels, rotation=25, ha="right", fontsize=8)
    axes.set_ylabel(ylabel)
    axes.set_title(title)
    axes.grid(axis="y", alpha=0.3)
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    report = load(args.report / "summary.json")
    configurations = report["configurations"]
    drawn = []

    main_entries = series(configurations, "main")
    if main_entries:
        bar_by_ratio(main_entries, "recall", "Recall@10 与内存预算、写入比例",
                     "Recall@10", args.report / "fig-recall.png", annotate="{:.4f}")
        bar_by_ratio(main_entries, "p99_ms", "查询 P99 上界与内存预算、写入比例",
                     "P99 上界 (ms)", args.report / "fig-p99.png", annotate="{:.0f}")
        latency_figure(main_entries, args.report / "fig-latency.png")
        limits = sorted({int(suffix.split("-")[0].replace("mem", ""))
                         for suffix, _ in main_entries})
        peak_memory_figure(main_entries, limits, args.report / "fig-peak-memory.png")
        drawn += ["fig-recall.png", "fig-p99.png", "fig-latency.png", "fig-peak-memory.png"]

    concurrency = series(configurations, "conc")
    if concurrency:
        concurrency.sort(key=lambda item: int(item[0].split("-")[0].lstrip("w")))
        single_axis(concurrency, "query_qps", "查询吞吐与并发连接数（20% 写入）",
                    "完成吞吐 (QPS)", args.report / "fig-concurrency.png")
        drawn.append("fig-concurrency.png")

    shape = series(configurations, "shape")
    if shape:
        single_axis(shape, "query_qps", "负载形状对查询吞吐的影响",
                    "完成吞吐 (QPS)", args.report / "fig-shape-qps.png")
        single_axis(shape, "p99_ms", "负载形状对查询 P99 的影响",
                    "P99 上界 (ms)", args.report / "fig-shape-p99.png", digits="{:.0f}")
        drawn += ["fig-shape-qps.png", "fig-shape-p99.png"]

    writes = [(suffix, entry) for suffix, entry in main_entries
              if (mean(entry, "write_amplification") or 0) > 0]
    if writes:
        single_axis(writes, "write_amplification", "引擎写放大（WAL+检查点+合并 / 有效载荷）",
                    "写放大倍数", args.report / "fig-write-amp.png")
        single_axis(writes, "merge_bytes", "合并写入量", "合并字节 (MiB)",
                    args.report / "fig-merge-bytes.png", scale=1.0 / (1 << 20), digits="{:.1f}")
        drawn += ["fig-write-amp.png", "fig-merge-bytes.png"]

    print(f"{len(drawn)} figures -> {args.report}")
    for name in drawn:
        print("  ", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
