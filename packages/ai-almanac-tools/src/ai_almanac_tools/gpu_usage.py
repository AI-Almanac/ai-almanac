"""Measure the single GPU assigned to a forecast across Torch, JAX and ONNX."""

from __future__ import annotations

import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event


def _sample_peak(stop: Event) -> str:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return "gpu_sample=unavailable"
    peak = 0
    while True:
        try:
            result = subprocess.run(
                [
                    executable,
                    "--query-gpu=name,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=3,
            )
            name, used, total = result.stdout.strip().split(", ")
            peak = max(peak, int(used))
            capacity = int(total)
        except (OSError, ValueError, subprocess.SubprocessError):
            return "gpu_sample=unavailable"
        if stop.wait(2):
            return f"gpu={name!r} sampled_peak_mib={peak} capacity_mib={capacity}"


@contextmanager
def measure_rollout(model: str, lead_days: int, dates: int):
    """Include weight loading and trajectory writes. Sampling can miss short spikes."""
    stop = Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        sampling = pool.submit(_sample_peak, stop)
        start = time.monotonic()
        success = False
        try:
            yield
            success = True
        finally:
            elapsed = time.monotonic() - start
            stop.set()
            print(
                f"==> Forecast GPU usage model={model} lead_days={lead_days} dates={dates} "
                f"elapsed_s={elapsed:.1f} success={success} {sampling.result()}",
                flush=True,
            )
