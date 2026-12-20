"""Decode only framed guest records. No dependence on a specific baseline outcome."""

import csv
import json
from statistics import median

TIMES = "deadline_ns programmed_ns entry_ns ready_ns end_ns resume_ns"
FIELDS = {
    "config": "suite quick cpus hz stack_bytes",
    "t0": "case wakes result",
    "t1": "case timeout_ms percent workers batch requests early peak_stale elapsed_ns remaining",
    "request": "case completed request elapsed_ns early heap stale",
    "t3": "background due_ns resume_ns",
    "tick": "background relative_ns stale_pops check_ns irq_ns probe",
    "latency": f"background {TIMES}",
    "overlap": f"live mode sample calls {TIMES} scan_start_ns scan_end_ns",
    "t4": "case helper_ns",
    "task": "case id exit_ns deadline_ns drop_ns free_ns stack_bytes",
    "scan": "live requests elapsed_ns stale",
    "expiry": "live idle_ticks idle_total_ns expired check_ns irq_ns",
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
    extended = meta.get("format", 1) >= 2
    checks = [("timeout", "1", "PASS"), ("notify", "1", "PASS"), ("rearm", "2", "PASS")]
    if extended:
        checks.append(("condition", "3", "PASS"))
    if meta.get("format", 1) >= 4:
        checks.append(("same_deadline", "3", "PASS"))
    require(
        [(r["case"], r["wakes"], r["result"]) for r in tables["t0"]] == checks,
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
    timed = expected if meta.get("format", 1) >= 3 else []
    require([r["background"] for r in tables["latency"]] == timed, "missing T3 timing")
    for row in tables["latency"] + tables["overlap"]:
        due, programmed, entry, ready, end, resume = (int(row[k]) for k in TIMES.split())
        # A late interrupt may handle a task whose deadline was AFTER its programmed time.
        require(
            0 < programmed <= entry <= ready <= end <= resume and 0 < due <= ready,
            "inconsistent wake timestamps",
        )
    overlap = tables["overlap"]
    keys = [(int(r["live"]), r["mode"], int(r["sample"])) for r in overlap]
    groups = [(n, mode, i) for n in (0, 1024) for mode in ("cancel", "yield") for i in range(8)]
    require(sorted(keys) == (groups if suite == "overlap" else []), "missing overlap sample")
    for r in overlap:
        start, end = int(r["scan_start_ns"]), int(r["scan_end_ns"])
        active = r["mode"] == "cancel"
        require(
            r["programmed_ns"] == r["deadline_ns"]
            and int(r["calls"]) >= int(active) and (active or int(r["calls"]) == 0)
            and (
                start == end == 0
                or (active and 0 < start <= int(r["deadline_ns"]) < end <= int(r["entry_ns"]))
            ),
            "invalid overlap",
        )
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
    for row, probe in zip(tables["latency"], tables["t3"]):
        tick = next(t for t in tables["tick"] if t["background"] == row["background"] and t["probe"] == "1")
        base = int(row["deadline_ns"]) - int(probe["due_ns"])
        require(
            int(row["entry_ns"]) == base + int(tick["relative_ns"])
            and int(row["end_ns"]) - int(row["entry_ns"]) == int(tick["irq_ns"])
            and int(row["resume_ns"]) == base + int(probe["resume_ns"]),
            "wrong T3 wake IRQ",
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
    run_scan = suite in ("all", "scan")
    expected = [0, 64, 256, 1024] if extended and run_scan else []
    require([int(r["live"]) for r in tables["scan"]] == expected, "incomplete scan test")
    for row in tables["scan"]:
        require(
            int(row["requests"]) == 512
            and int(row["elapsed_ns"]) > 0
            and 0 <= int(row["stale"]) <= int(row["requests"]),
            "invalid scan sample",
        )
    expected = [1, 64, 256, 1024] if run_scan and meta.get("format", 1) >= 4 else []
    require([int(r["live"]) for r in tables["expiry"]] == expected, "incomplete expiry test")
    for row in tables["expiry"]:
        require(
            int(row["idle_ticks"]) == 8 and int(row["idle_total_ns"]) >= 0
            and int(row["expired"]) == int(row["live"])
            and 0 <= int(row["check_ns"]) <= int(row["irq_ns"]),
            "invalid expiry sample",
        )
    return tables


def pending(tasks, field, ms):
    return [x for x in tasks if not x[field] or int(x[field]) > ms * 1_000_000]


def timing(row):
    """One wake, one clock domain. The phase of the servicing tick is signed."""
    due, programmed, entry, ready, end, resume = (int(row[k]) for k in TIMES.split())
    return {
        "phase_us": (programmed - due) / 1e3,
        "response_us": (entry - programmed) / 1e3,
        "wait_us": (entry - due) / 1e3,
        "irq_to_ready_us": (ready - entry) / 1e3,
        "ready_to_resume_us": (resume - ready) / 1e3,
        "callback_us": (end - entry) / 1e3,
        "after_irq_us": (resume - end) / 1e3,
        "service_us": (resume - entry) / 1e3,
        "total_us": (resume - due) / 1e3,
    }


def overlap_case(row):
    return f'{row["live"]}_{row["mode"]}'


def metrics(tables):
    """Return one value per metric per independent boot, in display units."""
    for r in tables["latency"]:
        for key, value in timing(r).items():
            if key != "total_us":  # Already in T3 as wake_late_us.
                yield "T3", r["background"], key, value
    for case in sorted({overlap_case(r) for r in tables["overlap"]}):
        rows = [r for r in tables["overlap"] if overlap_case(r) == case]
        samples = [timing(r) for r in rows]
        for key in samples[0]:
            yield "Overlap", case, key, median(t[key] for t in samples)
        yield "Overlap", case, "scan_hits", sum(int(r["scan_end_ns"]) != 0 for r in rows)
        yield "Overlap", case, "calls", median(int(r["calls"]) for r in rows)
    for r in tables["scan"]:
        yield "Scan", r["live"], "mean_us", int(r["elapsed_ns"]) / int(r["requests"]) / 1e3
        yield "Scan", r["live"], "elapsed_ms", int(r["elapsed_ns"]) / 1e6
        yield "Scan", r["live"], "stale", int(r["stale"])
    for r in tables["expiry"]:
        yield "Expiry", r["live"], "idle_ns", int(r["idle_total_ns"]) / int(r["idle_ticks"])
        yield "Expiry", r["live"], "check_us", int(r["check_ns"]) / 1e3
        yield "Expiry", r["live"], "irq_us", int(r["irq_ns"]) / 1e3
        yield "Expiry", r["live"], "expired", int(r["expired"])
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
        writer = csv.writer(f, lineterminator="\n")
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
