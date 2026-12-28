"""The CI/CD pipeline: build, test, scan, security gate, load, deploy, smoke test."""
import json
import subprocess
import time

import seeds
from common import CONTEXT, LOGS, NAMESPACE, ROOT, SETTINGS, WORK, log, now, run, text
from traffic import SMALL, send

IMAGE = "localhost/imaging-app"
TRIVY = ROOT / "bin/trivy"

# Scenario 5: how each planned failure is switched on.
FAULTS = {
    "F1": {"image.tag": "does-not-exist"},      # the container image is missing
    "F2": {"fault": "crash"},                   # the app stops at start
    "F3": {"fault": "never-ready"},             # the app never says it is ready
    "F4": {"memory": "256Mi"},                  # far too little memory
    "F5": {"fault": "late-errors"},             # fails 60 seconds after start
    "F6": {"fault": "slow"},                    # four times slower
}


# Scenario 3: two smaller sizes. Scenario 6: the app shares the machine with a busy neighbour.
SIZES = {
    "A": {"cpu": SETTINGS["small_sizes"]["A"]["cpu"], "memory": SETTINGS["small_sizes"]["A"]["memory"]},
    "B": {"cpu": SETTINGS["small_sizes"]["B"]["cpu"], "memory": SETTINGS["small_sizes"]["B"]["memory"]},
    "shared": {"cpuRequest": "0.5", "cpu": "2"},        # 0.5 is promised, 2 is the most it may use
}


class Blocked(Exception):
    """The security gate said no, so nothing is deployed."""


class RolloutFailed(Exception):
    """Helm could not start the new version and put the old one back."""


class SmokeFailed(Exception):
    """The new version started, but its first test images did not come back well."""


class Pipeline:
    def __init__(self, run_id, config, changes, seeded=False):
        self.run_id, self.config, self.changes, self.seeded = run_id, config, changes, seeded
        self.stages, self.findings, self.t_deploy, self.t_detected, self.t_bad = [], [], None, None, None

    def go(self):
        self.t_start = now()
        try:
            for stage in (self.build, self.test, self.scan, self.gate, self.load, self.deploy, self.smoke):
                record = {"name": stage.__name__, "start": text(now()), "status": "failed"}
                self.stages.append(record)
                try:
                    stage()
                    record["status"] = "passed"
                except Blocked:
                    record["status"] = "blocked"
                    raise
                finally:
                    record["end"] = text(now())
        finally:
            self.t_end = now()

    def build(self):
        run("docker", "build", "--provenance=false", "-q", "-t", f"{IMAGE}:{self.run_id}", "--build-arg", f"APP_VERSION={self.run_id}", "app")

    def test(self):
        run("docker", "run", "--rm", "--network", "none", "--memory", "2g", f"{IMAGE}:{self.run_id}", "python", "test_server.py")

    def trivy(self, name, *args):
        """Run one scan, keep the full report, and return the simple version of it."""
        report = LOGS / "raw" / f"{self.run_id}-{name}.json"
        run(TRIVY, *args[:1], "--quiet", "--skip-version-check", "--disable-telemetry", "--format", "json", "-o", report, *args[1:])
        return seeds.found_by_trivy(json.loads(report.read_text()))

    def scan(self):
        date = json.loads(run(TRIVY, "version", "--format", "json").stdout)["VulnerabilityDB"]["UpdatedAt"]
        everything = ("--scanners", "vuln,secret,misconfig", "--skip-db-update", "--skip-check-update")
        start = time.perf_counter()
        # "The change" is the app folder and the chart folder, as in a normal code change.
        for folder in ("app", "chart"):
            self.findings += self.trivy(folder, "fs", *everything, folder)
        self.findings += self.trivy("image", "image", "--scanners", "vuln", "--skip-db-update", f"{IMAGE}:{self.run_id}")
        if self.seeded:
            seeds.make()
            begin = time.perf_counter()
            planted = self.trivy("seeds", "fs", *everything, seeds.FOLDER)
            seeds.mark(self.run_id, planted, date, round(time.perf_counter() - begin, 2))
            self.findings += planted
        seconds = round(time.perf_counter() - start, 2)
        if not self.seeded:
            for f in self.findings:
                if f["severity"] in ("HIGH", "CRITICAL"):
                    log("findings", run_id=self.run_id, tool="trivy", tool_db_date=date, item_id=None, group=f["kind"],
                        truth="unseeded", expected_rule=None, found_rule=f["rule"], detected=True,
                        severity=f["severity"], scan_s=seconds)

    def gate(self):
        """The rule: no secrets, no serious unsafe settings, no critical package flaw that has a fix."""
        reasons = [f for f in self.findings if f["kind"] == "secret"
                   or (f["kind"] == "setting" and f["severity"] in ("HIGH", "CRITICAL"))
                   or (f["kind"] == "package" and f["severity"] == "CRITICAL" and f["fix"])]
        if reasons:
            self.stages[-1]["reasons"] = sorted({f["rule"] for f in reasons})
            raise Blocked()

    def load(self):
        run("kind", "load", "docker-image", f"{IMAGE}:{self.run_id}", "--name", "msrcd-lab")

    def deploy(self):
        """Start the new version. --atomic means: if it does not become healthy in time, go back by itself."""
        values = {"image.tag": self.run_id, "cpu": self.config["cpu"], "memory": self.config["memory"],
                  "maxSurge": self.config["max_surge"], "maxUnavailable": self.config["max_unavailable"]}
        values |= self.changes
        command = ["helm", "upgrade", "imaging", "chart", "-n", NAMESPACE, "--kube-context", CONTEXT,
                   "--reset-values", "--atomic", "--debug", "--timeout", f"{self.config['rollout_timeout_s']}s"]
        for name, value in values.items():
            command += ["--set-string" if name in ("cpu", "cpuRequest", "image.tag") else "--set", f"{name}={value}"]
        self.t_deploy = now()
        helm = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        with open(LOGS / "raw" / f"{self.run_id}-helm.txt", "w") as f:
            for line in helm.stderr:            # read line by line, to note when Helm sees the failure
                f.write(f"{text(now())} {line}")
                if self.t_detected is None and "upgrade failed" in line.lower():
                    self.t_detected = now()
        if helm.wait() != 0:
            self.t_detected = self.t_detected or now()
            raise RolloutFailed()

    def smoke(self):
        for _ in range(3):
            reply = send(SMALL)
            if reply["status"] != 200:
                self.t_bad, self.t_detected = reply["sent"], now()
                raise SmokeFailed(f"smoke test: {reply['status']}")
