"""Sends images to the app, the way hospital software would, and notes how each request went."""
import http.client
import os
import statistics
import threading
import time

from common import log, now, text

HOST, PORT = "127.0.0.1", 8080          # this machine only
SMALL, PROBE, FULL = (4, 64, 64, 64), (4, 32, 32, 32), (4, 240, 240, 155)


def send(shape, timeout=15):
    """Send one made-up image (random numbers). Returns what happened."""
    body = os.urandom(2 * shape[0] * shape[1] * shape[2] * shape[3])
    sent, start = now(), time.perf_counter()
    status, version, infer = "timeout", None, None
    link = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        link.request("POST", "/predict", body, {"X-Shape": ",".join(map(str, shape))})
        reply = link.getresponse()
        reply.read()
        status, version = reply.status, reply.getheader("X-Version")
        infer = float(reply.getheader("X-Infer-Ms") or 0) or None
    except TimeoutError:
        pass
    except (OSError, http.client.HTTPException):
        status = "no-connection"
    finally:
        link.close()
    return {"sent": sent, "status": status, "version": version, "infer_ms": infer,
            "latency_ms": round(1000 * (time.perf_counter() - start), 2)}


class Traffic:
    """Sends images at a steady rate, plus one small probe every 2 seconds, until stopped."""

    def __init__(self, rate, probe_every):
        self.rate, self.probe_every = rate, probe_every
        self.results, self.stopping, self.workers = [], threading.Event(), []
        self.lock = threading.Lock()

    def one(self, kind, shape, rate=None):
        r = send(shape) | {"kind": kind, "shape": shape, "rate": rate}
        with self.lock:
            self.results.append(r)
        return r

    def steady(self, kind, shape, every, rate):
        """Start a request every so many seconds, even if earlier ones are still waiting."""
        start, n = time.monotonic(), 0
        while not self.stopping.wait(max(0, start + n * every - time.monotonic())):
            t = threading.Thread(target=self.one, args=(kind, shape, rate))
            t.start()
            self.workers.append(t)
            n += 1

    def __enter__(self):
        self.loops = [threading.Thread(target=self.steady, args=("probe", PROBE, self.probe_every, None))]
        if self.rate:
            self.loops.append(threading.Thread(target=self.steady, args=("image", SMALL, 1 / self.rate, self.rate)))
        for t in self.loops:
            t.start()
        return self

    def __exit__(self, *_):
        self.stopping.set()
        for t in self.loops + self.workers:
            t.join()

    def probes(self, since=None):
        with self.lock:
            found = [r for r in self.results if r["kind"] == "probe" and (since is None or r["sent"] >= since)]
        return sorted(found, key=lambda r: r["sent"])

    def save(self, run_id, deploy_id):
        for r in sorted(self.results, key=lambda r: r["sent"]):
            infer = r["infer_ms"]
            log("requests", run_id=run_id, deploy_id=deploy_id, t_sent=text(r["sent"]), kind=r["kind"],
                input_size="x".join(map(str, r["shape"])), offered_rate=r["rate"], infer_ms=infer,
                latency_ms=r["latency_ms"], overhead_ms=infer and round(r["latency_ms"] - infer, 2),
                status=r["status"], version=r["version"])


def find_capacity(seconds=30):
    """The highest steady rate at which 95% of requests finish within twice the quiet time. Rough on purpose."""
    quiet = statistics.median(send(SMALL)["latency_ms"] for _ in range(10))
    best = 0.2 * 1000 / quiet
    steps = []
    for share in (0.3, 0.45, 0.6, 0.75, 0.9):
        rate = share * 1000 / quiet
        with Traffic(rate, probe_every=3600) as t:
            time.sleep(seconds)
        times = sorted(r["latency_ms"] if r["status"] == 200 else float("inf")
                       for r in t.results if r["kind"] == "image")
        p95 = times[min(len(times) - 1, int(0.95 * len(times)))]
        steps.append({"rate": round(rate, 3), "p95_ms": p95 if p95 != float("inf") else None, "requests": len(times)})
        if p95 > 2 * quiet:
            break
        best = rate
    return {"quiet_ms": round(quiet, 1), "capacity_per_s": round(best, 3), "steps": steps}
