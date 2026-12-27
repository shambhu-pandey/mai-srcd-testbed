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
    """Sends images at a steady rate, plus one small probe every 2 seconds, until stopped.

    The load can change on the way. A load is written as a share of the top speed: 0.5, 0.8, 1.2 and so on.
    """

    def __init__(self, speed, share, probe_every):
        self.speed, self.probe_every = speed, probe_every
        self.results, self.steps, self.stopping, self.workers = [], [], threading.Event(), []
        self.lock = threading.Lock()
        self.set_load(share)

    def set_load(self, share):
        """The probes keep the app busy too, so their part is taken off the images."""
        probes = self.speed["probe_ms"] / 1000 / self.probe_every
        self.share, self.rate = share, round((share - probes) * self.speed["top_per_s"], 3)
        self.steps.append({"load": share, "images_per_s": self.rate, "start": text(now())})

    def one(self, kind, shape, share=None, rate=None):
        r = send(shape) | {"kind": kind, "shape": shape, "load": share, "rate": rate}
        with self.lock:
            self.results.append(r)
        return r

    def start(self, *args):
        """Send without waiting for the answer, even if earlier images are still in the queue."""
        t = threading.Thread(target=self.one, args=args)
        t.start()
        self.workers.append(t)

    def send_images(self):
        due = time.monotonic()
        while not self.stopping.wait(max(0, due - time.monotonic())):
            self.start("image", SMALL, self.share, self.rate)
            due += 1 / self.rate

    def send_probes(self):
        due = time.monotonic()
        while not self.stopping.wait(max(0, due - time.monotonic())):
            self.start("probe", PROBE)
            due += self.probe_every

    def __enter__(self):
        self.loops = [threading.Thread(target=self.send_probes), threading.Thread(target=self.send_images)]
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

    def lost_images(self, since):
        """Images that got an error or no answer."""
        return sum(r["kind"] == "image" and r["sent"] >= since and r["status"] != 200 for r in self.results)

    def save(self, run_id, deploy_id):
        for r in sorted(self.results, key=lambda r: r["sent"]):
            infer = r["infer_ms"]
            log("requests", run_id=run_id, deploy_id=deploy_id, t_sent=text(r["sent"]), kind=r["kind"],
                input_size="x".join(map(str, r["shape"])), load=r["load"], offered_rate=r["rate"], infer_ms=infer,
                latency_ms=r["latency_ms"], overhead_ms=infer and round(r["latency_ms"] - infer, 2),
                status=r["status"], version=r["version"])


def find_top_speed():
    """Time single images and probes while nothing else runs. The app works on one image at a time,
    so its top speed is 1 divided by the time for one image."""
    for _ in range(3):
        send(SMALL)                     # warm up, not counted
    image, probe = (statistics.median(send(shape)["latency_ms"] for _ in range(20)) for shape in (SMALL, PROBE))
    return {"quiet_ms": round(image, 1), "probe_ms": round(probe, 1), "top_per_s": round(1000 / image, 3)}
