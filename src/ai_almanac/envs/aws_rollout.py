"""One Batch task's share of GPU inference, in its model's isolated environment."""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import date
from pathlib import Path

from ai_almanac_tools.gpu_usage import measure_rollout

from ai_almanac.server.services import forecast_pipeline as pipeline
from ai_almanac.server.services.aws_identity import worker_storage_client
from ai_almanac.settings import get_packaged_forecast_models


def run(plan: pipeline.SeasonPlan, work: dict, store: str) -> None:
    pipeline.refuse_init_sources_the_registry_rules_out(plan, get_packaged_forecast_models())
    model_run = plan.run(work["member"])
    key = plan.key(model_run)
    requested = [date.fromisoformat(d) for d in work["issue_dates"]]
    if not set(requested).issubset(plan.dates_by_key()[key]):
        raise ValueError("Dates outside the forecast plan")
    missing = pipeline.unstored_issue_dates(store, key, requested)
    if not missing:
        print("==> All requested dates are now stored")
        return
    with (
        tempfile.TemporaryDirectory() as tmp,
        measure_rollout(key.model_id, key.lead_day, len(missing)),
    ):
        pipeline.roll_out_issue_dates(model_run, key, missing, Path(tmp), store)


if __name__ == "__main__":
    pipeline.use_gcs_client(worker_storage_client())
    plan_file, work_file, store = sys.argv[1:]
    run(
        pipeline.SeasonPlan.parse(json.loads(Path(plan_file).read_text())),
        json.loads(Path(work_file).read_text()),
        store,
    )
