"""Short-lived identities across the Cloud Run / Batch boundary."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from threading import Lock
from typing import Any

import botocore.session
from botocore import UNSIGNED
from botocore.config import Config

_TIMEOUTS = Config(connect_timeout=5, read_timeout=15, retries={"total_max_attempts": 3})


@dataclass(frozen=True)
class Clients:
    batch: Any
    s3: Any


class CloudRunIdentity:
    """Exchange the backend's audience-bound Google ID token for a scoped AWS session."""

    def __init__(self, region: str, role: str):
        self.region = region
        self.role = role
        self._lock = Lock()
        self._expires = datetime.min.replace(tzinfo=UTC)
        self._clients: Clients | None = None

    def clients(self) -> Clients:
        with self._lock:
            if self._clients is None or self._expires <= datetime.now(UTC) + timedelta(minutes=5):
                self._clients, self._expires = self._exchange()
            return self._clients

    def _exchange(self) -> tuple[Clients, datetime]:
        from google.auth.transport.requests import Request
        from google.oauth2.id_token import fetch_id_token

        session = botocore.session.get_session()
        sts = session.create_client(
            "sts",
            region_name=self.region,
            config=_TIMEOUTS.merge(Config(signature_version=UNSIGNED)),
        )
        credentials = sts.assume_role_with_web_identity(
            RoleArn=self.role,
            RoleSessionName="almanac-backend",
            WebIdentityToken=fetch_id_token(Request(), self.role),
        )["Credentials"]
        session.set_credentials(
            credentials["AccessKeyId"], credentials["SecretAccessKey"], credentials["SessionToken"]
        )
        # SubmitJob has no client token. Never repeat a possibly accepted submission.
        once = _TIMEOUTS.merge(Config(retries={"total_max_attempts": 1}))
        return Clients(
            batch=session.create_client("batch", region_name=self.region, config=once),
            s3=session.create_client("s3", region_name=self.region, config=_TIMEOUTS),
        ), credentials["Expiration"]


class _TaskIdentity:
    """Use the rotating ECS task role, never the EC2 host's instance profile."""

    def __init__(self):
        from botocore.credentials import ContainerProvider

        self.credentials = ContainerProvider().load()
        if self.credentials is None:
            raise RuntimeError("A Batch task role is required")

    def get_aws_region(self, context, request):
        return os.environ["AWS_REGION"]

    def get_aws_security_credentials(self, context, request):
        from google.auth.aws import AwsSecurityCredentials

        frozen = self.credentials.get_frozen_credentials()
        return AwsSecurityCredentials(frozen.access_key, frozen.secret_key, frozen.token)


@cache
def google_credentials():
    from google.auth.aws import Credentials

    return Credentials(
        audience=os.environ["ALMANAC_GOOGLE_AUDIENCE"],
        subject_token_type="urn:ietf:params:aws:token-type:aws4_request",
        aws_security_credentials_supplier=_TaskIdentity(),
        scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )


def worker_storage_client():
    from google.cloud import storage

    return storage.Client(
        project=os.environ["GOOGLE_CLOUD_PROJECT"], credentials=google_credentials()
    )
