"""Cooperative stop points for a single isolated CLI worker."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import time

_stop: Path | None = None


class Cancelled(KeyboardInterrupt):
    pass


def watch(path):
    global _stop
    _stop = path


def checkpoint():
    if _stop is not None and _stop.is_file():
        raise Cancelled()


def container_run(argv, timeout, on_line=None):
    checkpoint()
    options = dict(text=True, encoding="utf-8", errors="replace")
    if _stop is None and on_line is None:
        return subprocess.run(argv, capture_output=True, timeout=timeout, **options)

    def read(stream):
        chunks = []
        while chunk := stream.readline(65536):
            if on_line is not None:
                on_line(chunk.rstrip("\n"))
            chunks.append(chunk)
        return "".join(chunks)

    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as child:
        with ThreadPoolExecutor(max_workers=2) as pool:
            stdout = pool.submit(read, child.stdout)
            stderr = pool.submit(child.stderr.read)
            try:
                while True:
                    try:
                        child.wait(timeout=max(0, min(0.5, deadline - time.monotonic())))
                        return subprocess.CompletedProcess(argv, child.returncode, stdout.result(), stderr.result())
                    except subprocess.TimeoutExpired:
                        checkpoint()
                        if time.monotonic() >= deadline:
                            raise
            except BaseException:
                child.kill()
                child.wait()
                raise
