"""Failure handling without AWS credentials or a running emulator."""

import io
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from urllib3.exceptions import ProtocolError

from ai_almanac.server.services import aws_mirror
from tests.helpers.mirror import Source

KEY = "models/example/2025.nc"
URI = f"gs://data/{KEY}"


def _response(blob, body: bytes):
    return {
        "Metadata": {
            "gcs-bucket": "data",
            "gcs-generation": str(blob.generation),
            "gcs-crc32c": blob.crc32c,
        },
        "ContentLength": blob.size,
        "Body": io.BytesIO(body),
    }


@pytest.mark.parametrize(
    "uri",
    [
        "gs://data/blend-intermediates/file",
        "gs://data/latest-forecasts/file",
        "gs://data/models-other/secret",
        "gs://data/obs/../private",
        "gs://data/obs/",
        "gs://data-other/obs/file",
        "gs://other/models/file",
        "gs://data//obs/file",
        "s3://mirror/models/file",
        "s3://public-data/obs/file",
        "/local/models/file",
    ],
)
def test_signed_client_never_handles_unrelated_paths(uri, tmp_path):
    s3 = Mock()
    assert not aws_mirror.MirrorReader(Source(), s3, "mirror").download(uri, tmp_path / "out")
    s3.get_object.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "stale",
        "other_bucket",
        "corrupt",
        "missing_metadata",
        "access_denied",
        "interrupted",
        "truncated",
        "length",
    ],
)
def test_unsafe_or_unreadable_copy_is_replaced_with_the_gcs_bytes(case, tmp_path):
    source = Source()
    current = source.put(KEY, b"real")
    response = _response(current, b"fake")
    s3 = Mock()
    s3.get_object.return_value = response
    if case == "stale":
        response["Metadata"]["gcs-generation"] = "0"
    if case == "other_bucket":
        response["Metadata"]["gcs-bucket"] = "other"
    if case == "missing_metadata":
        del response["Metadata"]
    if case == "length":
        response["ContentLength"] = 1
    if case == "access_denied":
        s3.get_object.side_effect = ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
    if case == "truncated":
        response["Body"] = io.BytesIO(b"re")
    if case == "interrupted":
        stream = response["Body"]
        stream.read = Mock(side_effect=[b"pa", ProtocolError("disconnected")])
        response["Body"] = StreamingBody(stream, 4)
    destination = tmp_path / "out"
    assert aws_mirror.MirrorReader(source, s3, "mirror").download(URI, destination)
    assert destination.read_bytes() == b"real"
    assert source.downloads == [KEY]
    assert list(tmp_path.iterdir()) == [destination]


def test_source_replaced_during_an_s3_get_wins(tmp_path):
    source = Source()
    old = source.put(KEY, b"old")

    def get(**kwargs):
        source.put(KEY, b"new")
        return _response(old, b"old")

    s3 = Mock()
    s3.get_object.side_effect = get
    assert aws_mirror.MirrorReader(source, s3, "mirror").download(URI, tmp_path / "out")
    assert (tmp_path / "out").read_bytes() == b"new"


def test_deleted_source_cannot_be_resurrected_by_a_mirror_hit(tmp_path):
    source = Source()
    blob = source.put(KEY, b"old")
    s3 = Mock()
    s3.get_object.return_value = _response(blob, b"old")
    del source.objects[KEY]
    with pytest.raises(FileNotFoundError):
        aws_mirror.MirrorReader(source, s3, "mirror").download(URI, tmp_path / "out")
    s3.get_object.assert_not_called()


def test_corrupt_fallback_never_replaces_an_existing_file(tmp_path):
    source = Source()
    source.put(KEY, b"data").data = b"broken"
    s3 = Mock()
    s3.get_object.side_effect = ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
    target = tmp_path / "out"
    target.write_bytes(b"previous")
    with pytest.raises(OSError, match="checksum"):
        aws_mirror.MirrorReader(source, s3, "mirror").download(URI, target)
    assert target.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [target]


def test_failed_multipart_upload_aborts_and_does_not_prune(monkeypatch):
    source = Source()
    source.put(KEY, b"large").data = b"wrong"
    monkeypatch.setattr(aws_mirror, "_PART_BYTES", 2)
    s3 = Mock()
    s3.get_paginator.return_value.paginate.return_value = [
        {"Contents": [{"Key": "models/old", "ETag": "old"}]}
    ]
    s3.create_multipart_upload.return_value = {"UploadId": "pending"}
    s3.upload_part.return_value = {"ETag": "part"}
    with pytest.raises(OSError, match="checksum"):
        aws_mirror.sync(source, s3, "mirror")
    s3.abort_multipart_upload.assert_called_once_with(Bucket="mirror", Key=KEY, UploadId="pending")
    s3.complete_multipart_upload.assert_not_called()
    s3.delete_object.assert_not_called()


def test_paginated_list_does_not_remove_a_new_gcs_object_or_unrelated_keys():
    source = Source()
    source.put(KEY, b"new")
    source.list_blobs = Mock(return_value=[])
    s3 = Mock()
    s3.get_paginator.return_value.paginate.return_value = [
        {"Contents": [{"Key": KEY, "ETag": "new"}, {"Key": "other/path", "ETag": "skip"}]},
        {"Contents": [{"Key": "models/old", "ETag": "old"}]},
    ]
    aws_mirror.sync(source, s3, "mirror")
    s3.delete_object.assert_called_once_with(Bucket="mirror", Key="models/old", IfMatch="old")
