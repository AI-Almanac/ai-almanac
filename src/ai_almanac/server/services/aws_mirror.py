"""One-way cache of the platform's shared data. GCS owns names and generations."""

from __future__ import annotations

import base64
import json
import os
import tempfile
from collections import Counter
from contextlib import closing, suppress
from pathlib import Path
from threading import Lock

import google_crc32c
from botocore.exceptions import BotoCoreError, ClientError

PREFIXES = ("models/", "obs/", "season-forecasts/")
_PART_BYTES = 32 * 1024**2


def _eligible(key: str) -> bool:
    return key.startswith(PREFIXES) and not any(p in ("", ".", "..") for p in key.split("/"))


def _metadata(blob) -> dict[str, str]:
    if blob.generation is None or not blob.crc32c or blob.size is None:
        raise ValueError("Missing GCS object generation, size or checksum")
    return {
        "gcs-bucket": blob.bucket.name,
        "gcs-generation": str(blob.generation),
        "gcs-crc32c": blob.crc32c,
    }


def _matches(blob, response: dict) -> bool:
    return response.get("ContentLength") == blob.size and response.get("Metadata") == _metadata(
        blob
    )


def _crc32c(checksum) -> str:
    return base64.b64encode(checksum.digest()).decode("ascii")


def _verified_copy(body, path: Path, blob) -> bool:
    checksum = google_crc32c.Checksum()
    with path.open("wb") as target:
        while chunk := body.read(1024**2):
            checksum.update(chunk)
            target.write(chunk)
        return target.tell() == blob.size and _crc32c(checksum) == blob.crc32c


class MirrorReader:
    """The signed S3 client is never used for user-supplied s3:// URLs."""

    def __init__(self, source, s3, bucket: str):
        self.source = source
        self.s3 = s3
        self.bucket = bucket
        self._lock = Lock()
        self.counts = Counter()

    def _try_s3(self, blob, path: Path) -> str:
        try:
            response = self.s3.get_object(Bucket=self.bucket, Key=blob.name)
            # StreamingBody.__enter__ returns the raw HTTP stream, bypassing SDK errors.
            with closing(response["Body"]) as body:
                if not _matches(blob, response):
                    return "stale"
                return "hit" if _verified_copy(body, path, blob) else "corrupt"
        except ClientError as exc:
            code = exc.response["Error"]["Code"]
            return "missing" if code in ("NoSuchKey", "404", "NotFound") else "s3_error"
        except BotoCoreError:
            return "s3_error"

    def _current(self, key: str):
        blob = self.source.get_blob(key)
        if blob is None:
            raise FileNotFoundError("The source object is no longer available in GCS")
        return blob

    def download(self, uri: str, destination: Path) -> bool:
        """Return False for unrelated inputs so the original reader handles them."""
        root = f"gs://{self.source.name}/"
        if not uri.startswith(root) or not _eligible(key := uri[len(root) :]):
            return False

        blob = self._current(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
            partial = Path(scratch) / "download"
            result = self._try_s3(blob, partial)
            # A long GET may have overlapped a replacement or deletion in GCS.
            latest = self._current(key)
            if latest.generation != blob.generation:
                result = "stale"
            if result != "hit":
                with latest.open(
                    "rb", raw_download=True, if_generation_match=latest.generation
                ) as body:
                    if not _verified_copy(body, partial, latest):
                        raise OSError("GCS input failed checksum verification")
            partial.replace(destination)
        with self._lock:
            self.counts[result] += 1
            self.counts["s3_bytes" if result == "hit" else "gcs_bytes"] += latest.size
        return True


def _chunks(blob):
    """Pin every range to the generation observed during listing."""
    if blob.size > 10_000 * _PART_BYTES:
        raise ValueError("Input exceeds the mirror's multipart transfer limit")
    generation = blob.generation
    for start in range(0, blob.size, _PART_BYTES):
        yield blob.download_as_bytes(
            start=start,
            end=min(blob.size, start + _PART_BYTES) - 1,
            if_generation_match=generation,
            raw_download=True,
            checksum=None,
        )


def _upload(s3, bucket: str, blob) -> None:
    target = {"Bucket": bucket, "Key": blob.name}
    metadata = _metadata(blob)
    checksum = google_crc32c.Checksum()
    if blob.size <= _PART_BYTES:
        data = next(_chunks(blob), b"")
        checksum.update(data)
        if len(data) != blob.size or _crc32c(checksum) != metadata["gcs-crc32c"]:
            raise OSError("GCS input failed checksum verification")
        s3.put_object(**target, Metadata=metadata, Body=data, ChecksumCRC32C=metadata["gcs-crc32c"])
        return

    upload = s3.create_multipart_upload(
        **target, Metadata=metadata, ChecksumAlgorithm="CRC32C", ChecksumType="FULL_OBJECT"
    )
    target["UploadId"] = upload["UploadId"]
    parts = []
    size = 0
    try:
        for number, data in enumerate(_chunks(blob), start=1):
            checksum.update(data)
            size += len(data)
            crc = _crc32c(google_crc32c.Checksum(data))
            part = s3.upload_part(**target, PartNumber=number, Body=data, ChecksumCRC32C=crc)
            parts.append({"PartNumber": number, "ETag": part["ETag"], "ChecksumCRC32C": crc})
        if size != blob.size or _crc32c(checksum) != metadata["gcs-crc32c"]:
            raise OSError("GCS input failed checksum verification")
        s3.complete_multipart_upload(
            **target,
            MultipartUpload={"Parts": parts},
            ChecksumType="FULL_OBJECT",
            ChecksumCRC32C=metadata["gcs-crc32c"],
            MpuObjectSize=size,
        )
    except Exception:
        with suppress(BotoCoreError, ClientError):
            s3.abort_multipart_upload(**target)
        raise


def sync(source, s3, bucket: str) -> Counter:
    """Reconcile each selected prefix, leaving all other objects untouched."""
    counts = Counter()
    pages = s3.get_paginator("list_objects_v2")
    for prefix in PREFIXES:
        remaining = {
            item["Key"]: item["ETag"]
            for page in pages.paginate(Bucket=bucket, Prefix=prefix)
            for item in page.get("Contents", [])
            if _eligible(item["Key"]) and item["Key"].startswith(prefix)
        }
        for blob in source.list_blobs(prefix=prefix):
            if not blob.name.startswith(prefix) or not _eligible(blob.name):
                continue
            if remaining.pop(blob.name, None) is not None:
                head = s3.head_object(Bucket=bucket, Key=blob.name, ChecksumMode="ENABLED")
                if _matches(blob, head) and head.get("ChecksumCRC32C") == blob.crc32c:
                    counts["unchanged"] += 1
                    continue
            _upload(s3, bucket, blob)
            counts["copied"] += 1
            counts["copied_bytes"] += blob.size
        # Never prune on a failed listing or on the strength of a single list snapshot.
        for key, etag in remaining.items():
            if source.get_blob(key) is None:
                s3.delete_object(Bucket=bucket, Key=key, IfMatch=etag)
                counts["removed"] += 1
    return counts


if __name__ == "__main__":
    import botocore.session

    from ai_almanac.server.services.aws_identity import worker_storage_client

    source = worker_storage_client().bucket(os.environ["GCS_DATA_BUCKET"])
    s3 = botocore.session.get_session().create_client("s3", region_name=os.environ["AWS_REGION"])
    result = sync(source, s3, os.environ["ALMANAC_MIRROR_BUCKET"])
    print(json.dumps({"mirror_sync": result}), flush=True)
