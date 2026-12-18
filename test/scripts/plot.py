"""Render one recorded version, or compare two compatible versions without rerunning QEMU."""

import argparse
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import numpy as np
from matplotlib import font_manager
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from records import collect, metrics, require, write_csv

INK, MUTED, GRID = "#172b43", "#526879", "#e1e8ef"
COLORS = ["#096e97", "#d55e23"]
AVAILABLE = {f.name for f in font_manager.fontManager.ttflist}
ZH = next(
    (
        f
        for f in [
            "PingFang SC",
            "Noto Sans CJK SC",
            "Microsoft YaHei",
            "Hiragino Sans GB",
            "WenQuanYi Micro Hei",
            "Heiti SC",
        ]
        if f in AVAILABLE
    ),
    None,
)


def tr(cn, en):
    return cn if ZH else en


plt.rcParams.update(
    {
        "font.family": ["DejaVu Sans"] + ([ZH] if ZH else []),
        "font.size": 10,
        "text.color": INK,
        "axes.labelcolor": MUTED,
        "axes.titleweight": 600,
        "axes.titlepad": 12,
        "axes.titlesize": 12,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.edgecolor": GRID,
        "axes.axisbelow": True,
        "axes.grid": True,
        "axes.grid.axis": "y",
        "grid.color": GRID,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
        "legend.frameon": False,
        "lines.linewidth": 2,
        "axes.unicode_minus": False,
    }
)


def layout(data, title, note, height=7):
    fig = plt.figure(figsize=(13, height))
    fig.text(0.065, 0.93, title, weight=600, fontsize=18)
    fig.text(0.065, 0.883, note, color=MUTED)
    fig.legend(
        [Line2D([], [], color=c, lw=4) for c in COLORS[: len(data)]],
        [f"{label}   n={len(boots)}" for label, boots in data],
        loc="upper right",
        bbox_to_anchor=(0.98, 0.985),
        ncol=len(data),
    )
    fig.subplots_adjust(left=0.075, right=0.97, bottom=0.11, top=0.78, hspace=0.56, wspace=0.3)
    return fig


def save(fig, out, name):
    fig.savefig(out / (name + ".png"), dpi=175, facecolor="white")
    plt.close(fig)


def values(boots, suite, case, metric):
    return [next(v for t, c, m, v in metrics(b) if (t, c, m) == (suite, case, metric)) for b in boots]


def bars(ax, data, keys, labels, suite, metric):
    x = np.arange(len(keys))
    width = 0.6 / len(data)
    for i, (_, boots) in enumerate(data):
        samples = [values(boots, suite, k, metric) for k in keys]
        mids = np.array([median(v) for v in samples])
        pos = x + (i - (len(data) - 1) / 2) * width
        ax.bar(pos, mids, width * 0.88, color=COLORS[i], alpha=0.93)
        for p, v, mid in zip(pos, samples, mids):
            ax.vlines(p, min(v), max(v), lw=1.6, color=INK)
            ax.annotate(
                f"{mid:g}",
                (p, max(v)),
                xytext=(0, 4),
                textcoords="offset points",
                ha="center",
                fontsize=9,
            )
    ax.set_xticks(x, labels)
    ax.set_ylim(0, max(1, ax.get_ylim()[1] * 1.18))


def t1(data, out):
    fig = layout(
        data,
        tr("T1    等待结束后，堆里还剩多少失效事件？", "T1   Stale events after early return"),
        tr(
            "上排为失效事件峰值，柱高取各轮中位数，细线为极差。下图按已完成请求数逐点取中位数。",
            "Peak stale count by workload, median and range. Curves show medians by completion index.",
        ),
        8,
    )
    grid = fig.add_gridspec(2, 3, height_ratios=[1, 1.3])
    for j, (title, keys, labels) in enumerate(
        [
            (
                tr("超时时长", "Timeout"),
                ["pace_100", "pace_500", "pace_1000"],
                ["100 ms", "500 ms", "1 s"],
            ),
            (
                tr("提前唤醒比例", "Early wakeups"),
                ["ratio_0", "ratio_50", "ratio_100"],
                ["0%", "50%", "100%"],
            ),
            (
                tr("每批并发任务数", "Workers per batch"),
                ["pace_500", "batch_4", "batch_16"],
                ["1", "4", "16"],
            ),
        ]
    ):
        ax = fig.add_subplot(grid[0, j])
        ax.set_title(title, loc="left")
        bars(ax, data, keys, labels, "T1", "peak_stale")
        if j == 0:
            ax.set_ylabel(tr("峰值（个）", "Peak count"))
    ax = fig.add_subplot(grid[1, :])
    ax.set_title(
        tr("同一任务连续等待  /  超时 500 ms", "Single worker with a 500 ms timeout"), loc="left"
    )
    for i, (label, boots) in enumerate(data):
        for key, name, style in [
            ("continuous", tr("立即再等", "Continuous"), "-"),
            ("pace_500", tr("每 50 ms", "Paced"), "--"),
        ]:
            y = np.median(
                [[int(r["stale"]) for r in b["request"] if r["case"] == key] for b in boots], axis=0
            )
            elapsed = median(values(boots, "T1", key, "elapsed_ms"))
            early = median(values(boots, "T1", key, "early"))
            desc = f"{label}   {name}   {int(early)}/{len(y)}   {elapsed:,.2f} ms"
            ax.plot(range(1, len(y) + 1), y, style, color=COLORS[i], label=desc)
    ax.set(xlabel=tr("已完成请求数", "Completed requests"), ylabel=tr("返回时失效数", "Stale count"))
    ax.set_ylim(bottom=-0.03 * max(1, ax.get_ylim()[1]))
    ax.legend(
        loc="upper left",
        fontsize=9,
        title=tr("版本 / 节奏 / 提前返回数 / 整批耗时", "Build / pace / early / elapsed"),
    )
    save(fig, out, "t1")


def t3(data, out):
    fig = layout(
        data,
        tr("T3    集中到期时的时钟中断", "T3   Timer interrupts at a shared deadline"),
        tr(
            "按原截止时间 D 对齐。每列选最大中断耗时最接近中位数的一轮。虚线为探测截止，圆点为唤醒所在中断，三角为实际恢复。",
            "Aligned to D. Nearest median peak run. Dashed = probe due, dot = wake IRQ, triangle = resume.",
        ),
        7.4,
    )
    axes = fig.subplots(2, 3, sharey="row", sharex=True)
    for j, n in enumerate(["0", "256", "2048"]):
        top, bottom = axes[:, j]
        top.set_title(tr(f"{n} 次提前返回", f"{n} early returns"), loc="left")
        for ax in (top, bottom):
            ax.axvline(1, color=MUTED, lw=1, ls="--")
        for i, (label, boots) in enumerate(data):
            peaks = values(boots, "T3", n, "max_irq_us")
            selected = min(range(len(boots)), key=lambda k: abs(peaks[k] - median(peaks)))
            b = boots[selected]
            ticks = [t for t in b["tick"] if t["background"] == n]
            r = next(t for t in b["t3"] if t["background"] == n)
            x = [int(t["relative_ns"]) / 1e6 for t in ticks]
            pops = [int(t["stale_pops"]) for t in ticks]
            irq = [int(t["irq_ns"]) / 1e3 for t in ticks]
            wake = next(k for k, t in enumerate(ticks) if int(t["probe"]))
            color = COLORS[i]
            top.vlines(x, 0, pops, color=color, lw=4, alpha=0.85)
            top.scatter(x, pops, s=16, color=color)
            bottom.plot(x, irq, color=color, marker=".", ls=["-", "--"][i])
            bottom.scatter(x[wake], irq[wake], s=55, facecolor="white", edgecolor=color, zorder=4)
            bottom.scatter(int(r["resume_ns"]) / 1e6, 0, marker="^", s=60, color=color, zorder=4)
            top.text(
                0.98,
                0.95 - i * 0.12,
                f"#{selected + 1}   max {max(pops):,}",
                color=color,
                ha="right",
                va="top",
                transform=top.transAxes,
            )
        bottom.set_xlabel(tr("距 D 的时间（ms）", "Time from D (ms)"))
    axes[0, 0].set_ylabel(tr("单次失效弹出数", "Stale pops / IRQ"))
    axes[1, 0].set_ylabel(tr("时钟回调耗时（µs）", "IRQ time (µs)"))
    save(fig, out, "t3_timeline")

    fig = layout(
        data,
        tr("T3    中断耗时与正常任务唤醒偏差", "T3   Peak interrupt time and wakeup delay"),
        tr(
            "横轴为提前返回的请求数。柱高为中位数，细线表示各轮最小值至最大值。",
            "Early requests on x-axis. Bars show medians and lines span all boots.",
        ),
        5.8,
    )
    for ax, key, title in zip(
        fig.subplots(1, 2),
        ["max_irq_us", "wake_late_us"],
        [
            tr("窗口内最长时钟回调", "Longest IRQ"),
            tr("恢复时刻减去探测截止时间", "Resume minus deadline"),
        ],
    ):
        ax.set_title(title + "  (µs)", loc="left")
        bars(ax, data, ["0", "256", "2048"], ["0", "256", "2048"], "T3", key)
    save(fig, out, "t3")


def t4(data, out):
    fig = layout(
        data,
        tr("T4    退出任务仍占用的内核栈", "T4   Kernel stacks retained after task exit"),
        tr(
            "以最后一个任务退出为零点。阶梯线取各轮中位数，竖线为原截止区间及辅助任务实际退出时刻。",
            "Median remaining MiB from final exit. Vertical marks show deadlines and helper exits.",
        ),
        6,
    )
    ax = fig.subplots()
    for i, (label, boots) in enumerate(data):
        for case, style, name in [
            ("timed", "-", tr("超时等待", "Timed")),
            ("plain", "--", tr("普通等待", "Plain")),
        ]:
            groups = [[r for r in b["task"] if r["case"] == case] for b in boots]
            points = sorted(
                {0, 3_000_000_000}
                | {
                    int(r["free_ns"])
                    for g in groups
                    for r in g
                    if r["free_ns"] and 0 < int(r["free_ns"]) < 3e9
                }
            )
            mib = [
                median(
                    sum(int(r["stack_bytes"]) for r in g if not r["free_ns"] or int(r["free_ns"]) > t)
                    / 2**20
                    for g in groups
                )
                for t in points
            ]
            ax.step(
                np.array(points) / 1e9,
                mib,
                where="post",
                color=COLORS[i],
                ls=style,
                label=f"{label}   {name}",
                lw=2.5,
            )
    deadlines = [
        int(r["deadline_ns"]) / 1e9
        for _, boots in data
        for b in boots
        for r in b["task"]
        if r["deadline_ns"]
    ]
    helpers = [int(r["helper_ns"]) / 1e9 for _, boots in data for b in boots for r in b["t4"]]
    for times, text in [
        (deadlines, tr("原截止", "Deadline")),
        (helpers, tr("辅助任务退出", "Helper exit")),
    ]:
        if times:
            ax.axvspan(min(times), max(times), color=MUTED, alpha=0.15)
            ax.axvline(median(times), color=MUTED, lw=1, ls=":")
            ax.text(
                median(times), 1.035, text, color=MUTED, ha="center", transform=ax.get_xaxis_transform()
            )
    ax.set(
        xlim=(-0.03, 3.03),
        ylim=(-0.35, 8.6),
        ylabel=tr("滞留内核栈（MiB）", "Retained stacks (MiB)"),
        xlabel=tr("整批退出后经过的时间（s）", "Seconds since last exit"),
    )
    ax.legend(loc="center left", bbox_to_anchor=(0.04, 0.5))
    save(fig, out, "t4")


def compare(data, out):
    samples = []
    for _, boots in data:
        groups = {}
        for boot in boots:
            for suite, case, metric, value in metrics(boot):
                groups.setdefault((suite, case, metric), []).append(value)
        samples.append(groups)
    before, after = samples
    require(before.keys() == after.keys(), "metric sets differ")
    header = ["suite", "case", "metric"]
    for name, boots in data:
        header += [f"{name}_run{i + 1}" for i in range(len(boots))] + [f"{name}_median"]
    rows = []
    for key, a in before.items():
        b = after[key]
        diff = round(median(b) - median(a), 9)
        rows.append(
            [
                *key,
                *a,
                median(a),
                *b,
                median(b),
                diff,
                round(100 * diff / median(a), 6) if median(a) else "",
            ]
        )
    write_csv(out / "comparison.csv", header + ["delta", "delta_percent"], rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path, nargs="?")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    base, runs = collect(args.baseline)
    data = [(base["label"], runs)]
    out = args.out or (args.candidate / "comparison" if args.candidate else args.baseline)
    out.mkdir(parents=True, exist_ok=True)
    if args.candidate:
        other, boots = collect(args.candidate)
        for key in ("suite", "quick", "rustc", "emulator"):
            require(base[key] == other[key], f"incompatible {key}")
        require(base["label"] != other["label"], "use distinct version labels")
        require(
            (args.baseline / "config.toml").read_bytes()
            == (args.candidate / "config.toml").read_bytes(),
            "platform configurations differ",
        )

        def workload(meta):
            return {k: v for k, v in meta["sources"].items() if k.startswith("test/src/")}

        require(workload(base) == workload(other), "test workloads differ")
        data.append((other["label"], boots))
        compare(data, out)
    for key, plot in [("t1", t1), ("t3", t3), ("t4", t4)]:
        if runs[0][key]:
            plot(data, out)
    print("Charts:", out)


if __name__ == "__main__":
    main()
