"""Render phase-one audit CSVs. Never extrapolate an interrupted measurement."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt


def load(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def series(batch):
    for name, color in (("c16", "#0063AE"), ("c14", "#00816A"), ("d8", "#CC4C21"),
                        ("e14", "#8765B5"), ("e16", "#8765B5")):
        folder = batch / "evidence" / name
        if not (folder / "minutes.csv").exists():
            continue
        data = rows(folder / "minutes.csv")
        if not data:
            continue
        times = [int(float(r["end_s"]) / 60) for r in data]
        label = name.upper() + "  (n=" + f"{sum(int(r['query_ok_by_arrival']) for r in data):,})"
        yield name, color, label, times, data, rows(folder / "first.csv")


def attribution(batch, output, name):
    groups = load(batch / "evidence" / name / "windows.json")
    phases = (("lock", "View lock", "#DA773F"), ("base", "Base", "#2269A7"),
              ("incremental", "Disk increments", "#0C8975"), ("refine", "Refine", "#9370AC"),
              ("delta", "RAM delta", "#C8A746"), ("versions", "Versions", "#60758A"),
              ("admission", "Other API", "#B4C2CF"))
    fig, axes = plt.subplots(1, 2, figsize=(12, 5), layout="constrained", width_ratios=[1, 2])
    labels, data = [], []
    for cohort in ("all", "slow"):
        for left in (0, 600, 1200):
            group = groups[f"{left}-{left+600}"]["attribution"]["query"][cohort]
            data.append(group)
            cohort_label = "All" if cohort == "all" else "Slowest 1%"
            labels.append(f"{cohort_label}   {left//60}–{left//60+10}m   n={group['n']:,}")
    y = [0, 1, 2, 3.5, 4.5, 5.5]
    axes[0].barh(y, [r["queue_ns"] / 1e6 for r in data], color="#47556F", height=.68)
    axes[0].set_yticks(y, labels)
    axes[1].set_yticks([])
    start = [0.] * len(data)
    for key, label, color in phases:
        durations = [r[key + "_ns"] / 1e6 for r in data]
        axes[1].barh(y, durations, left=start, height=.68, color=color, label=label)
        start = [a + b for a, b in zip(start, durations)]
    for panel, title in zip(axes, ("Queue (ms)", "Inside API (ms)")):
        panel.invert_yaxis()
        panel.set_title(title, loc="left")
        panel.set_axisbelow(True)
        panel.grid(axis="x", lw=.6, color="#E1E7ED")
    axes[1].legend(loc="upper center", bbox_to_anchor=(.5, -.09), ncols=4, fontsize=8,
                   frameon=False)
    fig.suptitle(f"{name.upper()}  |  Mean time per successful query · same cohorts, different scales",
                 weight="bold")
    fig.savefig(output / "attribution.png", dpi=170)
    plt.close(fig)


def draw(batch, output):
    plt.rcParams.update({"axes.spines.right": False, "axes.spines.top": False,
                         "font.family": "DejaVu Sans", "font.size": 10,
                         "axes.labelcolor": "#29405D", "axes.edgecolor": "#94A4B3"})
    tail, ax = plt.subplots(figsize=(11, 5.1), layout="constrained")
    pressure, axes = plt.subplots(4, 1, sharex=True, figsize=(11, 9), layout="constrained")
    for axis in [ax, *axes]:
        axis.grid(axis="y", linewidth=.55, color="#E1E7ED")
        axis.set_xlim(.5, 30.5)
        axis.set_xticks([1, 5, 10, 15, 20, 25, 30])
    ax.set_title("Query P99 by scheduled minute  |  successful requests", loc="left", weight="bold")
    ax.set_ylabel("End-to-end latency (ms)")
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter("{x:,.0f}"))
    ax.set_xlabel("Minute ending at t (min)  ·  1,152 planned queries per minute")
    ax.axhline(150, color="#748AA2", linestyle=":", label="Sprint: 150 ms")
    ax.axhline(750, color="#7A4141", linestyle=":", label="Team: 750 ms")
    axes[0].set_title("Write confirmations and maintenance pressure  |  4.8 writes/s offered",
                      loc="left", weight="bold")
    axes[0].plot(range(1, 31), [288 * i for i in range(1, 31)], color="#748AA2",
                 linestyle=":", label="Planned")
    axes[-1].set_xlabel("Minute ending at t (min)  ·  counters at last sample in each minute")
    fields = (("write_cumulative_ok", "Confirmed writes"), ("active_disk_segments", "Active segments"),
              ("compactions_completed", "Merges"), ("peak_merge_backlog_bytes", "Unflushed peak (KiB)"))
    for name, color, label, times, data, first in series(batch):
        style = dict(color=color, label=label, marker=".", lw=1.6,
                     linestyle="--" if name.startswith("e") else "-")
        def values(key, factor=1):
            return [float(r[key]) / factor if r.get(key) else float("nan") for r in data]
        latency = values("query_e2e_p99_ms")
        ax.plot(times, latency, **style)
        client = [int(issue["completed"]) / 60e9 for issue in first
                  if issue.get("error") == "Client queue is full"]
        if client:
            x = min(client)
            i = next((i for i, t in enumerate(times) if t >= x), None)
            if i is not None:
                ax.scatter([times[i]], [latency[i]], facecolor="white", edgecolor=color,
                           marker="s", linewidth=1.7, zorder=4)
                axes[0].scatter([times[i]], [values("write_cumulative_ok")[i]], marker="v",
                                color=color, zorder=4)
        n_write = sum(int(r["write_ok_by_arrival"]) for r in data)
        style["label"] = f"{name.upper()}  (n={n_write:,} writes)"
        for panel, (field, ylabel) in zip(axes, fields):
            panel.plot(times, values(field, 1024 if field.endswith("bytes") else 1), **style)
            panel.set_ylabel(ylabel)
        if name.startswith("e"):
            attribution(batch, output, name)
        if name == "d8":
            for issue in first:
                if issue["issue"] != "no_pair":
                    continue
                x = int(issue["start"]) / 60e9
                for panel in [ax, *axes]:
                    panel.axvline(x, color=color, alpha=.65, ls=":")
                axes[0].text(x, .92, "  D8: no pair", transform=axes[0].get_xaxis_transform(),
                             color=color, va="top")
            slot = next((int(r["completed_ns"]) / 60e9 for r in
                         map(json.loads, (batch / "runs/d8/writes.jsonl").read_bytes().splitlines())
                         if (r.get("error") or {}).get("message", "").startswith("Delta slot")), None)
            if slot is not None:
                for panel in axes:
                    panel.axvline(slot, color=color, alpha=.65, ls="--")
                axes[0].text(slot, .3, "  D8: slots full", transform=axes[0].get_xaxis_transform(),
                             color=color, va="top")
    ax.text(.99, .025, "Square: first minute with a full client queue",
            transform=ax.transAxes, ha="right", fontsize=8, color="#34475A")
    for panel in (ax, axes[0]):
        panel.legend(loc="upper center", bbox_to_anchor=(.5, -.22 if panel == ax else -.02),
                     frameon=False, ncols=3, fontsize=9)
    axes[-1].axhline(70, color="#748AA2", linestyle=":")
    for fig, name in ((tail, "query-p99"), (pressure, "maintenance")):
        fig.savefig(output / (name + ".png"), dpi=180)
        plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    opt = parser.parse_args()
    opt.output.mkdir(exist_ok=True, parents=True)
    draw(opt.batch, opt.output)
