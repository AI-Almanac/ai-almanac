# syntax=docker/dockerfile:1
FROM ghcr.io/prefix-dev/pixi:0.86.0-bookworm-slim AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates git build-essential libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 worker \
    && mkdir /app /opt/workloads && chown worker /app /opt/workloads
ENV AI_ALMANAC_ENV_ROOT=/opt/workloads AI_ALMANAC_DATA_DIR=/home/worker/data \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIXI_NO_PROGRESS=true \
    DEPLOYMENT_MODE=shared STORAGE_BACKEND=local OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
USER worker
WORKDIR /app
COPY --chown=worker pyproject.toml pixi.lock README.md ./
COPY --chown=worker packages ./packages
COPY --chown=worker src ./src
COPY --chown=worker modal/blending_app.py ./modal/
RUN --mount=type=cache,target=/home/worker/.cache,uid=10001 \
    mkdir -p web/build && pixi install --locked -e prod
# Expose the app to the scientific interpreters without putting the API's
# incompatible Python site-packages ahead of their own dependencies.
RUN cp -r /app/.pixi/envs/prod/lib/python*/site-packages/ai_almanac-*.dist-info /app/src/
ENV PYTHONPATH=/app/src:/app/packages/ai-almanac-tools/src
ENV PATH=/app/.pixi/envs/prod/bin:${PATH}
ENTRYPOINT ["pixi", "run", "--as-is", "-e", "prod", "--", "python", "-m", "ai_almanac.server.services.aws_worker"]

FROM runtime AS mirror
ENTRYPOINT ["pixi", "run", "--as-is", "-e", "prod", "--", "python", "-m", "ai_almanac.server.services.aws_mirror"]

FROM runtime AS cpu
RUN --mount=type=cache,target=/home/worker/.cache,uid=10001 \
    pixi add --feature prod --pypi 'dask>=2026.8,<2027' \
    && pixi install --locked -e prod && pixi run --as-is -e prod -- python -c 'import dask'
RUN --mount=type=cache,target=/home/worker/.cache,uid=10001 \
    pixi run --locked -e prod python -c 'from ai_almanac.envs.manager import ensure_env; ensure_env(include_forecast=False)'
# The scoring entrypoint also imports the forecast registry.
RUN --mount=type=cache,target=/home/worker/.cache,uid=10001 \
    pixi add --manifest-path /opt/workloads/blending-env/pixi.toml pydantic-settings \
    && pixi run --manifest-path /opt/workloads/benchmark-env/pixi.toml -- momp-run --help \
    && pixi run --manifest-path /opt/workloads/blending-env/pixi.toml -- \
       python -c 'import ai_almanac.envs.forecast_entrypoint as f; f._load_workflow()'
# Cache static map data outside BuildKit's ephemeral dependency cache.
RUN pixi run --as-is --manifest-path /opt/workloads/benchmark-env/pixi.toml -- python -c \
    'import regionmask; from cartopy.io import shapereader; regionmask.defined_regions.natural_earth_v5_0_0.land_110; [shapereader.natural_earth(res, kind, layer) for res in ("110m", "50m", "10m") for kind,layer in (("physical","coastline"), ("physical","land"), ("cultural","admin_0_boundary_lines_land"), ("cultural","admin_0_countries"))]'
CMD ["benchmark"]

FROM runtime AS gpu
ENV PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
# Build all incompatible AIFS environments without requiring a GPU on the builder.
RUN --mount=type=cache,target=/home/worker/.cache,uid=10001 \
    mkdir -p /opt/workloads/forecast-env \
    && cp src/ai_almanac/envs/forecast.pixi.toml /opt/workloads/forecast-env/pixi.toml \
    && export CONDA_OVERRIDE_CUDA=13.0 \
    && pixi add --manifest-path /opt/workloads/forecast-env/pixi.toml --pypi google-cloud-storage botocore \
    && for env in base aifs2 aifs2ens; do \
        pixi install --manifest-path /opt/workloads/forecast-env/pixi.toml -e "$env" || exit 1; \
    done
CMD ["rollout"]
