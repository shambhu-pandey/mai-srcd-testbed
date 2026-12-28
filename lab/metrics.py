"""Reads the logs and works out the metrics. Prints a table and saves logs/metrics.csv.

The final test runs on 5 machines. For times, each machine first gives ONE number (its middle value).
The table then shows the middle of those numbers, with the lowest and the highest.

The comparison gives one table with both groups of settings, and checks the prediction in PREDICTION.md.
"""
import csv
import json
import math
import statistics

from common import LOGS, SETTINGS, when

GROUPS = {"s1": "normal release", "s2": "many images", "s3A": "smaller size A", "s3B": "smaller size B",
          "s5": "planned fault", "s6": "load jump + neighbour"}


def read(name):
    """Reads one kind of log. After the final test there is one folder per machine, and all are read."""
    return [json.loads(line) for path in sorted(LOGS.glob(f"**/{name}.jsonl")) for line in path.read_text().splitlines()]


def seconds(a, b):
    return (when(b) - when(a)).total_seconds()


def share(part, whole):
    """A percentage with its 95% Wilson interval, which shows how unsure a small sample is."""
    if not whole:
        return "no data", ""
    p, z = part / whole, 1.96
    middle, half = p + z * z / (2 * whole), z * math.sqrt(p * (1 - p) / whole + z * z / (4 * whole * whole))
    low, high = (100 * max(0, (middle + s * half) / (1 + z * z / whole)) for s in (-1, 1))
    return f"{100 * p:.1f}%", f"{part} of {whole}; 95% interval {low:.0f}% to {high:.0f}%"


def typical(pairs, unit, middle=statistics.median, digits=1):
    """pairs = (machine, value). One machine: middle, lowest, highest. More machines: one value per machine first."""
    pairs = list(pairs)
    if not pairs:
        return "no data", ""
    by_machine = {}
    for machine, value in pairs:
        by_machine.setdefault(machine, []).append(value)
    word = "mean" if middle is statistics.mean else "median"
    show = lambda v: f"${v:.{digits}f}" if unit == "$" else f"{v:.{digits}f}{'' if unit == '%' else ' '}{unit}"
    if len(by_machine) == 1:
        values = [v for _, v in pairs]
        return show(middle(values)), f"{word} of {len(values)}; {min(values):.{digits}f} to {max(values):.{digits}f}"
    values = [middle(v) for v in by_machine.values()]
    return show(statistics.median(values)), f"median of {len(values)} machines; {min(values):.{digits}f} to {max(values):.{digits}f}"


def p95(values):
    values = sorted(values)
    return values[min(len(values) - 1, int(0.95 * len(values)))]


def table(policy):
    runs = {r["run_id"]: r for r in read("runs") if r["scenario"] != "practice" and r["policy_id"] == policy}     # practice is not counted
    deploys, recovery, findings, resources, requests = (
        [x for x in read(name) if x["run_id"] in runs] for name in ("deployments", "recovery", "findings", "resources", "requests"))
    prices = json.loads(next(LOGS.glob("**/prices.json")).read_text())
    machine = {i: r["machine"] for i, r in runs.items()}
    group = {i: GROUPS.get(r["scenario"] + (r["variant"] or "" if r["scenario"] == "s3" else "")) for i, r in runs.items()}
    by_deploy = {d["deploy_id"]: d for d in deploys}
    rows = []

    def add(metric, which, answer):
        rows.append((metric, which, *answer))

    add("1. Pipeline time (PET)", "normal release", typical(((machine[i], seconds(r["t_start"], r["t_end"]))
        for i, r in runs.items() if r["scenario"] == "s1"), "s"))
    for name in GROUPS.values():
        some = [d for d in deploys if group[d["run_id"]] == name]
        if not some:
            continue
        add("2. Deployment success (DSR)", name, share(sum(d["outcome"] == "healthy" for d in some), len(some)))
        # Our own definition: a change "failed" only if users already had it. Releases stopped earlier are shown apart.
        changes = {d["change_id"] for d in some}
        failed = {d["change_id"] for d in some if d["failure_phase"] == "after_release" and d["remediation"] != "none"}
        early = {d["change_id"] for d in some if d["failure_phase"] == "rollout"}
        add("3. Change failure (CFR)", name, share(len(failed), len(changes)))
        add("3b. Stopped before users, not in CFR", name, share(len(early), len(changes)))
    blocked = sum(r["result"] == "blocked" for r in runs.values())
    add("3c. Blocked by the security gate", "all runs", (str(blocked), f"of {len(runs)} runs; never deployed, not in CFR"))

    fixed = [r for r in recovery if r["t_recovered"]]
    back = lambda some: [(machine[r["run_id"]], seconds(r["t_failure"], r["t_recovered"])) for r in some]
    planned = [r for r in recovery if r["fault_id"]]
    value, detail = typical(back(r for r in fixed if r["fault_id"]), "s", statistics.mean)
    add("4. Recovery time (MTTR)", "all faults", (value, detail and f"{detail}; {len(planned) - sum(r in fixed for r in planned)} did not recover"))
    for name in sorted({r["fault_id"] or group[r["run_id"]] for r in recovery}):
        mine = [r for r in recovery if (r["fault_id"] or group[r["run_id"]]) == name]
        ok = [r for r in mine if r in fixed]
        lost = statistics.median(by_deploy[r["deploy_id"]]["images_lost"] for r in mine)
        value, detail = typical(back(ok), "s")
        add("4. Recovery time (MTTR)", name, (value, f"users saw errors for {statistics.median(r['outage_s'] for r in mine):.1f} s; "
            f"{lost:.0f} images lost; {detail}; {len(mine) - len(ok)} did not recover"))

    # Scanning the same item on 5 machines is not 5 new facts, so every planted item counts once.
    for metric, truth in (("5. Flaws found (VDR)", "vulnerable"), ("5. False alarms", "safe")):
        items = {}
        for f in findings:
            if f["truth"] == truth:
                items.setdefault(f["item_id"], []).append(f["detected"])
        hits = sum((all if truth == "vulnerable" else any)(v) for v in items.values())
        add(metric, "Trivy, planted items", share(hits, len(items)))

    for name in GROUPS.values():
        good = [d for d in deploys if d["outcome"] == "healthy" and group[d["run_id"]] == name]
        if not good:
            continue
        use = []
        for d in good:
            mine = [50 * (min(1, r["cpu_used"] / d["cpu_allocated"]) + min(1, r["mem_used_gib"] / d["mem_allocated_gib"]))
                    for r in resources if r["deploy_id"] == d["deploy_id"] and r["version"] == d["run_id"]]
            use += [(machine[d["run_id"]], statistics.mean(mine))] if mine else []
        add("6. Resource use (RUE)", name, typical(use, "%"))
        hourly = lambda d: d["replicas"] * (d["cpu_allocated"] * prices["cpu_hour_usd"] + d["mem_allocated_gib"] * prices["gib_hour_usd"])
        add("7. Deployment cost (DC)", name, typical(((machine[d["run_id"]], hourly(d) * seconds(d["t_deploy_start"], d["t_removed"]) / 3600)
            for d in good), "$", digits=5))
    add("8. Imaging latency (MIIL)", "real model", ("from Kaggle", f"look up {SETTINGS['config_id']} in the Kaggle table"))

    for load in SETTINGS["load_steps"]:                 # scenario 2: only the new version, once it was ready
        mine = [r for r in requests if r["kind"] == "image" and runs[r["run_id"]]["scenario"] == "s2" and r["load"] == load
                and by_deploy[r["deploy_id"]]["t_ready"] and r["t_sent"] >= by_deploy[r["deploy_id"]]["t_ready"]]
        if not mine:
            continue
        name = f"many images, {load:.0%} load"
        per_run = {}
        for r in mine:
            if r["status"] == 200:
                per_run.setdefault(r["run_id"], []).append(r["latency_ms"])
        add("Waiting time, 95% of images (stand-in)", name, typical(((machine[i], p95(v)) for i, v in per_run.items()), "ms", digits=0))
        add("Images lost", name, share(sum(r["status"] != 200 for r in mine), len(mine)))
    jump = [r for r in requests if r["kind"] == "image" and runs[r["run_id"]]["scenario"] == "s6" and r["load"] == SETTINGS["load_steps"][-1]]
    if jump:
        add("Images lost", "load jump + neighbour, during the jump", share(sum(r["status"] != 200 for r in jump), len(jump)))

    for size in ("4x64x64x64", "4x240x240x155"):
        add("Request overhead (stand-in)", size, typical(((machine[r["run_id"]], r["overhead_ms"]) for r in requests
            if r["kind"] == "image" and r["input_size"] == size and r["overhead_ms"] and runs[r["run_id"]]["scenario"] == "s1"), "ms"))
    return rows, runs


def check_prediction():
    """Tests every line of PREDICTION.md that can be wrong. The limits below are copied from that file."""
    runs = {r["run_id"]: r for r in read("runs") if r["scenario"] != "practice"}
    deploys = {d["run_id"]: d for d in read("deployments") if d["run_id"] in runs}
    recovery = {r["run_id"]: r for r in read("recovery") if r["run_id"] in runs}
    resources = read("resources")
    rows = []

    def pick(policy, scenario, variant=None):
        return [i for i, r in runs.items() if (r["policy_id"], r["scenario"], r["variant"]) == (policy, scenario, variant)]

    def middle(ids, value):
        """The middle of the machines. None if a value is missing, for example when a run never recovered."""
        by_machine = {}
        for i in ids:
            by_machine.setdefault(runs[i]["machine"], []).append(value(i))
        if not by_machine or any(v is None for values in by_machine.values() for v in values):
            return None
        return statistics.median(statistics.median(v) for v in by_machine.values())

    def add(what, normal, picked, expected, right):
        show = lambda v: "no data" if v is None else v if isinstance(v, str) else f"{v:.1f}"
        rows.append((what, show(normal), show(picked), expected, "cannot say" if right is None else "yes" if right else "**no**"))

    def between(what, low, high, value, scenario, variant=None):
        old, new = (middle(pick(p, scenario, variant), value) for p in ("baseline", "picked"))
        add(what, old, new, f"{low} to {high}", None if new is None else low <= new <= high)

    back = lambda i: seconds(recovery[i]["t_failure"], recovery[i]["t_recovered"]) if i in recovery and recovery[i]["t_recovered"] else None
    for fault, low, high in (("F1", 26, 36), ("F2", 26, 36), ("F3", 26, 36), ("F4", 26, 36), ("F5", 8, 12), ("F6", 28, 38)):
        between(f"Recovery {fault}, seconds", low, high, back, "s5", fault)

    def mean_of_six(policy):
        by_machine = {}
        for i, r in runs.items():
            if r["policy_id"] == policy and r["scenario"] == "s5":
                by_machine.setdefault(r["machine"], []).append(back(i))
        if not by_machine or any(None in v or len(v) != 6 for v in by_machine.values()):
            return None
        return statistics.median(statistics.mean(v) for v in by_machine.values())

    old, new = mean_of_six("baseline"), mean_of_six("picked")
    add("Recovery, mean of the six faults, seconds", old, new, "24 to 33", None if new is None else 24 <= new <= 33)
    between("F5, seconds of errors", 6, 10, lambda i: recovery[i]["outage_s"] if i in recovery else None, "s5", "F5")
    old, new = (middle(pick(p, "s5", "F5"), lambda i: deploys[i]["images_lost"]) for p in ("baseline", "picked"))
    add("F5, images lost", old, new, "lower than normal", None if None in (old, new) else new < old)

    passed = lambda ids: sum(i in deploys and deploys[i]["outcome"] == "healthy" for i in ids)
    count = lambda ids: f"{passed(ids)} of {len(ids)}" if ids else None
    old, new = pick("baseline", "s1"), pick("picked", "s1")
    add("Normal releases that pass", count(old), count(new), "at most 1 fails", len(new) - passed(new) < 2 if new else None)
    a, b = (middle(ids, lambda i: seconds(runs[i]["t_start"], runs[i]["t_end"])) for ids in (old, new))
    add("Pipeline time, normal release, seconds", a, b, "within 10% of normal", None if None in (a, b) else abs(b - a) <= 0.1 * a)

    def use(i):
        d = deploys[i]
        mine = [50 * (min(1, r["cpu_used"] / d["cpu_allocated"]) + min(1, r["mem_used_gib"] / d["mem_allocated_gib"]))
                for r in resources if r["run_id"] == i and r["version"] == i]
        return statistics.mean(mine) if mine else None

    a, b = (middle([i for i in ids if passed([i])], use) for ids in (old, new))
    add("Resource use, normal release, %", a, b, "higher than normal", None if None in (a, b) else b > a)
    killed = lambda ids: sum("OOMKilled" in (deploys[i].get("container_trouble") or "") for i in ids if i in deploys)
    old, new = pick("baseline", "s2"), pick("picked", "s2")
    add("More images: releases that pass", count(old), count(new), "all", passed(new) == len(new) if new else None)
    add("More images: containers stopped for memory", str(killed(old)), str(killed(new)), "0", killed(new) == 0 if new else None)
    old, new = pick("baseline", "s6"), pick("picked", "s6")
    add("Load jump: releases that pass", count(old), count(new), "at most 2 (no better)", passed(new) < 3 if new else None)
    return rows


def show(head, rows):
    print("| " + " | ".join(head) + " |\n|" + " --- |" * len(head))
    for row in rows:
        print("| " + " | ".join(row) + " |")


def main():
    policies = [p for p in SETTINGS["policies"] if any(r["policy_id"] == p for r in read("runs"))]
    if not policies:
        raise SystemExit("There are no finished runs to measure. Look at the step above to see what went wrong.")
    results, runs = {}, {}
    for policy in policies:
        results[policy], some = table(policy)
        runs |= some
        # The usual name for one group of settings. The comparison gives one file for each group.
        name = "metrics.csv" if len(policies) == 1 else f"metrics-{policy}.csv"
        with open(LOGS / name, "w", newline="") as f:
            csv.writer(f).writerows([("metric", "group", "value", "detail"), *results[policy]])
    machines = {r["machine"]: r["cpu_model"] for r in runs.values()}
    print(f"## Results from {len(machines)} machine{'s' * (len(machines) > 1)} and {len(runs)} runs\n")
    if len(machines) < 5:
        print("A test of the test bed. Do not report these numbers as final results.\n")
    if len(policies) == 1:
        show(("Metric", "Which runs", "Value", "Detail"), results[policies[0]])
    else:
        sides = [{row[:2]: row[2:] for row in results[p]} for p in policies]
        cell = lambda side, key: "<br>".join(x for x in side.get(key, ("no data",)) if x)
        show(("Metric", "Which runs", "Normal settings", "Picked settings"),
             [(*key, *(cell(side, key) for side in sides)) for key in dict.fromkeys(k for side in sides for k in side)])
        print("\n### Was the prediction right?\n\nThe limits were fixed in PREDICTION.md before the test.\n")
        checks = check_prediction()
        show(("What", "Normal", "Picked", "Predicted for picked", "Right?"), checks)
        with open(LOGS / "prediction.csv", "w", newline="") as f:
            csv.writer(f).writerows([("what", "normal", "picked", "predicted", "right"), *checks])
    print("\nProcessors: " + "; ".join(f"machine {m}: {name}" for m, name in sorted(machines.items())))
    if len({r["versions_hash"] for r in runs.values()}) > 1:
        print("\n**Warning:** the machines did not all use the same tool versions. See versions.txt of each machine.")
    broken = read("broken_runs")
    if broken:
        print(f"\n**{len(broken)} runs broke:** " + ", ".join(b["run_id"] for b in broken))


if __name__ == "__main__":
    main()
