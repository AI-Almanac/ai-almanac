"""Tests for the setup API (gate middleware, bootstrap token, state/llm/prepare/finish)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import ai_almanac.server.services.setup as setup_svc
from ai_almanac.server.app import app
from ai_almanac.settings import reload_settings, settings


@pytest.fixture(autouse=True)
def _isolated(isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("SETUP_COMPLETE", raising=False)
    reload_settings()
    monkeypatch.setattr(settings, "setup_complete", False)
    monkeypatch.setattr(settings, "deployment_mode", "personal")
    # Reset the prepare singleton so tests don't bleed state
    setup_svc.prepare_task.__init__()
    yield
    monkeypatch.undo()
    reload_settings()


@pytest.fixture()
def token() -> str:
    """Bootstrap token written to the setup_token file."""
    return setup_svc.get_or_create_bootstrap_token()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def authed(token: str) -> dict[str, str]:
    return {"x-setup-token": token}


# ---------------------------------------------------------------------------
# Gate middleware
# ---------------------------------------------------------------------------


def test_gated_api_returns_403_with_code(client: TestClient, token: str) -> None:
    resp = client.get("/api/regions", headers={"accept": "application/json"})
    assert resp.status_code == 403
    assert resp.json()["code"] == "setup_required"


@pytest.mark.parametrize(
    ("path", "statuses", "snippets"),
    [
        ("/health", (200,), ()),
        ("/ready", (200, 503), ()),
        ("/config.js", (200,), ("setupRequired", "true")),
    ],
    ids=["health", "ready", "config-js"],
)
def test_unprotected_endpoints_pass_gate(
    client: TestClient, path: str, statuses: tuple[int, ...], snippets: tuple[str, ...]
) -> None:
    resp = client.get(path)
    assert resp.status_code in statuses
    for snippet in snippets:
        assert snippet in resp.text


def test_document_nav_redirects_to_setup(client: TestClient) -> None:
    resp = client.get(
        "/blends",
        headers={"sec-fetch-dest": "document", "accept": "text/html"},
        follow_redirects=False,
    )
    assert resp.status_code == 307
    assert resp.headers["location"] == "/setup"


def test_gate_lifts_after_finish(client: TestClient, authed: dict, isolated_data_dir: Path) -> None:
    # Finish setup
    resp = client.post("/api/setup/finish", headers=authed)
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    # Token file should be removed and setup_complete persisted
    assert not (isolated_data_dir / "setup_token").exists()
    reload_settings()
    assert settings.setup_complete is True
    # Gate is lifted; /api/setup/state should now 404
    resp2 = client.get("/api/setup/state", headers=authed)
    assert resp2.status_code == 404


# ---------------------------------------------------------------------------
# Bootstrap token auth
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("header_kind", "expected_status"),
    [("missing", 401), ("wrong", 401), ("correct", 200)],
)
def test_bootstrap_token_auth(
    client: TestClient, authed: dict, header_kind: str, expected_status: int
) -> None:
    headers = (
        {}
        if header_kind == "missing"
        else {"x-setup-token": "wrong-token"}
        if header_kind == "wrong"
        else authed
    )
    resp = client.get("/api/setup/state", headers=headers)
    assert resp.status_code == expected_status


# ---------------------------------------------------------------------------
# GET /api/setup/state
# ---------------------------------------------------------------------------


def test_state_shape(client: TestClient, authed: dict) -> None:
    resp = client.get("/api/setup/state", headers=authed)
    assert resp.status_code == 200
    body = resp.json()
    assert "platform" in body
    assert "platform" in body["platform"]
    assert "data_dir" in body
    assert "envs" in body
    assert set(body["envs"].keys()) >= {"benchmark", "blending", "forecast"}
    assert "prepare" in body
    assert body["prepare"]["status"] == "idle"
    models = {m["id"]: m for m in body["local_models"]}
    assert models["nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-NVFP4"]["verified"] is True
    assert all(isinstance(m["downloaded"], bool) for m in models.values())


# ---------------------------------------------------------------------------
# POST /api/setup/llm
# ---------------------------------------------------------------------------


def _mock_openai_success():
    model_mock = MagicMock()
    model_mock.id = "gpt-4"
    models_resp = MagicMock()
    models_resp.data = [model_mock]

    client = AsyncMock()
    client.models.list = AsyncMock(return_value=models_resp)
    client.chat.completions.create = AsyncMock(return_value=MagicMock())
    return client


def _mock_openai_failure():
    client = AsyncMock()
    client.models.list = AsyncMock(side_effect=Exception("connection refused"))
    return client


def test_llm_test_only_returns_result_without_saving(
    client: TestClient, authed: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_client = _mock_openai_success()
    with patch("openai.AsyncOpenAI", return_value=mock_client):
        resp = client.post(
            "/api/setup/llm",
            headers=authed,
            json={"base_url": "http://localhost:11434/v1", "model": "llama3", "test_only": True},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["models_ok"] is True
    assert body["ok"] is True
    # test_only=True: settings not saved
    assert settings.llm_base_url != "http://localhost:11434/v1"


def test_llm_save_on_success(
    client: TestClient, authed: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Unset LLM_BASE_URL env var so the overlay value wins after reload
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    mock_client = _mock_openai_success()
    with patch("openai.AsyncOpenAI", return_value=mock_client):
        resp = client.post(
            "/api/setup/llm",
            headers=authed,
            json={"base_url": "http://localhost:11434/v1", "model": "llama3", "test_only": False},
        )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    # After save, reload to see new settings (env var no longer overrides)
    reload_settings()
    assert settings.llm_base_url == "http://localhost:11434/v1"


def test_llm_failure_not_saved(
    client: TestClient, authed: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock_client = _mock_openai_failure()
    with patch("openai.AsyncOpenAI", return_value=mock_client):
        resp = client.post(
            "/api/setup/llm",
            headers=authed,
            json={"base_url": "http://localhost:11434/v1", "model": "llama3", "test_only": False},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    reload_settings()
    assert settings.llm_base_url != "http://localhost:11434/v1"


def test_llm_managed_saves_without_probing(
    client: TestClient, authed: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_almanac.settings import write_settings_overlay

    with patch("openai.AsyncOpenAI") as openai_client:
        resp = client.post(
            "/api/setup/llm",
            headers=authed,
            json={"engine": "managed", "model": "org/some-model", "test_only": False},
        )
    try:
        assert resp.status_code == 200
        assert resp.json()["ok"] is True
        openai_client.assert_not_called()  # nothing to probe until `serve` starts it
        reload_settings()
        assert settings.llm_engine == "managed"
        assert settings.llm_model == "org/some-model"
        assert settings.llm_base_url == "http://localhost/v1"
        assert "llm" in client.get("/api/setup/state", headers=authed).json()["envs"]
    finally:
        write_settings_overlay({"llm_engine": None, "llm_model": None})
        reload_settings()


def test_llm_external_requires_base_url(client: TestClient, authed: dict) -> None:
    resp = client.post("/api/setup/llm", headers=authed, json={"model": "llama3"})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# POST /api/setup/envs/prepare
# ---------------------------------------------------------------------------


def test_prepare_start_is_idempotent(client: TestClient, authed: dict) -> None:
    # Force the task into "running" state directly to avoid race with fast-completing task
    setup_svc.prepare_task.status = "running"

    resp = client.post("/api/setup/envs/prepare", headers=authed, json={"include_forecast": False})
    assert resp.status_code == 200
    data = resp.json()
    assert data["started"] is False  # already running — no-op


# ---------------------------------------------------------------------------
# GET /api/setup/envs/events
# ---------------------------------------------------------------------------


def test_envs_events_state_snapshot(client: TestClient, authed: dict) -> None:
    with client.stream("GET", "/api/setup/envs/events?after=-1", headers=authed) as resp:
        assert resp.status_code == 200
        # Read only the first event (state snapshot)
        for line in resp.iter_lines():
            if line.startswith("data:"):
                evt = json.loads(line[len("data:") :])
                assert evt["type"] == "state"
                assert "envs" in evt
                break


# ---------------------------------------------------------------------------
# Grandfathering
# ---------------------------------------------------------------------------


def test_grandfather_noop_when_fresh_install() -> None:
    with (
        patch("ai_almanac.server.services.setup.setup_required", return_value=True),
        patch("ai_almanac.server.services.llm.llm_is_configured", return_value=False),
        patch("ai_almanac.settings._load_db_overlay", return_value={}),
    ):
        result = setup_svc.grandfather_existing_install()
    assert result is False


def test_grandfather_skips_a_wizard_already_in_progress(tmp_path: Path) -> None:
    setup_svc.get_or_create_bootstrap_token()
    try:
        with (
            patch("ai_almanac.server.services.setup.setup_required", return_value=True),
            patch("ai_almanac.server.services.llm.llm_is_configured", return_value=True),
            patch("ai_almanac.settings.write_settings_overlay") as mock_write,
        ):
            result = setup_svc.grandfather_existing_install()
    finally:
        setup_svc._token_path().unlink(missing_ok=True)
    assert result is False
    mock_write.assert_not_called()
