"""Small helpers that the other scripts share."""
import datetime
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"
WORK = ROOT / "work"
CONTEXT = "kind-msrcd-lab"      # the ONLY cluster these scripts may touch
NAMESPACE = "imaging"
SETTINGS = json.loads((ROOT / "lab/settings.json").read_text())


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def text(t):
    """A time as text, such as 2027-01-15T10:04:00.123Z. Empty stays empty."""
    return t and t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def when(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def log(name, **record):
    """Add one line to a log file."""
    with open(LOGS / f"{name}.jsonl", "a") as f:
        f.write(json.dumps(record) + "\n")


def run(*command, ok=True):
    """Run a program. With ok=True, stop if it fails."""
    done = subprocess.run([str(c) for c in command], cwd=ROOT, capture_output=True, text=True)
    if ok and done.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, command))[:200]}\n{done.stderr[-2000:]}")
    return done


def kubectl(*args, ok=True):
    return run("kubectl", "--context", CONTEXT, "-n", NAMESPACE, *args, ok=ok)


def check_target():
    """Safety rule: stop unless this really is our own throwaway cluster."""
    clusters = run("kind", "get", "clusters").stdout.split()
    server = run("kubectl", "config", "view", "-o",
                 f'jsonpath={{.clusters[?(@.name=="{CONTEXT}")].cluster.server}}').stdout
    if "msrcd-lab" not in clusters or not server.startswith("https://127.0.0.1:"):
        raise SystemExit("STOP: the test cluster 'msrcd-lab' was not found on this machine.")


def job_id():
    return "-".join(os.environ.get(x) or y for x, y in (("GITHUB_RUN_ID", "local"), ("GITHUB_RUN_ATTEMPT", "1"), ("MACHINE", "1")))
