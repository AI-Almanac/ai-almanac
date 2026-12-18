"""Offline one-job and pilot-month cost model. See docs/aws-job-costs.md for sources."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass

# USD, US East (N. Virginia), Linux on demand. Prices checked 2026-12-16.
GPU_EC2 = {
    "g6e.2xlarge": 2.24208,
    "g6e.4xlarge": 3.00424,
    "g7e.2xlarge": 3.36312,
    "g7e.4xlarge": 3.99816,
    "p5.4xlarge": 6.88,
}
CPU_EC2 = {"r6a.4xlarge": 0.9072, "r6i.4xlarge": 1.008, "r7i.4xlarge": 1.0584}
GCS_OUT = 0.12
AWS_OUT = 0.09
MODAL_OUT = 0.04


def host_hour(instance: float, disk_gib: int) -> float:
    return instance + disk_gib * 0.08 / 720 + 0.005


def modal(minutes: float, cores: float, gib: float, gpu_sec: float = 0) -> float:
    return minutes * 60 * (0.0000131 * cores + 0.00000222 * gib + gpu_sec)


@dataclass(frozen=True)
class Job:
    name: str
    monthly_runs: int
    read_gib: float
    write_gib: float
    aws_cpu_min: float
    modal_cpu_usd: float
    modal_extra_read_gib: float = 0
    gpu_min: float = 0
    chunks: int = 0
    a100_80_required: bool = False


def blend(name, runs, archives, weekly, daily, table, output):
    # Only the separate Modal day-level container downloads the published table.
    return Job(
        name,
        runs,
        archives,
        output,
        weekly + daily,
        modal(weekly, 4, 32) + modal(daily, 8, 32),
        table if daily else 0,
    )


def forecast(
    name, runs, trajectories, publication, assembly, score, gpu, chunks, wall, *, high_memory=False
):
    # Assembly reads all dates, including the ones just written by the GPU.
    read = trajectories + (0.4111 if score else 0)
    write = publication + (trajectories if gpu else 0)
    # The top-level call waits through publication. A second call waits for GPU work.
    cpu = modal(assembly, 1, 4) + modal(score, 4, 32) + modal(2 * wall + assembly + score, 0.25, 1)
    return Job(
        name,
        runs,
        read,
        write,
        assembly + score,
        cpu,
        gpu_min=gpu,
        chunks=chunks,
        a100_80_required=high_memory,
    )


def scenarios() -> tuple[Job, ...]:
    obs, aifs, graphcast, ensemble = 0.4111, 1.4508, 1.5472, 40.2686
    pair = obs + aifs + graphcast
    season = 5.0404 + 5.3603
    return (
        Job("AIFS2 benchmark", 4, obs + aifs, 0.011, 30, modal(30, 6, 16)),
        Job("Ensemble benchmark", 1, obs + ensemble, 0.011, 220, modal(220, 6, 16)),
        blend("Weekly blend", 2, pair, 22, 0, 10.33, 10.33),
        blend("Weekly + daily blend", 1, pair, 22, 326, 10.33, 14.81),
        blend("Blend with ensemble", 1, pair + ensemble, 67, 412, 14.95, 20.02),
        forecast("Three-model update", 20, 0.130, 0.145, 5, 0, 15, 3, 6),
        forecast("AIFS ENS v1 date", 2, 0.12, 0.01, 2, 0, 90, 1, 90, high_memory=True),
        forecast("Cold season", 1, season, 0.34, 6, 4, 88 * 12, 22, 48),
        forecast("Cached season", 8, season, 0.34, 6, 4, 0, 0, 0),
    )


@dataclass(frozen=True)
class Assumptions:
    gpu: str = "g6e.2xlarge"
    cpu: str = "r7i.4xlarge"
    gpu_speed: float = 1
    cpu_time: float = 1
    gpu_start: float = 10
    cpu_start: float = 5
    chunk_extra: float = 2
    gcs_rate: float = GCS_OUT
    aws_rate: float = AWS_OUT
    modal_rate: float = MODAL_OUT


@dataclass(frozen=True)
class Cost:
    aws_compute: float
    aws_return: float
    aws_google: float
    modal_compute_80: float
    modal_compute_sized: float
    modal_return: float
    modal_google: float

    def totals(self) -> dict[str, float]:
        network = self.modal_return + self.modal_google
        return {
            "modal_80": self.modal_compute_80 + network,
            "modal_sized": self.modal_compute_sized + network,
            "aws": self.aws_compute + self.aws_return + self.aws_google,
            "aws_fully_credited": self.aws_google,
        }


def estimate(job: Job, a: Assumptions) -> Cost:
    cpu_min = job.aws_cpu_min * a.cpu_time + a.cpu_start
    gpu_min = (
        job.gpu_min / a.gpu_speed + a.gpu_start + a.chunk_extra * job.chunks if job.gpu_min else 0
    )
    compute = (
        cpu_min * host_hour(CPU_EC2[a.cpu], 300) + gpu_min * host_hour(GPU_EC2[a.gpu], 500)
    ) / 60
    return Cost(
        compute,
        job.write_gib * a.aws_rate,
        job.read_gib * a.gcs_rate,
        job.modal_cpu_usd + modal(job.gpu_min, 8, 32, 0.000747),
        job.modal_cpu_usd
        + modal(job.gpu_min, 8, 32, 0.000747 if job.a100_80_required else 0.000608),
        job.write_gib * a.modal_rate,
        (job.read_gib + job.modal_extra_read_gib) * a.gcs_rate,
    )


def pilot_month(jobs: tuple[Job, ...], a: Assumptions) -> Cost:
    costs = [(job.monthly_runs, asdict(estimate(job, a))) for job in jobs]
    return Cost(**{k: math.fsum(n * c[k] for n, c in costs) for k in Cost.__annotations__})


def main() -> None:
    defaults = Assumptions()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu", choices=GPU_EC2, default=defaults.gpu)
    parser.add_argument("--cpu", choices=CPU_EC2, default=defaults.cpu)
    parser.add_argument(
        "--json", action="store_true", help="Include every input and cost component"
    )
    for option, help_text in {
        "gpu_speed": "GPU throughput relative to A100 (2 halves inference time)",
        "cpu_time": "Multiplier on AWS CPU task duration",
        "gpu_start": "EC2 launch, image pull and idle minutes per GPU job",
        "cpu_start": "EC2 launch, image pull and idle minutes per CPU job",
        "chunk_extra": "Extra GPU minutes per task, e.g. downloading weights",
        "gcs_rate": "USD/GiB read by either provider",
        "aws_rate": "USD/GiB returned by AWS",
        "modal_rate": "USD/GiB returned by Modal",
    }.items():
        parser.add_argument(
            "--" + option.replace("_", "-"),
            type=float,
            default=getattr(defaults, option),
            help=help_text,
        )
    args = vars(parser.parse_args())
    detail = args.pop("json")
    for name, value in args.items():
        if isinstance(value, (float, int)) and (
            not math.isfinite(value)
            or value < 0
            or (name in {"cpu_time", "gpu_speed"} and value == 0)
        ):
            parser.error(f"Invalid value for {name}")
    assumptions = Assumptions(**args)
    jobs = scenarios()
    month = pilot_month(jobs, assumptions)
    rows = {job.name: estimate(job, assumptions) for job in jobs}
    rows["Pilot month"] = month
    if detail:
        print(
            json.dumps(
                {
                    "assumptions": asdict(assumptions),
                    "jobs": [asdict(j) for j in jobs],
                    "costs": {name: asdict(cost) | cost.totals() for name, cost in rows.items()},
                },
                indent=2,
            )
        )
        return
    print(f"{'USD':<22} {'Modal 80':>10} {'Modal sized':>12} {'AWS':>9} {'AWS credited':>13}")
    for name, cost in rows.items():
        totals = cost.totals()
        print(
            f"{name:<22} {totals['modal_80']:>10.2f} {totals['modal_sized']:>12.2f} "
            f"{totals['aws']:>9.2f} {totals['aws_fully_credited']:>13.2f}"
        )


if __name__ == "__main__":
    main()
