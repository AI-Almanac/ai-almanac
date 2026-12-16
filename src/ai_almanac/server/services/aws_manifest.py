"""Versioned, immutable input shared by the API and the separately deployed workers."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
from uuid import UUID

from pydantic import BaseModel, Field

from ai_almanac.server.services import forecast_pipeline as pipeline
from ai_almanac.server.services.data_paths import CloudPath, parse_file_pattern

PUBLICATION_MARKER = "work/batch-complete"


def _cloud_input(uri: object, outputs_bucket: str) -> None:
    try:
        if not isinstance(uri, str):
            raise ValueError
        path = CloudPath.parse(uri)
        if path.uri != uri.rstrip("/") or path.bucket == outputs_bucket:
            raise ValueError
    except ValueError:
        raise ValueError("Remote runs need cloud data sources in gs:// or s3:// folders.") from None


def _blend_inputs(config: dict, outputs_bucket: str) -> None:
    _cloud_input(config.get("obs_dir"), outputs_bucket)
    parse_file_pattern(config.get("obs_file_pattern") or "*.nc")
    files = config.get("model_files")
    if (
        not isinstance(files, dict)
        or not files
        or set(files) != set(config.get("model_names") or [])
    ):
        raise ValueError("Every blend member needs a forecast archive.")
    for uris in files.values():
        if not isinstance(uris, list) or not uris:
            raise ValueError("Every blend member needs forecast files.")
        for uri in uris:
            _cloud_input(uri, outputs_bucket)


def check_inputs(config: dict, outputs_bucket: str, data_bucket: str) -> None:
    """Refuse local paths, including nested references in saved blends and benchmarks."""
    kind = config.get("job_type", "benchmark")
    if "env" in config:
        raise ValueError("Remote jobs cannot supply environment variables.")
    if kind == "forecast":
        if config.get("gcs_cache_bucket") != data_bucket or not data_bucket:
            raise ValueError("The forecast needs the shared trajectory store.")
        pipeline.SeasonPlan.parse(config.get("season_plan"))
        blend = config.get("blend_config_snapshot")
        if blend is not None:
            _blend_inputs(blend, outputs_bucket)
            expected = f"gs://{outputs_bucket}/{UUID(str(config.get('blend_id')))}/output"
            if blend.get("blend_output_uri") != expected:
                raise ValueError("The trained blend is unavailable in this deployment.")
        elif config.get("blend_id"):
            raise ValueError("The trained blend is missing its settings.")
    elif kind == "blend":
        _blend_inputs(config, outputs_bucket)
    elif kind == "benchmark":
        from ai_almanac.server.services.romp import model_file_pattern, obs_file_pattern

        dataset = config.get("dataset_config") or {}
        if dataset.get("provider") == "era5_arco":
            from ai_almanac_tools.sources import era5_arco

            if dataset.get("arco_url", era5_arco.URL) != era5_arco.URL:
                raise ValueError("Remote runs require the public ERA5 archive.")
        else:
            _cloud_input(config.get("obs_dir"), outputs_bucket)
        _cloud_input(config.get("model_dir"), outputs_bucket)
        parse_file_pattern(obs_file_pattern(config))
        parse_file_pattern(model_file_pattern(config))
        params = config.get("romp_params") or {}
        for ref in (
            params.get("ref_model_dir"),
            config.get("ref_model_dir"),
            params.get("nc_mask"),
            params.get("thresh_file"),
        ):
            if ref:
                _cloud_input(ref, outputs_bucket)
        if pattern := (config.get("ref_model_config") or {}).get("file_pattern"):
            parse_file_pattern(pattern)
    else:
        raise ValueError("Unsupported job type.")


class Rollout(BaseModel):
    member: str
    issue_dates: list[date] = Field(min_length=1)


class Manifest(BaseModel):
    version: int = Field(ge=1, le=1)
    job_id: UUID
    config: dict
    rollouts: list[Rollout] = Field(max_length=10000)

    @classmethod
    def prepare(cls, job_id: str, config: dict) -> Manifest:
        chunks = []
        if config.get("job_type") == "forecast":
            plan = pipeline.SeasonPlan.parse(config["season_plan"])
            store = trajectory_store(config)
            missing = {
                key: pipeline.unstored_issue_dates(store, key, list(dates))
                for key, dates in plan.dates_by_key().items()
            }
            chunks = pipeline.chunk_rollouts(plan, missing, pipeline.DATES_PER_ROLLOUT)
        return cls(
            version=1,
            job_id=UUID(job_id),
            config=config,
            rollouts=[Rollout(member=c.member, issue_dates=list(c.issue_dates)) for c in chunks],
        )


def trajectory_store(config: dict) -> str:
    return f"gs://{config['gcs_cache_bucket']}/season-forecasts"


def manifest_key(job_id: str) -> str:
    return f"requests/{UUID(job_id)}.json"


def load_manifest(s3, bucket: str, job_id: str, digest: str) -> Manifest:
    response = s3.get_object(Bucket=bucket, Key=manifest_key(job_id))
    with response["Body"] as body:
        data = body.read()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Job manifest checksum mismatch")
    manifest = Manifest.model_validate_json(data)
    if manifest.job_id != UUID(job_id):
        raise ValueError("Job manifest identity mismatch")
    return manifest
