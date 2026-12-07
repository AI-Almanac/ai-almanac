"""Large JSON answers sent compressed to clients that accept gzip."""

from __future__ import annotations

import gzip
import hashlib
import json
from typing import Any

from fastapi import Request, Response

# Reference data that changes with a geoBoundaries release, not between page loads.
_KEPT_FOR_A_DAY = "private, max-age=86400"
# Kept by the browser but checked with the server before each use.
_REVALIDATED = "private, no-cache"


def gzipped_json(value: Any) -> bytes:
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return gzip.compress(text.encode(), compresslevel=6)


def _accepts_gzip(request: Request) -> bool:
    # The same test Starlette's GZipMiddleware makes.
    return "gzip" in request.headers.get("accept-encoding", "")


def gzipped_json_response(body: bytes, request: Request) -> Response:
    """``body``, gzipped JSON, sent compressed to a client that accepts gzip and
    decompressed to one that does not."""
    headers = {"Cache-Control": _KEPT_FOR_A_DAY, "Vary": "Accept-Encoding"}
    if _accepts_gzip(request):
        headers["Content-Encoding"] = "gzip"
        return Response(body, media_type="application/json", headers=headers)
    return Response(gzip.decompress(body), media_type="application/json", headers=headers)


def weak_etag(body: bytes) -> str:
    return f'W/"{hashlib.blake2b(body, digest_size=16).hexdigest()}"'


def _matches(if_none_match: str, etag: str) -> bool:
    """RFC 9110's weak comparison of ``etag`` against an If-None-Match list."""
    tags = {tag.strip().removeprefix("W/") for tag in if_none_match.split(",")}
    return "*" in tags or etag.removeprefix("W/") in tags


def revalidated_json_response(body: bytes, request: Request) -> Response:
    """``body``, JSON that may change between requests, tagged so a client already
    holding the same bytes gets a 304, and compressed for one that accepts gzip."""
    etag = weak_etag(body)
    headers = {"Cache-Control": _REVALIDATED, "Vary": "Accept-Encoding", "ETag": etag}
    if _matches(request.headers.get("if-none-match", ""), etag):
        return Response(status_code=304, headers=headers)
    if _accepts_gzip(request):
        headers["Content-Encoding"] = "gzip"
        body = gzip.compress(body, compresslevel=6)
    return Response(body, media_type="application/json", headers=headers)
