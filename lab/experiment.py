"""Runs the experiment and writes the logs.

  python3 lab/experiment.py quick            one normal release
  python3 lab/experiment.py pilot            every scenario, to check that all of them work
  python3 lab/experiment.py final            one machine's part of the final test
  python3 lab/experiment.py compare-check    the normal and the picked settings, every scenario once
  python3 lab/experiment.py compare          one machine's part of the comparison
  python3 lab/experiment.py one s1           only scenario 1, a normal release
  python3 lab/experiment.py one s2           only scenario 2, more and more images
  python3 lab/experiment.py one s3 A         only scenario 3, a smaller size, here A
  python3 lab/experiment.py one s4           only scenario 4, the planted flaws
  python3 lab/experiment.py one s5 F2        only scenario 5, a planned failure, here F2
  python3 lab/experiment.py one s6           only scenario 6, a load jump and a busy neighbour

Add the word "picked" at the end of a "one" command to use the picked settings instead of the normal ones.
"""
import hashlib
import json
import os
import random
import shutil
import statistics
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request

from common import (CONTEXT, LOGS, NAMESPACE, ROOT, SETTINGS, check_target, job_id, kubectl, log, now, run, text, when)
from pipeline import FAULTS, SIZES, Blocked, Pipeline, RolloutFailed, SmokeFailed
from traffic import FULL, Traffic, find_top_speed

MACHINE = int(os.environ.get("MACHINE") or 1)      # the final test runs on machines 1 to 5
IN_A_ROW = SETTINGS["probes_in_a_row"]             # for measuring, the same for all settings
SHORT = {"baseline": "base", "picked": "pick"}      # used in the names of the runs
BAD_STATES = {"ErrImagePull", "ImagePullBackOff", "CrashLoopBackOff", "Error", "OOMKilled", "RunContainerError"}


class PodWatcher(threading.Thread):
    """Looks at the containers every second and notes the first sign of trouble in the new version."""

    def __init__(self, known):
        super().__init__(daemon=True)
        self.known, self.stopping = known, threading.Event()
        self.pods, self.trouble, self.reason = {}, None, None

    def run(self):
        while not self.stopping.wait(1):
            answer = kubectl("get", "pods", "-l", "app=imaging", "-o", "json", ok=False)
            if answer.returncode != 0:
                continue
            for pod in json.loads(answer.stdout)["items"]:
                name = pod["metadata"]["name"]
                self.pods[name] = pod["metadata"]["labels"].get("release-tag")
                if name in self.known or self.trouble:
                    continue
                for c in pod["status"].get("containerStatuses", []):
                    states = [c.get("state", {}), c.get("lastState", {})]
                    reasons = {s.get(k, {}).get("reason") for s in states for k in ("waiting", "terminated")}
                    if reasons & BAD_STATES and "deletionTimestamp" not in pod["metadata"]:
                        self.trouble, self.reason = now(), ", ".join(sorted(reasons & BAD_STATES))


def first_unhealthy(pods):
    """For fault F3: the first time Kubernetes itself reported a failed health check."""
    events = json.loads(kubectl("get", "events", "-o", "json").stdout)["items"]
    times = [when(e.get("firstTimestamp") or e["eventTime"]) for e in events
             if e["reason"] == "Unhealthy" and e["involvedObject"]["name"] in pods]
    return min(times, default=None)


def bad(probe, limit):
    return probe["status"] != 200 or probe["latency_ms"] > limit


def wait_for_good_probes(traffic, since, limit, patience=180):
    """Recovered = the first of 5 good probes in a row. Returns None if that never happens."""
    end = time.monotonic() + patience
    while time.monotonic() < end:
        streak = []
        for p in traffic.probes(since):
            streak = [] if bad(p, limit) else streak + [p]
            if len(streak) == IN_A_ROW:
                return streak[0]["sent"]
        time.sleep(1)
    return None


def trouble_start(probes, limit, latest):
    """When the trouble really began: the first bad probe that was not followed by 5 good ones in a row."""
    start, good = None, 0
    for p in probes:
        if bad(p, limit):
            start, good = start or p["sent"], 0
        else:
            good += 1
            if good == IN_A_ROW:
                start = None
    return min(start or latest, latest)


def outage_seconds(probes):
    """Adds up the time from each first failed probe to the next good one."""
    total, down_since = 0.0, None
    for p in probes:
        if p["status"] != 200:
            down_since = down_since or p["sent"]
        elif down_since:
            total, down_since = total + (p["sent"] - down_since).total_seconds(), None
    if down_since:
        total += (probes[-1]["sent"] - down_since).total_seconds()
    return round(total, 2)


def ask_prometheus(query, start, end):
    url = "http://127.0.0.1:9090/api/v1/query_range?" + urllib.parse.urlencode(
        {"query": query, "start": start.timestamp(), "end": end.timestamp(), "step": 5})
    with urllib.request.urlopen(url, timeout=30) as reply:
        series = json.load(reply)["data"]["result"]
    return {(s["metric"]["pod"], float(t)): float(v) for s in series for t, v in s["values"] if v != "NaN"}


def save_resources(run_id, deploy_id, pods, start, end):
    this = f'namespace="{NAMESPACE}",container="app"'
    cpu = ask_prometheus(f"sum by (pod) (rate(container_cpu_usage_seconds_total{{{this}}}[30s]))", start, end)
    memory = ask_prometheus(f"sum by (pod) (container_memory_working_set_bytes{{{this}}})", start, end)
    held = ask_prometheus(f"100 * sum by (pod) (rate(container_cpu_cfs_throttled_periods_total{{{this}}}[30s]))"
                          f" / sum by (pod) (rate(container_cpu_cfs_periods_total{{{this}}}[30s]))", start, end)
    for (pod, t) in sorted(set(cpu) & set(memory), key=lambda k: k[1]):
        log("resources", run_id=run_id, deploy_id=deploy_id, t=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t)),
            pod=pod, version=pods.get(pod), cpu_used=round(cpu[pod, t], 4), mem_used_gib=round(memory[pod, t] / 2**30, 4),
            cpu_throttled_pct=round(held[pod, t], 1) if (pod, t) in held else None)


def gib(memory):
    return int(memory[:-2]) / {"Gi": 1, "Mi": 1024}[memory[-2:]]


def back_to_start():
    """Every run begins from the same healthy version."""
    # Without --reset-values Helm would quietly keep the settings of the run before.
    run("helm", "upgrade", "--install", "imaging", "chart", "-n", NAMESPACE, "--kube-context", CONTEXT,
        "--reset-values", "--wait", "--timeout", "5m")
    kubectl("wait", "--for=delete", "pod", "-l", "app=imaging,release-tag!=good", "--timeout=90s", ok=False)


def neighbour(action):
    if action == "start":
        kubectl("apply", "-f", ROOT / "lab/neighbour.yaml")
        kubectl("wait", "--for=condition=Ready", "pod/neighbour", "--timeout=60s")
    else:
        kubectl("delete", "pod", "neighbour", "--ignore-not-found", "--wait=true", ok=False)


def one_run(run_id, scenario, variant, repeat, policy, order, speed):
    """One release from start to finish. variant is a fault (F1 to F6), a small size (A or B) or empty."""
    chosen = SETTINGS["policies"][policy]               # what this group of settings changes; the rest stays normal
    base, go_back_after = SETTINGS["config"] | chosen.get("config", {}), chosen.get("go_back_after", SETTINGS["go_back_after"])
    deploy_id = run_id + "-1"
    print(f"\n--- {order}. {run_id}", flush=True)
    back_to_start()
    known = set(kubectl("get", "pods", "-l", "app=imaging", "-o", "name").stdout.replace("pod/", "").split())
    fault = variant if scenario == "s5" else None
    changes = FAULTS[fault] if fault else SIZES["shared"] if scenario == "s6" else SIZES[variant] if scenario == "s3" else {}
    line = Pipeline(run_id, base, changes, seeded=scenario == "s4")
    pods = PodWatcher(known)
    # A probe may have to wait behind an image, so "too slow" is measured in image times: more than 3 of them.
    limit = round(SETTINGS["slow_factor"] * speed["quiet_ms"])
    low, _, high = SETTINGS["load_steps"]
    result, outcome, phase, remedy, t_ready, t_removed, failure = "passed", None, "none", "none", None, None, None

    def undo(t_failure, t_detected, reason):
        """The new version was released but is bad: put the old one back and wait until it works."""
        nonlocal result, outcome, phase, remedy, t_removed, failure
        t_failure = trouble_start(traffic.probes(line.t_deploy), limit, t_failure)
        run("helm", "rollback", "imaging", "-n", NAMESPACE, "--kube-context", CONTEXT, "--wait", "--timeout", "3m")
        t_removed = now()
        result, outcome, phase, remedy = "failed", "failed", "after_release", "rollback"
        failure = {"t_failure": t_failure, "t_detected": t_detected, "reason": reason,
                   "t_recovered": wait_for_good_probes(traffic, t_removed, limit), "recovery_method": "helm_rollback"}

    if scenario == "s6":
        neighbour("start")
    with Traffic(speed, SETTINGS["load_share"], SETTINGS["probe_every_s"]) as traffic:
        time.sleep(20)                                  # a quiet look at the old version, to know what is normal
        began = now()
        usual = statistics.median(p["latency_ms"] for p in traffic.probes())
        spike = threading.Timer(SETTINGS["step_s"], traffic.set_load, [low])
        if scenario == "s6":                            # the load jumps up, and the release starts at that moment
            time.sleep(SETTINGS["step_s"] - 20)
            traffic.set_load(high)
            spike.start()
        pods.start()
        try:
            line.go()
            outcome, t_ready = "healthy", line.t_end
        except Blocked:
            result = "blocked"
        except RolloutFailed:                           # F1 to F4: Helm already put the old version back
            back = now()
            result, outcome, phase, remedy, t_removed = "failed", "failed", "rollout", "rollback", back
            new = {p for p in pods.pods if p not in known}
            failure = {"t_failure": pods.trouble or first_unhealthy(new) or line.t_deploy, "reason": pods.reason or "not ready",
                       "t_detected": line.t_detected, "t_recovered": wait_for_good_probes(traffic, back, limit),
                       "recovery_method": "helm_auto"}
        except SmokeFailed as e:                        # released, but the first test images already go wrong
            undo(line.t_bad, line.t_detected, str(e))

        if outcome == "healthy" and scenario == "s2":   # more and more images. Going back would not help here
            for share in SETTINGS["load_steps"]:
                traffic.set_load(share)
                time.sleep(SETTINGS["step_s"])
        elif outcome == "healthy":                      # watch the new version for 3 minutes
            until = time.monotonic() + SETTINGS["watch_s"]
            while time.monotonic() < until and failure is None:
                time.sleep(1)
                last = traffic.probes(t_ready)[-go_back_after:]
                if len(last) == go_back_after and all(bad(p, limit) for p in last):      # F5 and F6 end up here
                    undo(last[0]["sent"], now(), "errors" if last[0]["status"] != 200 else "slow")
        spike.cancel()
        pods.stopping.set()
    if scenario == "s6":
        neighbour("stop")

    if scenario == "s1" and outcome == "healthy":       # full-size images, one at a time, to measure the overhead
        for _ in range(SETTINGS["full_size_images"]):
            traffic.one("image", FULL)
    ended = now()

    config = base | {k: v for k, v in changes.items() if k in ("cpu", "cpuRequest", "memory") and not fault}
    traffic.save(run_id, deploy_id)
    save_resources(run_id, deploy_id, pods.pods, began, ended)
    log("runs", run_id=run_id, scenario=scenario, variant=variant, policy_id=policy, go_back_after=go_back_after, repeat_no=repeat,
        machine=MACHINE, job_id=job_id(), order_in_job=order, cpu_model=cpu_model(), runner_image=runner_image(),
        config_id=SETTINGS["config_id"], model_sha256=SETTINGS["model_sha256"], config=config, versions_hash=versions_hash(),
        speed=speed, load_steps=traffic.steps, usual_probe_ms=usual, probe_limit_ms=limit,
        t_start=text(line.t_start), t_end=text(line.t_end), stages=line.stages, result=result)
    if outcome:
        used = base | changes
        log("deployments", run_id=run_id, deploy_id=deploy_id, change_id=run_id, attempt_no=1, t_deploy_start=text(line.t_deploy),
            t_ready=text(t_ready), t_removed=text(t_removed or ended), outcome=outcome, failure_phase=phase, remediation=remedy,
            injected_fault=fault, container_trouble=pods.reason, images_lost=traffic.lost_images(line.t_deploy),
            cpu_allocated=float(used.get("cpuRequest") or used["cpu"]), mem_allocated_gib=gib(used["memory"]), replicas=1)
    if failure:
        log("recovery", run_id=run_id, deploy_id=deploy_id, fault_id=fault, t_injected=text(line.t_deploy),
            t_failure=text(failure["t_failure"]), t_detected=text(failure["t_detected"]), t_recovered=text(failure["t_recovered"]),
            recovery_method=failure["recovery_method"], reason=failure["reason"],
            outage_s=outage_seconds(traffic.probes(line.t_deploy)))
    run("docker", "image", "rm", f"localhost/imaging-app:{run_id}", ok=False)
    free = shutil.disk_usage(ROOT).free / 1e9
    why = f" ({failure['reason']})" if failure else ""
    print(f"    {result}{why}; pipeline {(line.t_end - line.t_start).total_seconds():.0f} s; {free:.1f} GB disk free", flush=True)


def cpu_model():
    names = [x.split(":")[1].strip() for x in open("/proc/cpuinfo") if x.startswith("model name")]
    return names[0] if names else "unknown"


def runner_image():
    return f"{os.environ.get('ImageOS', 'local')}-{os.environ.get('ImageVersion', '')}"


def versions_hash():
    return hashlib.sha256((LOGS / "versions.txt").read_bytes()).hexdigest()[:12]


def compare_plan(what):
    """The normal and the picked settings. The two runs of a pair follow each other, so both meet the same machine speed."""
    normal, other = (6, 2) if what == "compare" else (1, 1)
    pairs = [("s1", None, n) for n in range(1, normal + 1)] + [("s5", f, 1) for f in FAULTS]
    pairs += [(s, None, n) for s in ("s2", "s6") for n in range(1, other + 1)]
    mix = random.Random(2027 + MACHINE)
    mix.shuffle(pairs)
    first = [i % 2 for i in range(len(pairs))]          # each setting goes first in half of the pairs
    mix.shuffle(first)
    plan = [(*pair, policy) for pair, turn in zip(pairs, first) for policy in (list(SHORT)[::-1] if turn else SHORT)]
    return [("practice", None, 1, "baseline")] + plan


def make_plan(what):
    """The list of runs, in mixed order, so that a slow moment does not hit only one scenario."""
    if what == "quick":
        return [("s1", None, 1, "baseline")]
    if what.startswith("compare"):
        return compare_plan(what)
    many = {"pilot": 1, "final": 2}[what]
    plan = [("s1", None, n) for n in range(1, 3 * many + 1)] + [("s2", None, n) for n in range(1, many + 1)]
    plan += [("s3", size, n) for size in ("A", "B") for n in range(1, many + 1)] + [("s4", None, 1)]
    plan += [("s5", f, 1) for f in FAULTS] + [("s6", None, n) for n in range(1, many + 1)]
    random.Random(2026 + MACHINE).shuffle(plan)         # each machine has its own order, the same one every time
    return [(*r, "baseline") for r in [("practice", None, 1)] + plan]      # the first run is slower, so it is not counted


def main():
    check_target()
    (LOGS / "raw").mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "lab/prices.json", LOGS)
    args = sys.argv[1:]
    policy = "picked" if args[:1] == ["one"] and args[-1] == "picked" else "baseline"
    if policy == "picked":
        args.pop()
    if args in (["quick"], ["pilot"], ["final"], ["compare-check"], ["compare"]):
        plan = make_plan(args[0])
    elif args[:1] == ["one"] and len(args) in (2, 3):
        variants = {"s1": [None], "s2": [None], "s3": ["A", "B"], "s4": [None], "s5": list(FAULTS), "s6": [None]}
        scenario, variant = args[1], args[2] if len(args) == 3 else None
        if variant not in variants.get(scenario, []):
            raise SystemExit(__doc__)
        plan = [(scenario, variant, 1, policy)]
    else:
        raise SystemExit(__doc__)

    print("Finding out how many images per second the app can handle ...", flush=True)
    back_to_start()
    speed = find_top_speed()
    print(f"Machine {MACHINE}: one image takes {speed['quiet_ms']:.0f} ms, so the top speed is {speed['top_per_s']} per second.", flush=True)

    broken = 0
    for order, (scenario, variant, repeat, policy) in enumerate(plan, 1):
        run_id = "-".join(x for x in (f"m{MACHINE}", scenario, (variant or "").lower(), SHORT[policy], f"{repeat:03d}") if x)
        try:
            one_run(run_id, scenario, variant, repeat, policy, order, speed)
        except Exception:                               # one broken run must not lose the others
            broken += 1
            neighbour("stop")
            print(traceback.format_exc(), flush=True)
            log("broken_runs", run_id=run_id, t=text(now()), error=traceback.format_exc()[-3000:])
    print(f"\nFinished: {len(plan) - broken} of {len(plan)} runs worked.")
    sys.exit(1 if broken else 0)


if __name__ == "__main__":
    main()
