"""Summarize one directly paired V0/V2 campaign; never join the V1 comparisons."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median

import numpy as np
from matplotlib.lines import Line2D
from pair import validate_sources
from plot import COLORS, GRID, INK, MUTED, plt, save, stack_curve, stale_curve, tr
from records import metrics, parse, require, write_csv
from run import IMAGE, digest

VERSIONS = ("V0", "V2")
GROUPS = ("all", "t3", "overlap", "scan-icount", "overlap-icount")
KEYS = ["group", "suite", "case", "metric"]


def measures(boot):
    """Keep window maxima separate from the specific interrupt that woke the probe."""
    data = {(s, c, m): v for s, c, m, v in metrics(boot)}
    for tick in boot["tick"]:
        if tick["probe"] == "1":
            n = tick["background"]
            data["T3", n, "wake_stale_pops"] = int(tick["stale_pops"])
            data["T3", n, "wake_check_us"] = int(tick["check_ns"]) / 1e3
    for row in boot["expiry"]:
        n = row["live"]
        data["Expiry", n, "per_event_us"] = data["Expiry", n, "check_us"] / int(n)
    return data


def read_batch(root):
    data, curves, sources = {}, {}, {}
    info = {"batch": root.parent.name, "pair": "v0-v2", "groups": {}}
    for group in GROUPS:
        suite, _, clock = group.partition("-")
        versions = {}
        for label in VERSIONS:
            path = root / group / label
            meta = json.loads((path / "manifest.json").read_text())
            require(
                meta.get("pair") == "v0-v2" and meta["label"] == label
                and meta["suite"] == suite and meta.get("clock", "") == clock,
                f"wrong version, suite or clock in {path}",
            )
            for field in ("rustc", "emulator", "quick", "order"):
                require(info.setdefault(field, meta[field]) == meta[field], f"mixed {field}")
            cfg = digest(path / "config.toml")
            require(info.setdefault("config_sha256", cfg) == cfg, "mixed platforms")
            src = meta["sources"]
            require(sources.setdefault(label, src) == src, f"{label} changed during capture")
            require(digest(path / IMAGE) == meta["image_sha256"], f"wrong image in {path}")
            boots = [parse(path / f"boot-{i + 1}.log", meta) for i in range(meta["runs"])]
            versions[label] = [measures(b) for b in boots]
            if group == "all":
                y = stale_curve(boots, "continuous")
                curves["T1", label] = (range(1, len(y) + 1), y)
                curves["T4", label] = stack_curve(boots, "timed")
            info["groups"].setdefault(group, {})[label] = meta["image_sha256"]

        a, b = versions["V0"], versions["V2"]
        require(len(a) == len(b) > 0, f"unpaired boots in {group}")
        require(all(r.keys() == a[0].keys() for r in a + b), f"incompatible metrics in {group}")
        info["groups"][group]["pairs"] = len(a)
        for key in a[0]:
            data[(group, *key)] = np.array([(x[key], y[key]) for x, y in zip(a, b)], dtype=float)

    validate_sources("v0-v2", sources["V0"], sources["V2"])
    info["sources"] = sources
    return data, curves, info


def export(out, data, curves, info):
    axes = {"T1": ("completed", "stale"), "T4": ("ns_after_exit", "retained_MiB")}
    write_csv(
        out / "pairs.csv", KEYS + ["pair", *VERSIONS],
        ([*key, i, *row] for key, pairs in data.items() for i, row in enumerate(pairs, 1)),
    )
    write_csv(
        out / "curves.csv", ["suite", "version", "x_metric", "y_metric", "x", "y"],
        ([suite, label, *axes[suite], x, y] for (suite, label), series in curves.items() for x, y in zip(*series)),
    )
    rows = []
    for key, pairs in data.items():
        a, b = map(float, np.median(pairs, axis=0))
        delta = round(b - a, 9)  # Same rounding order as plot.compare().
        diff = pairs[:, 1] - pairs[:, 0]
        rows.append([
            *key, len(pairs), a, b, delta,
            round(100 * delta / a, 6) if a else "", round(median(diff), 9),
            int(sum(diff < 0)), int(sum(diff == 0)), int(sum(diff > 0)),
        ])
    write_csv(
        out / "overview.csv",
        KEYS + ["pairs", "V0_median", "V2_median", "delta", "delta_percent",
                "median_pair_delta", "V2_lower", "equal", "V2_higher"], rows,
    )
    info["table_sha256"] = {p: digest(out / p) for p in ("pairs.csv", "curves.csv", "overview.csv")}
    (out / "manifest.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")


def read_archive(root):
    """Redraw from the small exported tables without QEMU or original logs."""
    data, curves = {}, {}
    info = json.loads((root / "manifest.json").read_text())
    require(info["pair"] == "v0-v2", "expected a V0/V2 archive")
    for table in ("pairs.csv", "curves.csv"):
        require(digest(root / table) == info["table_sha256"][table], f"modified {table}")
    with (root / "pairs.csv").open() as f:
        for row in csv.DictReader(f):
            key = tuple(row[k] for k in KEYS)
            pairs = data.setdefault(key, [])
            require(int(row["pair"]) == len(pairs) + 1, f"missing pair in {key}")
            pairs.append([float(row[v]) for v in VERSIONS])
    for key, pairs in data.items():
        require(len(pairs) == info["groups"][key[0]]["pairs"], f"incomplete {key}")
        data[key] = np.array(pairs)
    with (root / "curves.csv").open() as f:
        for row in csv.DictReader(f):
            x, y = curves.setdefault((row["suite"], row["version"]), ([], []))
            x.append(int(row["x"]))
            y.append(float(row["y"]))
    return data, curves, info


def paired_points(ax, data, metric):
    """T3 samples are from the dedicated paired boots, not the smaller all run."""
    cases = ["0", "256", "2048"]
    for i, case in enumerate(cases):
        pairs = data["t3", "T3", case, metric]
        for j, (samples, color) in enumerate(zip(pairs.T, COLORS)):
            x = i + (j - 0.5) * 0.39
            jitter = np.linspace(-0.11, 0.11, len(samples)) if len(samples) > 1 else 0
            ax.scatter(x + jitter, samples, s=21, color=color, alpha=0.5, marker="os"[j], linewidths=0)
            mid = np.median(samples)
            ax.hlines(mid, x - 0.15, x + 0.15, color=color, lw=2.4, zorder=3)
            # A common row keeps the median labels separate from individual outliers.
            ax.text(x, 0.955, f"{mid:g}", transform=ax.get_xaxis_transform(), va="center",
                    ha="center", fontsize=9, color=color)
    ax.set_xticks(range(len(cases)), cases)
    ax.set(xlim=(-0.52, 2.52), ylim=(0, ax.get_ylim()[1] * 1.15), ylabel=tr("时间（µs）", "Time (µs)"),
           xlabel=tr("背景请求数", "Background requests"))


def cost_bars(ax, data, suite, metric, cases, label):
    for i, case in enumerate(cases):
        pairs = data["scan-icount", suite, str(case), metric]
        for j, (samples, color) in enumerate(zip(pairs.T, COLORS)):
            x = i + (j - 0.5) * 0.39
            ax.bar(x, np.median(samples), width=0.32, color=color, alpha=0.94)
            ax.vlines(x, min(samples), max(samples), color=INK, lw=1.4)
            ax.annotate(f"{np.median(samples):.3f}", (x, max(samples)), xytext=(0, 5),
                        textcoords="offset points", ha="center", fontsize=9, color=color)
    ax.set_xticks(range(len(cases)), cases)
    ax.set(xlim=(-0.52, 3.52), ylim=(0, ax.get_ylim()[1] * 1.17),
           ylabel=tr("虚拟时间（µs）", "Virtual time (µs)"), xlabel=label)


def render(out, data, curves, info):
    fig, axes = plt.subplots(3, 2, figsize=(12, 10.7))
    fig.subplots_adjust(left=0.075, right=0.975, top=0.907, bottom=0.105,
                        wspace=0.24, hspace=0.59)
    title = tr("ArceOS 定时器", "ArceOS timers")
    if info["quick"]:
        title += tr("（快速验证）", " (quick check)")
    fig.text(0.075, 0.975, title, fontsize=12, va="center")
    fig.legend(
        handles=[
            Line2D([], [], color=MUTED, marker="o", ms=4, ls="none", label=tr("单轮", "Run")),
            Line2D([], [], color=MUTED, label=tr("中位数", "Median")),
            Line2D([], [], color=COLORS[0], lw=2.5, label=tr("V0  惰性删除", "V0  Lazy deletion")),
            Line2D([], [], color=COLORS[1], lw=2.5, label=tr("V2  BTreeMap 主动删除", "V2  BTreeMap removal")),
        ],
        loc="center right", bbox_to_anchor=(0.975, 0.975), ncol=4,
        handlelength=1.8, columnspacing=1.5, fontsize=9.5, borderaxespad=0,
    )

    def panel(letter, title, group, condition=""):
        ax = axes.flat["ABCDEF".index(letter)]
        ax.set_title(f"({letter}) {title}", loc="left")
        n = info["groups"][group]["pairs"]
        label = f"{condition}    n = {n}" if condition else f"n = {n}"
        ax.set_title(label, loc="right", fontsize=9.5, color=MUTED)
        return ax

    ax = panel("A", tr("连续请求下的失效事件", "Continuous requests"),
               "all", tr("超时 500 ms", "500 ms timeout"))
    for version, color in zip(VERSIONS, COLORS):
        x, y = curves["T1", version]
        ax.plot(x, y, color=color)
    size = len(x)
    ax.set_xticks(np.arange(5) * (size // 4))
    ax.set_yticks(np.arange(5) * (size // 4))
    ax.set(xlim=(0, size), ylim=(-0.035 * size, max(size, ax.get_ylim()[1]) * 1.03),
           xlabel=tr("已完成请求数", "Completed requests"), ylabel=tr("失效事件数", "Stale events"))

    ax = panel("B", tr("任务退出后的内核栈回收", "Kernel stack reclamation"), "all", "32 × 256 KiB")
    for version, color in zip(VERSIONS, COLORS):
        x, y = curves["T4", version]
        ax.step(np.asarray(x) / 1e9, y, where="post", color=color)
    for x, label in ((2, tr("原定截止", "Deadline")), (2.5, tr("辅助任务退出", "Helper exit"))):
        ax.axvline(x, ymax=0.87, color=MUTED, lw=0.9, ls=":", zorder=1)
        ax.text(x, 8.85, label, color=MUTED, fontsize=8.5, ha="center")
    ax.set(xlim=(-0.025, 3.04), ylim=(-0.3, 9.7), yticks=[0, 2, 4, 6, 8],
           ylabel=tr("未释放的内核栈（MiB）", "Retained stacks (MiB)"),
           xlabel=tr("距最后一个任务退出的时间（s）", "Time since last task exit (s)"))

    ax = panel("C", tr("唤醒中断的回调耗时", "Timer callback at wakeup"), "t3")
    paired_points(ax, data, "callback_us")
    ax = panel("D", tr("端到端唤醒延迟", "End-to-end wakeup latency"), "t3")
    paired_points(ax, data, "wake_late_us")

    ax = panel("E", tr("单次提前返回开销", "Cost per early return"), "scan-icount", "QEMU icount")
    cost_bars(ax, data, "Scan", "mean_us", [0, 64, 256, 1024], tr("有效背景事件数", "Live background timers"))
    ax = panel("F", tr("自然到期的单事件开销", "Cost per natural expiry"), "scan-icount", "QEMU icount")
    cost_bars(ax, data, "Expiry", "per_event_us", [1, 64, 256, 1024], tr("集中到期事件数", "Timers due together"))

    # Keep the separate overlap workload out of the T3 distributions.
    overlap = data["overlap", "Overlap", "1024_cancel", "total_us"]
    fig.add_artist(Line2D([0.075, 0.975], [0.045, 0.045], transform=fig.transFigure, lw=0.8, color=GRID))
    label = tr("连续取消下的唤醒延迟中位数（1024 个有效事件）",
               "Median wakeup latency during repeated cancellation (1024 live timers)")
    fig.text(0.075, 0.019, f"{label}   n = {len(overlap)}", fontsize=10)
    for x, version, color, value in zip((0.81, 0.975), VERSIONS, COLORS, np.median(overlap, axis=0)):
        fig.text(x, 0.019, f"{version}   {value:g} µs", color=color, ha="right", fontsize=10)
    save(fig, out, "overview")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="v0-v2 directory of one direct campaign")
    parser.add_argument("--out", type=Path, help="output directory (default: input directory)")
    parser.add_argument("--from-tables", action="store_true", help="redraw using the saved CSVs and manifest")
    args = parser.parse_args()
    out = args.out or args.root
    out.mkdir(parents=True, exist_ok=True)
    if args.from_tables:
        data, curves, info = read_archive(args.root)
    else:
        data, curves, info = read_batch(args.root)
        export(out, data, curves, info)
    render(out, data, curves, info)
    print("Overview:", out / "overview.png")


if __name__ == "__main__":
    main()
