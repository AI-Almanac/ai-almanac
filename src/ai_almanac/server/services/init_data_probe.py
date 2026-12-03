"""Lightweight CPU-only HTTP HEAD probe for upstream GFS / IFS init data availability."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import httpx

from ai_almanac.server.services.schedule_domain import parse_init_time

DEFAULT_PROBE_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of checking whether upstream operational init data is published."""

    available: bool
    init_source: str
    issue_date: date
    init_time: str
    url: str
    status_code: int | None = None
    error: str | None = None


def gfs_init_url(issue_date: date, init_time: str) -> str:
    """NOAA GFS 0.25-deg public S3 URL for the analysis step (f000)."""
    hh = parse_init_time(init_time)
    yyyymmdd = issue_date.strftime("%Y%m%d")
    return (
        f"https://noaa-gfs-bdp-pds.s3.amazonaws.com/"
        f"gfs.{yyyymmdd}/{hh}/atmos/gfs.t{hh}z.pgrb2.0p25.f000"
    )


def ifs_init_url(issue_date: date, init_time: str) -> str:
    """ECMWF IFS 0.25-deg open-data S3 URL for the analysis step (0h)."""
    hh = parse_init_time(init_time)
    yyyymmdd = issue_date.strftime("%Y%m%d")
    return (
        f"https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/"
        f"{yyyymmdd}/{hh}z/ifs/0p25/oper/{yyyymmdd}{hh}0000-0h-oper-fc.grib2"
    )


def init_data_url(init_source: str, issue_date: date, init_time: str) -> str:
    """Resolve the upstream public URL to probe for ``init_source``."""
    source = init_source.strip().lower()
    if source == "gfs":
        return gfs_init_url(issue_date, init_time)
    if source == "ifs":
        return ifs_init_url(issue_date, init_time)
    raise ValueError(f"Unsupported init_source for upstream probe: {init_source!r}")


ProbeCacheKey = tuple[str, date, str]


class InitDataProbe:
    """Async HTTP HEAD probe with optional per-tick deduplication cache."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS,
    ) -> None:
        self._client = client
        self._timeout = timeout_seconds

    async def check(
        self,
        init_source: str,
        issue_date: date,
        init_time: str,
        *,
        cache: dict[ProbeCacheKey, ProbeResult] | None = None,
    ) -> ProbeResult:
        source = init_source.strip().lower()
        hh = parse_init_time(init_time)
        key: ProbeCacheKey = (source, issue_date, hh)
        if cache is not None and key in cache:
            return cache[key]

        url = init_data_url(source, issue_date, hh)
        result = await self._head(source, issue_date, hh, url)
        if cache is not None:
            cache[key] = result
        return result

    async def _head(
        self, init_source: str, issue_date: date, init_time: str, url: str
    ) -> ProbeResult:
        try:
            if self._client is not None:
                response = await self._client.head(url, timeout=self._timeout)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.head(url)
            return ProbeResult(
                available=200 <= response.status_code < 300,
                init_source=init_source,
                issue_date=issue_date,
                init_time=init_time,
                url=url,
                status_code=response.status_code,
            )
        except httpx.HTTPError as exc:
            return ProbeResult(
                available=False,
                init_source=init_source,
                issue_date=issue_date,
                init_time=init_time,
                url=url,
                error=str(exc),
            )
