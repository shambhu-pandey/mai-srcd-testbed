"""Scenario 4: makes the flawed files from the answer sheet (truth.csv) and marks the scanner's answers.

Nothing made here is ever installed, deployed or committed. The files are written into work/seeds,
scanned, and deleted. The "secrets" are random characters that open nothing.
"""
import base64
import csv
import json
import os
import random
import shutil
import string

from common import LOGS, ROOT, WORK, log, run

FOLDER = WORK / "seeds"


def answer_sheet():
    with open(ROOT / "lab/truth.csv") as f:
        return list(csv.DictReader(f))


def pod(flaw):
    """A Kubernetes file with one unsafe setting, or none."""
    root = "false" if flaw == "root-user" else "true"
    memory = "" if flaw == "no-memory-limit" else "\n          memory: 128Mi"
    p = f"""apiVersion: v1
kind: Pod
metadata:
  name: example
  namespace: scan-only
spec:
  hostNetwork: {str(flaw == "host-network").lower()}
  securityContext:
    runAsNonRoot: {root}
  containers:
    - name: example
      image: registry.invalid/example:1.0
      securityContext:
        privileged: {str(flaw == "privileged").lower()}
        runAsNonRoot: {root}
      resources:
        limits:
          cpu: 100m{memory}
"""
    if flaw == "docker-socket":
        p += """  volumes:
    - name: sock
      hostPath:
        path: /var/run/docker.sock
"""
    return p


def secret(kind):
    """A Python file that contains a fake secret, or that correctly reads it from the environment."""
    pick = random.SystemRandom().choices
    upper, mixed = string.ascii_uppercase + "234567", string.ascii_letters + string.digits
    if kind == "cloud-key":
        return 'key_id = "AK' + "IA" + "".join(pick(upper, k=16)) + '"\n'
    if kind == "access-token":
        return 'token = "gh' + "p_" + "".join(pick(mixed, k=36)) + '"\n'
    if kind == "private-key":
        body = base64.encodebytes(os.urandom(1200)).decode()
        line = "-----{} RSA PRIVATE " + "KEY-----\n"
        return line.format("BEGIN") + body + line.format("END")
    return 'import os\nsecret = os.environ["SECRET"]\n'


def make():
    shutil.rmtree(FOLDER, ignore_errors=True)
    for item in answer_sheet():
        place = FOLDER / item["item_id"]
        place.mkdir(parents=True)
        if item["group"] == "package":
            (place / "requirements.txt").write_text(item["content"] + "\n")
        elif item["group"] == "setting":
            (place / "pod.yaml").write_text(pod(item["content"]))
        elif item["group"] == "secret":
            (place / "settings.py").write_text(secret(item["content"]))


def same_rule(a, b):
    """KSV017, KSV-0017 and AVD-KSV-0017 are the same rule written in three ways."""
    def short(rule):
        letters = "".join(c for c in rule if c.isalpha()).upper().removeprefix("AVD")
        digits = "".join(c for c in rule if c.isdigit()).lstrip("0")
        return letters + digits
    return a == b or ("KSV" in b and short(a) == short(b))


def found_by_trivy(report):
    """Turn Trivy's report into simple lines: which file, which rule, how serious."""
    lines = []
    for part in report.get("Results") or []:
        for v in part.get("Vulnerabilities") or []:
            lines.append({"file": part["Target"], "rule": v["VulnerabilityID"], "severity": v["Severity"],
                          "kind": "package", "fix": v.get("FixedVersion", "")})
        for m in part.get("Misconfigurations") or []:
            if m.get("Status") == "FAIL":
                lines.append({"file": part["Target"], "rule": m["ID"], "severity": m["Severity"], "kind": "setting", "fix": ""})
        for s in part.get("Secrets") or []:
            lines.append({"file": part["Target"], "rule": s["RuleID"], "severity": s["Severity"], "kind": "secret", "fix": ""})
    return lines


def mark(run_id, lines, database_date, seconds):
    """Compare the scanner's answers with the answer sheet, one line for each planted item."""
    for item in answer_sheet():
        hits = [x for x in lines if item["item_id"] in x["file"].split("/") and same_rule(x["rule"], item["expected_rule"])]
        log("findings", run_id=run_id, tool="trivy", tool_db_date=database_date, item_id=item["item_id"],
            group=item["group"], truth=item["truth"], expected_rule=item["expected_rule"], detected=bool(hits),
            severity=hits[0]["severity"] if hits else None, scan_s=seconds)
