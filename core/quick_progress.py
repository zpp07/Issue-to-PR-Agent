"""Local progress for long, synchronous verification steps."""
import threading
import time


class Progress:
    def __init__(self, summary, label, *, interval=10):
        self.summary = summary
        self.label = label
        self.interval = interval
        self.stop = threading.Event()
        self.lock = threading.Lock()

    def __enter__(self):
        self.start = time.monotonic()
        print(f"[进度] {self.label}", flush=True)
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)
        self.thread.start()
        return self

    def _heartbeat(self):
        while not self.stop.wait(self.interval):
            with self.lock:
                elapsed = time.monotonic() - self.start
                if elapsed >= self.interval:
                    print(f"  等待中 · {self.label} · 已用 {elapsed:.0f} 秒", flush=True)

    def _record(self):
        elapsed = time.monotonic() - self.start
        self.summary.setdefault("timings", []).append({"step": self.label, "seconds": round(elapsed, 3)})

    def __call__(self, label):
        with self.lock:
            self._record()
            self.start = time.monotonic()
            self.label = label
            print(f"[进度] {label}", flush=True)

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()
        self._record()
