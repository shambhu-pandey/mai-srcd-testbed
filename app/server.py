"""A small web service around the stand-in model.

GET  /health   -> 200 when the service is ready for work
POST /predict  -> send an image, get a segmentation mask back

The image is sent as raw 16-bit numbers, and the header X-Shape gives its size,
for example "4,64,64,64" (4 MRI types, 64 x 64 x 64 points).

The environment variable FAULT switches on ONE planned failure (Scenario 5):
  crash        the service stops as soon as it starts           (F2)
  never-ready  /health always says "not ready"                  (F3)
  late-errors  /predict starts failing 60 seconds after start   (F5)
  slow         every answer takes 4 times as long               (F6)
"""
import os
import signal
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

VERSION = os.environ.get("APP_VERSION", "dev")
FAULT = os.environ.get("FAULT", "")
CROP = 64                               # the model only looks at the central 64 x 64 x 64 points
MAX_BYTES = 4 * 240 * 240 * 155 * 2     # one full-size scan
MAX_WAITING = 16                        # more waiting requests than this are refused
STARTED = time.monotonic()

ready = threading.Event()
one_at_a_time = threading.Lock()        # one model, so one image at a time
waiting = threading.Semaphore(MAX_WAITING)


def centre(n):
    size = min(n, CROP)
    first = (n - size) // 2
    return slice(first, first + size)


def predict(body, shape):
    """Cut out the centre, run the model on it, and put the result back in a full-size mask."""
    import model
    volume = np.frombuffer(body, dtype="<i2").reshape(shape)
    box = tuple(centre(n) for n in shape[1:])
    crop = volume[(slice(None),) + box].astype(np.float32)
    start = time.perf_counter()
    small_mask = model.segment(crop)
    if FAULT == "slow":
        time.sleep(3 * (time.perf_counter() - start))
    infer_ms = 1000 * (time.perf_counter() - start)
    mask = np.zeros(shape[1:], dtype=np.uint8)
    mask[box] = small_mask
    return mask.tobytes(), infer_ms


def read_shape(text):
    shape = tuple(int(n) for n in text.split(","))
    if len(shape) != 4 or shape[0] != 4 or any(n < 16 or n > 240 or (n < CROP and n % 8) for n in shape[1:]):
        raise ValueError("X-Shape must look like 4,64,64,64")
    return shape


class Handler(BaseHTTPRequestHandler):
    def answer(self, code, body=b"", **headers):
        self.send_response(code)
        self.send_header("X-Version", VERSION)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health":
            return self.answer(404)
        ok = ready.is_set() and FAULT != "never-ready"
        self.answer(200 if ok else 503, b"ok" if ok else b"not ready")

    def do_POST(self):
        if self.path != "/predict":
            return self.answer(404)
        try:
            shape = read_shape(self.headers.get("X-Shape", ""))
            size = int(self.headers.get("Content-Length", 0))
            if size > MAX_BYTES or size != 2 * int(np.prod(shape)):
                raise ValueError("wrong number of bytes for this X-Shape")
        except ValueError as problem:
            self.close_connection = True
            return self.answer(400, str(problem).encode())
        body = self.rfile.read(size)
        if FAULT == "late-errors" and time.monotonic() - STARTED > 60:
            return self.answer(500, b"planned fault F5")
        if not waiting.acquire(blocking=False):
            return self.answer(503, b"too many requests waiting")
        try:
            with one_at_a_time:
                mask, infer_ms = predict(body, shape)
        finally:
            waiting.release()
        self.answer(200, mask, X_Infer_Ms=f"{infer_ms:.2f}")

    def log_message(self, *args):
        pass                            # the run script keeps the log, so the service stays quiet


def main():
    if FAULT == "crash":
        sys.exit("planned fault F2: the service stops at start")
    server = ThreadingHTTPServer(("0.0.0.0", 8000), Handler)
    server.daemon_threads = False       # finish the requests in progress before stopping
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    threading.Thread(target=server.serve_forever).start()
    try:
        import model
        model.load()
        model.segment(np.zeros((4, 32, 32, 32), dtype=np.float32))   # one practice run, so the first user is not slow
    except Exception:
        traceback.print_exc()
        os._exit(1)                     # stop completely, so that Kubernetes sees the problem
    ready.set()


if __name__ == "__main__":
    main()
