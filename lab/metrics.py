"""Reads the logs and works out the metrics. Prints a table and saves logs/metrics.csv."""
import csv
import json
import math
import statistics

from common import LOGS, SETTINGS, when


def read(name):
    path = LOGS / f"{name}.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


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


def middle(values, unit):
    if not values:
        return "no data", ""
    return f"{statistics.median(values):.1f} {unit}", f"median of {len(values)}; {min(values):.1f} to {max(values):.1f}"


def table():
    runs, deploys = {r["run_id"]: r for r in read("runs")}, read("deployments")
    recovery, findings, resources, requests = read("recovery"), read("findings"), read("resources"), read("requests")
    prices = json.loads((LOGS / "prices.json").read_text())
    rows = []

    def add(metric, group, answer):
        rows.append((metric, group, *answer))

    add("1. Pipeline time (PET)", "normal runs", middle([seconds(r["t_start"], r["t_end"]) for r in runs.values() if r["scenario"] == "s1"], "s"))
    for name, some in (("no planned fault", [d for d in deploys if not d["injected_fault"]]), ("planned fault", [d for d in deploys if d["injected_fault"]])):
        add("2. Deployment success (DSR)", name, share(sum(d["outcome"] == "healthy" for d in some), len(some)))
        changes = {d["change_id"] for d in some}
        failed = {d["change_id"] for d in some if d["failure_phase"] == "after_release" and d["remediation"] != "none"}
        # Our own definition: a change "failed" only if users already had it. Releases stopped earlier are shown apart.
        add("3. Change failure (CFR)", name, share(len(failed), len(changes)))
        early = {d["change_id"] for d in some if d["failure_phase"] == "rollout"}
        add("3b. Stopped before users, not in CFR", name, share(len(early), len(changes)))
    blocked = sum(r["result"] == "blocked" for r in runs.values())
    add("3c. Blocked by the security gate", "all runs", (str(blocked), f"of {len(runs)} runs; never deployed, not in CFR"))
    fixed = [r for r in recovery if r["t_recovered"]]
    times = [seconds(r["t_failure"], r["t_recovered"]) for r in fixed]
    add("4. Recovery time (MTTR)", "all faults", (f"{statistics.mean(times):.1f} s", f"mean of {len(times)}; {len(recovery) - len(fixed)} did not recover") if times else ("no data", ""))
    for r in sorted(fixed, key=lambda r: r["fault_id"] or ""):
        add("4. Recovery time (MTTR)", r["fault_id"] or "unplanned", (f"{seconds(r['t_failure'], r['t_recovered']):.1f} s", f"users saw errors for {r['outage_s']} s"))
    for name, truth in (("5. Flaws found (VDR)", "vulnerable"), ("5. False alarms", "safe")):
        some = [f for f in findings if f["truth"] == truth]
        add(name, "Trivy, planted items", share(sum(f["detected"] for f in some), len(some)))
    use = []
    for d in deploys:
        mine = [r for r in resources if r["deploy_id"] == d["deploy_id"] and r["version"] == d["run_id"] and d["outcome"] == "healthy"]
        use += [50 * (min(1, r["cpu_used"] / d["cpu_allocated"]) + min(1, r["mem_used_gib"] / d["mem_allocated_gib"])) for r in mine]
    add("6. Resource use (RUE)", "new version, healthy runs", (f"{statistics.mean(use):.1f}%", f"mean of {len(use)} samples") if use else ("no data", ""))
    cost = [d["replicas"] * (d["cpu_allocated"] * prices["cpu_hour_usd"] + d["mem_allocated_gib"] * prices["gib_hour_usd"])
            * seconds(d["t_deploy_start"], d["t_removed"]) / 3600 for d in deploys if d["outcome"] == "healthy"]
    add("7. Deployment cost (DC)", "healthy runs, calculated", (f"${statistics.mean(cost):.5f}", f"mean of {len(cost)}; no money was paid") if cost else ("no data", ""))
    add("8. Imaging latency (MIIL)", "real model", ("from Kaggle", f"look up {SETTINGS['config_id']} in the Kaggle table"))
    for size in ("4x64x64x64", "4x240x240x155"):
        add("Request overhead (stand-in)", size, middle([r["overhead_ms"] for r in requests
            if r["kind"] == "image" and r["input_size"] == size and r["overhead_ms"] and (r["offered_rate"] is None or size == "4x64x64x64")], "ms"))
    return rows


if __name__ == "__main__":
    if not read("runs"):
        raise SystemExit("There are no finished runs to measure. Look at the step above to see what went wrong.")
    rows = table()
    with open(LOGS / "metrics.csv", "w", newline="") as f:
        csv.writer(f).writerows([("metric", "group", "value", "detail"), *rows])
    print("## Pilot results\n\nA small first test. Do not report these numbers as final results.\n")
    print("| Metric | Which runs | Value | Detail |\n| --- | --- | --- | --- |")
    for row in rows:
        print("| " + " | ".join(row) + " |")
    broken = read("broken_runs")
    if broken:
        print(f"\n**{len(broken)} runs broke:** " + ", ".join(b["run_id"] for b in broken))
