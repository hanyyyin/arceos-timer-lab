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
from matplotlib.ticker import MaxNLocator
from records import collect, metrics, overlap_case, require, timing, write_csv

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
        "axes.titlepad": 10,
        "axes.titlesize": 11,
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


def display_label(label):
    # Historical batches predate the version numbers used in the report.
    return {
        "baseline": "V0", "lazy": "V0", "lazy-icount": "V0",
        "eager": "V1", "eager-icount": "V1",
    }.get(label, label)


def layout(data, title, height, *, stat="", icount=False, symbols=()):
    """Keep the experiment label, sampling convention and legend on one line."""
    fig = plt.figure(figsize=(12, height))
    y = 1 - 0.26 / height
    if icount:
        title += " (QEMU icount)"
    fig.text(0.072, y, title, fontsize=12, va="center")
    handles = list(symbols) + [
        Line2D([], [], color=color, lw=2.5, label=f"{display_label(label)} (n = {len(boots)})")
        for (label, boots), color in zip(data, COLORS)
    ]
    if stat:
        handles.insert(0, Line2D([], [], ls="none", label=stat))
    fig.legend(
        handles=handles,
        loc="center right",
        bbox_to_anchor=(0.975, y),
        ncol=len(handles),
        handlelength=1.8,
        columnspacing=1.5,
        fontsize=9.5,
        borderaxespad=0,
    )
    fig.subplots_adjust(left=0.076, right=0.97, bottom=0.57 / height,
                        top=1 - 1.02 / height, hspace=0.46, wspace=0.27)
    return fig


def save(fig, out, name):
    fig.savefig(out / (name + ".png"), dpi=175, facecolor="white")
    plt.close(fig)


def values(boots, suite, case, metric):
    return [next(v for t, c, m, v in metrics(b) if (t, c, m) == (suite, case, metric)) for b in boots]


def bars(ax, data, keys, labels, suite, metric):
    x = np.arange(len(keys))
    width = 0.72 / len(data)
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
                xytext=((i - (len(data) - 1) / 2) * 6, 4),
                textcoords="offset points",
                ha="center",
                fontsize=9,
            )
    ax.set_xticks(x, labels)
    ax.set_ylim(0, max(1, ax.get_ylim()[1] * 1.18))


def stale_curve(boots, case):
    return np.median(
        [[int(r["stale"]) for r in b["request"] if r["case"] == case] for b in boots], axis=0
    )


def stack_curve(boots, case):
    """Median MiB still allocated, sampled at every observed stack release."""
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
    return np.array(points), mib


def t1(data, out):
    fig = layout(data, tr("T1   失效事件积累", "T1   Stale timer accumulation"), 6.9,
                 stat=tr("中位数与取值范围", "Median and range"))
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
        ax.set_title(f"({'abc'[j]}) {title}", loc="left")
        bars(ax, data, keys, labels, "T1", "peak_stale")
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
        if j == 0:
            ax.set_ylabel(tr("失效事件峰值", "Peak stale count"))
    ax = fig.add_subplot(grid[1, :])
    ax.set_title(tr("(d) 单任务请求（超时 500 ms）", "(d) Single worker, 500 ms timeout"), loc="left")
    for i, (label, boots) in enumerate(data):
        for key, name, style in [
            ("continuous", tr("连续请求", "Continuous"), "-"),
            ("pace_500", tr("间隔 50 ms", "50 ms interval"), "--"),
        ]:
            y = stale_curve(boots, key)
            elapsed = median(values(boots, "T1", key, "elapsed_ms"))
            total = tr(f"总耗时 {elapsed:,.3f} ms", f"{elapsed:,.3f} ms total")
            desc = f"{display_label(label)}  {name}  ({total})"
            ax.plot(range(1, len(y) + 1), y, style, color=COLORS[i], label=desc)
    ax.set(xlabel=tr("已完成请求数", "Completed requests"), ylabel=tr("失效事件数", "Stale count"))
    ax.set_xticks(np.linspace(0, len(y), 5))
    top = max(1, ax.get_ylim()[1])
    ax.set_ylim(-0.03 * top, top)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
    ax.legend(loc="upper left", fontsize=9, frameon=True, framealpha=1, edgecolor="none")
    save(fig, out, "t1")


def t3(data, out):
    fig = layout(
        data, tr("T3   集中到期时序", "T3   Expiry timeline"), 6.1,
        stat=tr("回调峰值最接近中位数的轮次", "Run nearest median peak"),
        symbols=(
            Line2D([], [], color=MUTED, lw=1, ls="--", label=tr("探测任务截止", "Probe deadline")),
            Line2D([], [], color=MUTED, ls="none", marker="o", mfc="white",
                   label=tr("唤醒中断", "Wake IRQ")),
            Line2D([], [], color=MUTED, ls="none", marker="^", label=tr("任务恢复", "Resume")),
        ),
    )
    axes = fig.subplots(2, 3, sharey="row", sharex=True)
    fig.subplots_adjust(hspace=0.15, wspace=0.12)
    for j, n in enumerate(["0", "256", "2048"]):
        top, bottom = axes[:, j]
        top.set_title(f"({'abc'[j]}) " + tr(f"背景请求数 {n}", f"{n} background requests"), loc="left")
        for ax in (top, bottom):
            ax.axvline(1, color=MUTED, lw=1, ls="--")
        for i, (_, boots) in enumerate(data):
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
    axes[0, 0].set_ylabel(tr("失效事件弹出数", "Stale pops per IRQ"))
    axes[0, 0].yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
    if axes[0, 0].get_ylim()[1] < 1:
        axes[0, 0].set_ylim(-0.05, 1)
    axes[1, 0].set_ylabel(tr("时钟回调耗时（µs）", "Timer callback (µs)"))
    axes[1, 1].set_xlabel(tr("相对背景截止时刻的时间（ms）", "Time relative to background deadline (ms)"))
    save(fig, out, "t3_timeline")

    fig = layout(data, tr("T3   集中到期处理与唤醒延迟", "T3   Expiry processing and wakeup latency"),
                 4.6, stat=tr("中位数与取值范围", "Median and range"))
    axes = fig.subplots(1, 3)
    for ax, key, title in zip(
        axes,
        ["max_check_us", "max_irq_us", "wake_late_us"],
        [
            tr("(a) 事件处理耗时峰值", "(a) Peak event processing time"),
            tr("(b) 时钟回调耗时峰值", "(b) Peak timer callback time"),
            tr("(c) 端到端唤醒延迟", "(c) End-to-end wakeup latency"),
        ],
    ):
        ax.set_title(title, loc="left")
        bars(ax, data, ["0", "256", "2048"], ["0", "256", "2048"], "T3", key)
    axes[0].set_ylabel(tr("时间（µs）", "Time (µs)"))
    axes[1].set_xlabel(tr("背景请求数", "Background requests"))
    save(fig, out, "t3")


def t4(data, out):
    tasks = [
        dict(version=label, run=i, **row)
        for label, boots in data
        for i, boot in enumerate(boots, 1)
        for row in boot["task"]
    ]
    write_csv(out / "task_samples.csv", tasks[0].keys(), [t.values() for t in tasks])
    fig = layout(
        data, tr("T4   任务退出后的内核栈回收", "T4   Kernel stack reclamation"), 4.8,
        stat=tr("中位数", "Median"),
        symbols=(
            Line2D([], [], color=MUTED, label=tr("超时等待", "Timed wait")),
            Line2D([], [], color=MUTED, ls="--", label=tr("普通等待", "Plain wait")),
        ),
    )
    ax = fig.subplots()
    # Fast reclamation overlaps the axis at the three-second scale.
    detail = ax.inset_axes([0.28, 0.28, 0.31, 0.43])
    detail.set(
        xlim=(0, 500),
        ylim=(-0.35, 8.6),
        xticks=[0, 100, 200, 300, 400, 500],
        yticks=[0, 4, 8],
        xlabel=tr("退出后时间（µs）", "Time since exit (µs)"),
    )
    detail.tick_params(labelsize=8)
    for i, (_, boots) in enumerate(data):
        for case, style in [("timed", "-"), ("plain", "--")]:
            points, mib = stack_curve(boots, case)
            ax.step(
                points / 1e9,
                mib,
                where="post",
                color=COLORS[i],
                ls=style,
                lw=2.5,
            )
            detail.step(points / 1e3, mib, where="post", color=COLORS[i], ls=style, lw=1.6)
    deadlines = [
        int(r["deadline_ns"]) / 1e9
        for _, boots in data
        for b in boots
        for r in b["task"]
        if r["deadline_ns"]
    ]
    helpers = [int(r["helper_ns"]) / 1e9 for _, boots in data for b in boots for r in b["t4"]]
    for times, text in [
        (deadlines, tr("原定截止时刻", "Deadline")),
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
        ylabel=tr("未释放的内核栈（MiB）", "Retained stacks (MiB)"),
        xlabel=tr("距最后一个任务退出的时间（s）", "Time since last task exit (s)"),
    )
    save(fig, out, "t4")


def scan(data, out, icount=False):
    fig = layout(
        data, tr("Scan   提前返回开销", "Scan   Early return cost"), 4.6,
        stat=tr("每轮 512 次，跨轮中位数与取值范围", "512 waits per run, median and range"),
        icount=icount,
    )
    fig.subplots_adjust(top=0.83)
    ax = fig.subplots()
    live = [int(r["live"]) for r in data[0][1][0]["scan"]]
    series = [[values(boots, "Scan", str(n), "mean_us") for n in live] for _, boots in data]
    for i, samples in enumerate(series):
        mids = [median(v) for v in samples]
        ax.plot(live, mids, marker=["o", "s"][i], color=COLORS[i])
        for j, (n, v, mid) in enumerate(zip(live, samples, mids)):
            ax.vlines(n, min(v), max(v), lw=1.4, color=COLORS[i])
            below = len(data) == 2 and (mid, i) < (median(series[1 - i][j]), 1 - i)
            ax.annotate(
                f"{mid:.3f}" if icount else f"{mid:.2f}",
                (n, min(v) if below else max(v)),
                xytext=(-5 if j == 0 else 0, -15 if below else 8),
                textcoords="offset points",
                color=COLORS[i],
                ha="right" if j == 0 else "center",
                fontsize=9.5,
                bbox=dict(facecolor="white", edgecolor="none", pad=0.5),
            )
    ax.set(
        xticks=live,
        xlabel=tr("有效背景事件数", "Live background timers"),
        ylabel=(
            tr("单次请求平均虚拟时间（µs）", "Mean virtual time per request (µs)")
            if icount else tr("单次请求平均耗时（µs）", "Mean time per request (µs)")
        ),
        ylim=(-0.07 * ax.get_ylim()[1], ax.get_ylim()[1] * 1.12),
    )
    save(fig, out, "scan")


def expiry(data, out, icount):
    fig = layout(
        data, tr("Expiry   自然到期处理开销", "Expiry   Natural expiry cost"), 4.6,
        stat=tr("中位数与取值范围", "Median and range"), icount=icount,
    )
    keys = [r["live"] for r in data[0][1][0]["expiry"]]
    for ax, metric, title, unit in zip(
        fig.subplots(1, 2),
        ["idle_ns", "check_us"],
        [tr("(a) 到期前单次检查（8 次平均）", "(a) Pre-expiry check (mean of 8)"),
         tr("(b) 集中到期处理总耗时", "(b) Total batch processing time")],
        ["ns", "µs"],
    ):
        ax.set_title(title, loc="left")
        quantity = tr("虚拟时间", "Virtual time") if icount else tr("耗时", "Time")
        ax.set_ylabel(tr(f"{quantity}（{unit}）", f"{quantity} ({unit})"))
        ax.set_xlabel(tr("定时事件数", "Timers"))
        bars(ax, data, keys, keys, "Expiry", metric)
    save(fig, out, "expiry")


def wakeups(data, out, table, icount):
    """Export the clock readings and show one dot per independent boot."""
    overlap = table == "overlap"
    records = []
    for label, boots in data:
        for i, boot in enumerate(boots, 1):
            for r in boot[table]:
                sample = dict(version=label, run=i, **r, **timing(r))
                if overlap:
                    start, end = int(r["scan_start_ns"]), int(r["scan_end_ns"])
                    sample["scan_us"] = (end - start) / 1000 if end else ""
                    sample["scan_tail_us"] = (end - int(r["deadline_ns"])) / 1000 if end else ""
                else:
                    sample["wake_stale_pops"] = next(
                        t["stale_pops"] for t in boot["tick"]
                        if t["background"] == r["background"] and t["probe"] == "1"
                    )
                records.append(sample)
    write_csv(out / f"{table}_samples.csv", records[0].keys(), [s.values() for s in records])
    response = ("response_us", tr("中断响应延迟", "Interrupt response latency"))
    service = ("service_us", tr("回调入口至任务恢复", "Callback entry to resume"))
    total = ("total_us", tr("端到端唤醒延迟", "End-to-end wakeup latency"))
    if overlap:
        title = tr("Overlap   取消操作与中断响应", "Overlap   Cancellation and IRQ response")
        xlabel = tr("背景任务数 / 前台操作", "Background tasks / foreground operation")
        keys = ["0_yield", "0_cancel", "1024_yield", "1024_cancel"]
        labels = [k.replace("_yield", tr(" / 让出", " / yield")).replace("_cancel", tr(" / 取消", " / cancel"))
                  for k in keys]
        panels = [
            response, service, total,
            ("scan_hits", tr("取消操作与预定中断的重叠次数", "Cancellations spanning the scheduled IRQ")),
        ]
    else:
        title = tr("T3   唤醒延迟分解", "T3   Wakeup latency breakdown")
        xlabel = tr("背景请求数", "Background requests")
        keys = labels = ["0", "256", "2048"]
        panels = [
            ("phase_us", tr("中断相位差（预定中断时刻 − 任务截止时刻）", "IRQ phase (scheduled time minus deadline)")),
            response, service, total,
        ]
    fig = layout(
        data, title, 7.2, icount=icount,
        symbols=(
            Line2D([], [], color=MUTED, marker="o", ms=4, ls="none",
                   label=tr("单轮（8 次）", "Run (8 trials)") if overlap else tr("单轮", "Run")),
            Line2D([], [], color=MUTED, label=tr("跨轮中位数", "Median")),
        ),
    )
    for letter, ax, (key, title) in zip("abcd", fig.subplots(2, 2).flat, panels):
        ax.set_title(f"({letter}) {title}", loc="left")
        ax.set_xticks(range(len(keys)), labels)
        if letter in "cd":
            ax.set_xlabel(xlabel)
        if key == "scan_hits":
            ax.set_ylabel(tr("重叠次数", "Count"))
            ax.set_yticks(range(0, 9, 2))
        else:
            ax.set_ylabel(tr("虚拟时间（µs）", "Virtual time (µs)") if icount else tr("时间（µs）", "Time (µs)"))
        ax.axhline(0, color=MUTED, lw=0.7)
        for j, (_, boots) in enumerate(data):
            for k, case in enumerate(keys):
                y = []
                for b in boots:
                    rows = [r for r in b[table] if (overlap_case(r) if overlap else r["background"]) == case]
                    if key == "scan_hits":
                        y.append(sum(int(r["scan_end_ns"]) > 0 for r in rows))
                    else:
                        y.append(median(timing(r)[key] for r in rows))
                x = k + (j - (len(data) - 1) / 2) * 0.36
                jitter = np.linspace(-0.095, 0.095, len(y)) if len(y) > 1 else 0
                ax.scatter(x + jitter, y, s=16, color=COLORS[j], alpha=0.58)
                ax.hlines(median(y), x - 0.15, x + 0.15, color=COLORS[j], lw=2.5)
        low, high = ax.get_ylim()
        ax.set_ylim((-0.4, 8.4) if key == "scan_hits" else (low, high + (high - low) * 0.05))
    save(fig, out, table)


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
        require(base.get("clock") == other.get("clock"), "different QEMU clock modes")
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
    if runs[0]["scan"]:
        scan(data, out, base.get("clock") == "icount")
    if runs[0]["expiry"]:
        expiry(data, out, base.get("clock") == "icount")
    for table in ["latency", "overlap"]:
        if runs[0][table]:
            wakeups(data, out, table, base.get("clock") == "icount")
    print("Charts:", out)


if __name__ == "__main__":
    main()
