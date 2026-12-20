"""Build two timer images once, then alternate which version boots first."""

import argparse
import datetime
import json
import subprocess
from pathlib import Path

from records import collect, parse, require
from run import APP, build


def validate_sources(pair, before, after):
    changes = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    base = "arceos/modules/axtask/src/"
    required = {base + "timers.rs"}
    allowed = required.copy()
    if pair != "v1-v2":
        allowed.update({base + "task.rs", base + "wait_queue.rs"})
    if pair == "v0-v2":
        required.add(base + "wait_queue.rs")
    require(required <= changes <= allowed, f"unexpected {pair} source differences: {changes}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path, help="isolated tree with original timer and same probes")
    parser.add_argument("--suite", choices=["all", "scan", "t3", "overlap"], default="t3")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--pair", choices=["v0-v1", "v1-v2", "v0-v2"], default="v0-v1")
    group.add_argument("--v2", dest="pair", action="store_const", const="v1-v2", help="alias for --pair v1-v2")
    parser.add_argument("--runs", type=int, help="pairs (default 20 for ordinary t3/overlap, else 3)")
    parser.add_argument("--quick", action="store_true", help="default to one pair and 32 T1 requests")
    parser.add_argument("--out", type=Path, help="new directory for this pair of versions")
    parser.add_argument("--icount", action="store_true", help="virtual-time control for scan or overlap")
    opt = parser.parse_args()
    if opt.runs is None:
        opt.runs = 3 if opt.icount or opt.suite in ("all", "scan") else 20
        if opt.quick:
            opt.runs = 1
    if opt.runs < 1 or (opt.icount and opt.suite not in ("scan", "overlap")):
        parser.error("positive runs needed, --icount requires scan or overlap")
    baseline, candidate, prefix = {
        "v0-v1": ("lazy", "eager", ""),
        "v1-v2": ("V1", "V2", "v2-"),
        "v0-v2": ("V0", "V2", "v0-v2-"),
    }[opt.pair]
    name = prefix + opt.suite + ("-icount" if opt.icount else "")
    root = opt.out or APP / "results" / name / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    root = root.resolve()
    root.mkdir(parents=True)
    print("Pair:", root, flush=True)
    versions = []
    for label, app in [(baseline, opt.original.resolve() / "test"), (candidate, APP)]:
        out = root / label
        out.mkdir()
        cmd, meta = build(out, opt.suite, opt.quick, opt.icount, app)
        meta.update(pair=opt.pair, label=label, runs=opt.runs, order=f"{baseline} first on odd boots")
        if opt.icount:
            meta["clock"] = "icount"
        (out / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
        versions.append((out, cmd, meta))

    before, after = (v[2]["sources"] for v in versions)
    validate_sources(opt.pair, before, after)
    if opt.pair == "v0-v2":
        timer = "arceos/modules/axtask/src/timers.rs"
        require("struct Alarm" not in (opt.original / timer).read_text(), "expected lazy V0 timer")
        require("BTreeMap<TimerKey, AxTaskRef>" in (APP.parent / timer).read_text(), "expected V2 tree")
    for key in ("rustc", "emulator"):
        require(versions[0][2][key] == versions[1][2][key], f"different {key} versions")
    require(
        (root / baseline / "config.toml").read_bytes()
        == (root / candidate / "config.toml").read_bytes(),
        "platform configurations differ",
    )
    for i in range(1, opt.runs + 1):
        for out, cmd, meta in (versions if i % 2 else reversed(versions)):
            print(f"Pair {i}/{opt.runs}  {out.name}", flush=True)
            raw = out / f"boot-{i}.log"
            with raw.open("xb") as log:
                subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                    timeout=240 if opt.suite == "all" else 60,
                )
            parse(raw, meta)
    for out, _, _ in versions:
        collect(out)
    print("Verified:", root, flush=True)


if __name__ == "__main__":
    main()
