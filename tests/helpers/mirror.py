"""An in-memory GCS source. S3 requests go to the separate AWS Emulator."""

import base64
import io
from itertools import count

import google_crc32c


class Blob:
    def __init__(self, bucket, key: str, data: bytes, generation: int):
        self.bucket = bucket
        self.name = key
        self.data = data
        self.generation = generation
        self.size = len(data)
        self.crc32c = base64.b64encode(google_crc32c.Checksum(data).digest()).decode()

    def download_as_bytes(self, *, start, end, if_generation_match, raw_download, checksum):
        assert raw_download and checksum is None and if_generation_match == self.generation
        return self.data[start : end + 1]

    def open(self, mode, *, if_generation_match, raw_download):
        assert mode == "rb" and raw_download and if_generation_match == self.generation
        self.bucket.downloads.append(self.name)
        return io.BytesIO(self.data)


class Source:
    name = "data"

    def __init__(self):
        self.generations = count(1)
        self.objects = {}
        self.downloads = []

    def put(self, key: str, data: bytes) -> Blob:
        blob = Blob(self, key, data, next(self.generations))
        self.objects[key] = blob
        return blob

    def get_blob(self, key):
        return self.objects.get(key)

    def list_blobs(self, *, prefix):
        return [blob for name, blob in self.objects.items() if name.startswith(prefix)]
