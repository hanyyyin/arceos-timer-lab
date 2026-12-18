"""Decode only framed guest records. No dependence on a specific baseline outcome."""

import csv
import json
from statistics import median

FIELDS = {
    "config": "suite quick cpus hz stack_bytes",
    "t0": "case wakes result",
    "t1": "case timeout_ms percent workers batch requests early peak_stale elapsed_ns remaining",
    "request": "case completed request elapsed_ns early heap stale",
    "t3": "background due_ns resume_ns",
    "tick": "background relative_ns stale_pops check_ns irq_ns probe",
    "t4": "case helper_ns",
    "task": "case id exit_ns deadline_ns drop_ns free_ns stack_bytes",
}
CASES = [
    "pace_100",
    "pace_500",
    "pace_1000",
    "ratio_0",
    "ratio_50",
    "ratio_100",
    "batch_4",
    "batch_16",
    "continuous",
]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(path, meta):
    tables = {name: [] for name in FIELDS}
    lines = [line for line in path.read_text(errors="replace").splitlines() if line.startswith("LAB,")]
    require(lines and lines[-1] == "LAB,done", f"incomplete boot or guest assertion: {path}")
    for line in lines[:-1]:
        _, name, *values = line.split(",")
        require(name in FIELDS and len(FIELDS[name].split()) == len(values), f"bad record: {line}")
        tables[name].append(dict(zip(FIELDS[name].split(), values)))
    suite = meta["suite"]
    require(
        tables["config"]
        == [
            {
                "suite": suite,
                "quick": str(int(meta["quick"])),
                "cpus": "1",
                "hz": "100",
                "stack_bytes": "262144",
            }
        ],
        "unexpected guest configuration",
    )
    require(
        [(r["case"], r["wakes"], r["result"]) for r in tables["t0"]]
        == [("timeout", "1", "PASS"), ("notify", "1", "PASS"), ("rearm", "2", "PASS")],
        "T0 failed or missing",
    )
    expected = CASES if suite in ("t1", "all") else []
    require([r["case"] for r in tables["t1"]] == expected, "incomplete T1")
    count = 32 if meta["quick"] else 256
    require(len(tables["request"]) == len(expected) * count, "wrong T1 sample count")
    for row in tables["t1"]:
        case = row["case"]
        req = [r for r in tables["request"] if r["case"] == case]
        require(
            sorted(int(r["request"]) for r in req) == list(range(1, count + 1))
            and int(row["requests"]) == count
            and int(row["remaining"]) == 0
            and req[-1]["elapsed_ns"] == row["elapsed_ns"]
            and all(int(a["elapsed_ns"]) <= int(b["elapsed_ns"]) for a, b in zip(req, req[1:]))
            and sum(int(r["early"]) for r in req)
            == int(row["early"])
            == count * int(row["percent"]) // 100
            and all(
                0 <= int(r["stale"]) <= min(int(r["heap"]), int(row["peak_stale"]))
                and int(r["completed"]) == i
                for i, r in enumerate(req, 1)
            ),
            f"bad request accounting: {case}",
        )
    expected = ["0", "256", "2048"] if suite in ("all", "t3") else []
    require([r["background"] for r in tables["t3"]] == expected, "incomplete T3")
    for probe in tables["t3"]:
        n = probe["background"]
        ticks = [r for r in tables["tick"] if r["background"] == n]
        require(
            sum(int(r["probe"]) for r in ticks) == 1
            and int(probe["resume_ns"]) >= int(probe["due_ns"]) == 1_000_000
            and all(int(a["relative_ns"]) < int(b["relative_ns"]) for a, b in zip(ticks, ticks[1:]))
            and sum(int(r["stale_pops"]) for r in ticks) <= int(n)
            and all(0 <= int(r["check_ns"]) <= int(r["irq_ns"]) for r in ticks),
            f"invalid IRQ window: {n}",
        )
    expected = ["plain", "timed"] if suite in ("all", "t4") else []
    require([r["case"] for r in tables["t4"]] == expected, "incomplete T4")
    for case in expected:
        tasks = [r for r in tables["task"] if r["case"] == case]
        require(
            len(tasks) == len({r["id"] for r in tasks}) == 32
            and max(int(r["exit_ns"]) for r in tasks) == 0
            and all(int(r["stack_bytes"]) > 0 for r in tasks)
            and all(not r["drop_ns"] or int(r["exit_ns"]) <= int(r["drop_ns"]) for r in tasks)
            and all(
                not r["free_ns"]
                or (r["drop_ns"] and int(r["exit_ns"]) <= int(r["drop_ns"]) <= int(r["free_ns"]))
                for r in tasks
            ),
            f"invalid task lifetimes: {case}",
        )
    return tables


def pending(tasks, field, ms):
    return [x for x in tasks if not x[field] or int(x[field]) > ms * 1_000_000]


def metrics(tables):
    """Return one value per metric per independent boot, in display units."""
    for r in tables["t1"]:
        yield "T1", r["case"], "peak_stale", int(r["peak_stale"])
        yield "T1", r["case"], "elapsed_ms", int(r["elapsed_ns"]) / 1e6
        yield "T1", r["case"], "early", int(r["early"])
    for r in tables["t3"]:
        n = r["background"]
        ticks = [x for x in tables["tick"] if x["background"] == n]
        yield "T3", n, "max_irq_us", max(int(x["irq_ns"]) for x in ticks) / 1e3
        yield "T3", n, "max_check_us", max(int(x["check_ns"]) for x in ticks) / 1e3
        yield "T3", n, "peak_pops", max(int(x["stale_pops"]) for x in ticks)
        yield "T3", n, "wake_late_us", (int(r["resume_ns"]) - int(r["due_ns"])) / 1e3
    for r in tables["t4"]:
        case = r["case"]
        tasks = [x for x in tables["task"] if x["case"] == case]
        for ms in (100, 2400, 3000):
            yield "T4", case, f"tasks_at_{ms}ms", len(pending(tasks, "drop_ns", ms))
            yield (
                "T4",
                case,
                f"stack_MiB_at_{ms}ms",
                sum(int(x["stack_bytes"]) for x in pending(tasks, "free_ns", ms)) / 2**20,
            )


def write_csv(path, header, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def collect(out):
    meta = json.loads((out / "manifest.json").read_text())
    boots = [parse(out / f"boot-{i + 1}.log", meta) for i in range(meta["runs"])]
    for table, fields in FIELDS.items():
        if boots[0][table]:
            write_csv(
                out / f"{table}.csv",
                ["version", "run", *fields.split()],
                ([meta["label"], i, *r.values()] for i, b in enumerate(boots, 1) for r in b[table]),
            )
    values = {}
    for boot in boots:
        for suite, case, metric, value in metrics(boot):
            values.setdefault((suite, case, metric), []).append(value)
    write_csv(
        out / "summary.csv",
        ["version", "suite", "case", "metric", *[f"run_{i + 1}" for i in range(len(boots))], "median"],
        ([meta["label"], *k, *v, median(v)] for k, v in values.items()),
    )
    return meta, boots
