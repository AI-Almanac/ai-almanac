from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.test import TestModel
from sqlalchemy import text

from ai_almanac.server.db import get_db
from ai_almanac.server.services.ledger import Attribution

pytestmark = pytest.mark.usefixtures("cached_packaged_rulesets")


def _scope(*, job_ids: list[str] | None = None) -> dict:
    return {
        "kind": "benchmark_run_group",
        "key": "group-1",
        "title": "Group 1",
        "job_ids": job_ids or [],
    }


_STATIC_CUSTOM_REGION = {
    "id": "central-highlands",
    "display_name": "Central Highlands",
    "description": "",
    "romp_name": None,
    "lat_min": 20.0,
    "lat_max": 27.0,
    "lon_min": 88.0,
    "lon_max": 93.0,
    "land_only": False,
    "shp_only": False,
}


def _packaged_catalog(models: tuple = (), extra_regions: tuple = ()):
    from ai_almanac.server.services.registry import CatalogSnapshot
    from ai_almanac.settings import get_packaged_regions

    return CatalogSnapshot(regions=(*get_packaged_regions(), *extra_regions), models=models)


def _sse_events(body: str) -> list[dict]:
    events: list[dict] = []
    for chunk in body.strip().split("\n\n"):
        if not chunk.startswith("data: "):
            continue
        events.append(json.loads(chunk.removeprefix("data: ")))
    return events


def test_romp_params_merge_shared_and_per_model_advanced_params() -> None:
    from ai_almanac.server.services.benchmark_domain import _clamp_model_params
    from ai_almanac.server.services.benchmark_state import BenchmarkRunSpec

    model = {
        "id": "fuxi",
        "start_date": "1964-05-01",
        "end_date": "2024-07-31",
        "start_year_clim": 1964,
        "end_year_clim": 2024,
        "init_days": "0,3",
        "probabilistic": False,
        "model_var": "tp",
        "file_pattern": "{}.nc",
    }
    spec = BenchmarkRunSpec(
        region_id="india",
        model_ids=["fuxi"],
        advanced_params={
            "wet_threshold": 10,
            "per_model_params": {
                "fuxi": {
                    "start_date": "2019-05-01",
                    "end_date": "2021-07-31",
                    "start_year_clim": 1991,
                    "end_year_clim": 2021,
                },
                "aifs": {"start_date": "2018-05-01"},
            },
        },
    )

    params = _clamp_model_params(model, spec)

    assert params["wet_threshold"] == 10
    assert params["start_date"] == "2019-05-01"
    assert params["end_date"] == "2021-07-31"
    assert params["start_year_clim"] == 1991
    assert params["end_year_clim"] == 2021
    assert "per_model_params" not in params


@pytest.mark.parametrize(
    ("params", "extra_regions", "expected"),
    [
        pytest.param(
            {"region": "central-highlands", "start_date": "2020-05-01"},
            (_STATIC_CUSTOM_REGION,),
            {
                "region": "custom",
                "start_date": "2020-05-01",
                "lat_min": 20.0,
                "lat_max": 27.0,
                "lon_min": 88.0,
                "lon_max": 93.0,
                "land_only": False,
                "shp_only": False,
            },
            id="custom-region-bounds",
        ),
        pytest.param({"region": "india"}, (), {"region": "India"}, id="builtin-region-name"),
    ],
)
def test_apply_region_params_translates_regions_for_romp(
    params: dict, extra_regions: tuple, expected: dict
) -> None:
    from ai_almanac.server.services.job_submission import apply_region_params

    assert apply_region_params(params, _packaged_catalog(extra_regions=extra_regions)) == expected


@pytest.mark.parametrize(
    ("config", "extra_regions", "expected"),
    [
        pytest.param(
            {
                "dataset_config": {"region": "central-highlands"},
                "romp_params": {"region": "custom"},
            },
            (_STATIC_CUSTOM_REGION,),
            ("central-highlands", "Central Highlands", "custom"),
            id="dataset-region-wins-for-custom-romp-region",
        ),
        pytest.param(
            {"romp_params": {"region": "India"}},
            (),
            ("india", "India", "India"),
            id="builtin-romp-region",
        ),
        pytest.param(
            {
                "region_id": "central-highlands",
                "region_name": "Central Highlands",
                "romp_region": "custom",
                "romp_params": {"region": "custom"},
            },
            (),
            ("central-highlands", "Central Highlands", "custom"),
            id="persisted-snapshot",
        ),
    ],
)
def test_job_region_metadata_names_the_region_a_job_ran_on(
    config: dict, extra_regions: tuple, expected: tuple[str, str, str]
) -> None:
    from ai_almanac.server.services.job_submission import job_region_metadata

    metadata = job_region_metadata(config, _packaged_catalog(extra_regions=extra_regions))

    region_id, region_name, romp_region = expected
    assert metadata == {
        "region_id": region_id,
        "region_name": region_name,
        "romp_region": romp_region,
    }


def test_job_output_uses_display_name_for_legacy_uuid_model() -> None:
    from ai_almanac.server.services.job_submission import row_to_job_out

    job = row_to_job_out(
        {
            "id": "job-1",
            "user_id": "local",
            "dataset_id": "obs-1",
            "status": "complete",
            "config_json": json.dumps(
                {
                    "model_name": "db956a33-e511-4ac7-8484-ac6b7fc3e877",
                    "model_config": {
                        "id": "db956a33-e511-4ac7-8484-ac6b7fc3e877",
                        "display_name": "FuXi Ethiopia",
                    },
                }
            ),
            "created_at": "2026-06-08T20:00:00+00:00",
        },
        "local",
        _packaged_catalog(),
    )

    assert job.model_name == "db956a33-e511-4ac7-8484-ac6b7fc3e877"
    assert job.model_display_name == "FuXi Ethiopia"
    assert job.model_source_id == "db956a33-e511-4ac7-8484-ac6b7fc3e877"


async def _submit_from_chat(
    monkeypatch: pytest.MonkeyPatch, **spec_fields: object
) -> tuple[dict, list[dict]]:
    """Run the chat submit tool against a stubbed catalog; return its payload and created jobs."""
    from ai_almanac.server.services import benchmark_domain
    from ai_almanac.server.services.benchmark_state import (
        BenchmarkRunSpec,
        BenchmarkScope,
        BenchmarkValidation,
    )

    captured_params = []

    class CreatedJob:
        def model_dump(self, mode: str) -> dict:
            return {"id": "job-1"}

    class DbConnection:
        async def execute(self, *args, **kwargs) -> None:
            return None

    class DbContext:
        async def __aenter__(self) -> DbConnection:
            return DbConnection()

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

    async def load_config(session_id: str, user_id: str) -> BenchmarkRunSpec:
        return BenchmarkRunSpec(
            region_id="bangladesh",
            region_name="Bangladesh",
            romp_region="custom",
            dataset_id="demo:bangladesh",
            dataset_name="Bangladesh",
            model_ids=["e2s-test"],
            model_names=["E2S (Test)"],
            forecast_window_days=30,
            **spec_fields,
        )

    async def save_state(*args) -> None:
        return None

    async def create_job_for_user(body, user_id, *, attribution=None):
        assert user_id == "user-1"
        captured_params.append(body.params.model_dump(exclude_none=True))
        return CreatedJob()

    monkeypatch.setattr(benchmark_domain, "_load_benchmark_config", load_config)
    monkeypatch.setattr(benchmark_domain, "_save_benchmark_state", save_state)
    monkeypatch.setattr("ai_almanac.server.db.get_db", lambda: DbContext())
    monkeypatch.setattr(
        benchmark_domain,
        "_validation_for_config",
        lambda spec, catalog: BenchmarkValidation(can_run=True, status="runnable"),
    )

    catalog = _packaged_catalog(
        models=(
            {
                "id": "e2s-test",
                "region": "bangladesh",
                "start_date": "2020-05-01",
                "end_date": "2022-09-30",
                "start_year_clim": 2020,
                "end_year_clim": 2022,
                "init_days": "0,3",
                "probabilistic": False,
            },
        )
    )

    async def load_catalog(*, user_id):
        return catalog

    monkeypatch.setattr(benchmark_domain, "load_catalog", load_catalog)
    monkeypatch.setattr(
        "ai_almanac.server.services.job_submission.create_job_for_user",
        create_job_for_user,
    )

    payload = await benchmark_domain._exec_submit_benchmark(
        {},
        "user-1",
        BenchmarkScope(kind="benchmark_setup", key="setup-1", title="Setup"),
        "session-1",
        Attribution.by_user("user-1"),
    )
    return payload, captured_params


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("deployment_mode", "spec_fields", "rejected_field"),
    [
        pytest.param("personal", {"event_type": "monsoon onset"}, "event_type", id="bad-setting"),
        pytest.param(
            "shared", {"advanced_params": {"nc_mask": "/etc/passwd"}}, "nc_mask", id="host-path"
        ),
    ],
)
async def test_chat_submit_reports_invalid_settings_without_creating_jobs(
    monkeypatch: pytest.MonkeyPatch,
    deployment_mode: str,
    spec_fields: dict,
    rejected_field: str,
) -> None:
    """The chat submit tool is its own boundary: it must not bypass the checks
    that the REST path applies (see test_benchmark_settings.py)."""
    monkeypatch.setattr("ai_almanac.settings.settings.deployment_mode", deployment_mode)

    payload, captured_params = await _submit_from_chat(monkeypatch, **spec_fields)

    assert rejected_field in payload["error"]
    assert captured_params == []


@pytest.mark.asyncio
async def test_trim_chat_history_keeps_recent_messages_and_shrinks_tool_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_almanac.server.services.llm import trim_chat_history

    max_chars = 8
    monkeypatch.setattr("ai_almanac.settings.settings.llm_history_max_messages", 2)
    monkeypatch.setattr("ai_almanac.settings.settings.llm_tool_result_max_chars", max_chars)

    def tool_return(call_id: str, content: object) -> ModelRequest:
        return ModelRequest(
            parts=[ToolReturnPart(tool_name="get_job_logs", tool_call_id=call_id, content=content)]
        )

    long_text = "0123456789abcdef"
    messages = [
        tool_return("call-old", "outside the window"),
        tool_return("call-dict", {"logs": long_text, "artifacts": [{"id": "artifact-1"}]}),
        tool_return("call-text", long_text),
    ]

    trimmed = await trim_chat_history(messages)

    assert [m.parts[0].tool_call_id for m in trimmed] == ["call-dict", "call-text"]
    kept_dict = trimmed[0].parts[0].content
    assert "artifacts" not in kept_dict
    assert kept_dict["logs"].startswith(long_text[:max_chars])
    assert long_text not in kept_dict["logs"]
    kept_text = trimmed[1].parts[0].content
    assert kept_text.startswith(long_text[:max_chars])
    assert long_text not in kept_text


def test_guardrail_events_are_built_from_tool_results_and_recorded_on_the_turn() -> None:
    """Guardrail banners come off validation tool payloads (including clean clears)
    and persist onto the turn rather than being stream-only."""
    from ai_almanac.server.services import llm
    from ai_almanac.server.services.chat_state import ChatTurn, utc_now
    from ai_almanac.server.services.turn_events import apply_stream_event

    event = llm._guardrail_event(
        "turn-1",
        "call-1",
        {
            "blend_config": {},
            "blend_validation": {
                "errors": ["True holdout years were also used for training: 2018."],
                "warnings": ["Blending 3 models risks overfitting."],
            },
        },
    )
    assert event is not None
    payload = event
    assert payload["type"] == "guardrail"
    assert payload["turn_id"] == "turn-1"
    assert payload["tool_call_id"] == "call-1"
    assert "2018" in payload["errors"][0]
    assert "overfitting" in payload["warnings"][0]

    turn = ChatTurn(id="turn-1", role="assistant", created_at=utc_now())
    apply_stream_event(turn, payload)
    assert turn.guardrails[0].tool_call_id == "call-1"
    assert "2018" in turn.guardrails[0].errors[0]
    assert "overfitting" in turn.guardrails[0].warnings[0]

    clean = llm._guardrail_event("t", "c", {"blend_validation": {"errors": [], "warnings": []}})
    assert clean is not None
    clean_payload = clean
    assert clean_payload["config_kind"] == "blend"
    assert clean_payload["errors"] == [] and clean_payload["warnings"] == []
    assert llm._guardrail_event("t", "c", {"regions": []}) is None
    assert llm._guardrail_event("t", "c", "not a dict") is None


async def _create_session(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    *,
    title: str = "Session",
    ruleset_id: str | None = None,
) -> dict:
    response = await client.post(
        "/chat/sessions",
        headers=as_new_user,
        json={"title": title, "scope": _scope(), "ruleset_id": ruleset_id},
    )
    assert response.status_code == 201
    return response.json()


async def _insert_job(user_id: str, job_id: str) -> None:
    now = datetime.now(UTC).isoformat()
    async with get_db() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO jobs (id, user_id, dataset_id, status, config_json, created_at)
                VALUES (:id, :user_id, :dataset_id, 'complete', '{}', :created_at)
                """
            ),
            {
                "id": job_id,
                "user_id": user_id,
                "dataset_id": f"dataset-{job_id}",
                "created_at": now,
            },
        )


@pytest.mark.asyncio
async def test_chat_session_lifecycle(
    client: httpx.AsyncClient, as_new_user: dict[str, str]
) -> None:
    created = await _create_session(client, as_new_user, title="Original title")
    session_id = created["id"]

    list_response = await client.get(
        "/chat/sessions",
        headers=as_new_user,
        params={"scope_kind": "benchmark_run_group", "scope_key": "group-1"},
    )
    assert list_response.status_code == 200
    assert [session["id"] for session in list_response.json()] == [session_id]

    detail_response = await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)
    assert detail_response.status_code == 200
    assert detail_response.json()["transcript"] == []

    rename_response = await client.patch(
        f"/chat/sessions/{session_id}",
        headers=as_new_user,
        json={"title": "Renamed"},
    )
    assert rename_response.status_code == 200
    assert rename_response.json()["title"] == "Renamed"

    delete_response = await client.delete(f"/chat/sessions/{session_id}", headers=as_new_user)
    assert delete_response.status_code == 204

    missing_response = await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)
    assert missing_response.status_code == 404


@pytest.mark.asyncio
async def test_send_message_persists_user_and_assistant_turns(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await _create_session(client, as_new_user)
    session_id = created["id"]

    async def fake_stream_response(
        provider_state: list,
        user_id: str,
        session_id_arg: str,
        scope: dict,
        *,
        latest_user_message: str | None = None,
        deferred_tool_results=None,
        **_ruleset_and_comparison: object,
    ) -> AsyncIterator[dict]:
        assert latest_user_message == "How did this run do?"
        assert session_id_arg == session_id
        yield {"type": "text_delta", "content": "It"}
        yield (
            {
                "type": "done",
                "turn": {
                    "content": "It finished successfully.",
                    "tool_calls": [],
                    "artifacts": [],
                },
                "provider_state": [],
            }
        )

    monkeypatch.setattr(
        "ai_almanac.server.services.chat_turns.stream_response", fake_stream_response
    )

    response = await client.post(
        f"/chat/sessions/{session_id}/message",
        headers=as_new_user,
        json={"content": "How did this run do?"},
    )
    assert response.status_code == 200

    events = _sse_events(response.text)
    assert events[0] == {"type": "text_delta", "content": "It"}
    assert events[-1]["type"] == "done"
    assert events[-1]["turn"]["content"] == "It finished successfully."

    detail_response = await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)
    transcript = detail_response.json()["transcript"]
    assert [turn["role"] for turn in transcript] == ["user", "assistant"]
    assert transcript[0]["content"] == "How did this run do?"
    assert transcript[1]["content"] == "It finished successfully."
    assert transcript[1]["status"] == "completed"


@pytest.mark.asyncio
async def test_send_message_persists_failed_assistant_turn_on_stream_error(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await _create_session(client, as_new_user)
    session_id = created["id"]

    async def failing_stream_response(
        provider_state: list,
        user_id: str,
        session_id_arg: str,
        scope: dict,
        *,
        latest_user_message: str | None = None,
        deferred_tool_results=None,
        **_ruleset_and_comparison: object,
    ) -> AsyncIterator[dict]:
        assert session_id_arg == session_id
        yield {"type": "text_delta", "content": "Partial"}
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(
        "ai_almanac.server.services.chat_turns.stream_response", failing_stream_response
    )

    response = await client.post(
        f"/chat/sessions/{session_id}/message",
        headers=as_new_user,
        json={"content": "Summarize this failure"},
    )
    assert response.status_code == 200

    events = _sse_events(response.text)
    assert events[0] == {"type": "text_delta", "content": "Partial"}
    assert events[-1]["type"] == "error"
    assert events[-1]["message"] == "Chat response failed"

    detail_response = await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)
    transcript = detail_response.json()["transcript"]
    assert [turn["role"] for turn in transcript] == ["user", "assistant"]
    assert transcript[0]["content"] == "Summarize this failure"
    assert transcript[1]["status"] == "failed"
    assert transcript[1]["content"] == "Partial"
    assert transcript[1]["error"] == "provider exploded"


@pytest.mark.asyncio
async def test_send_message_refreshes_scope_job_ids(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    user_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await _create_session(client, as_new_user)
    session_id = created["id"]
    job_id = f"job-{uuid4()}"
    await _insert_job(user_id, job_id)

    async def fake_stream_response(
        provider_state: list,
        user_id_arg: str,
        session_id_arg: str,
        scope: dict,
        *,
        latest_user_message: str | None = None,
        deferred_tool_results=None,
        **_ruleset_and_comparison: object,
    ) -> AsyncIterator[dict]:
        assert session_id_arg == session_id
        assert scope.job_ids == [job_id]
        yield (
            {
                "type": "done",
                "turn": {
                    "content": "Scoped response",
                    "tool_calls": [],
                    "artifacts": [],
                },
                "provider_state": [],
            }
        )

    monkeypatch.setattr(
        "ai_almanac.server.services.chat_turns.stream_response", fake_stream_response
    )

    response = await client.post(
        f"/chat/sessions/{session_id}/message",
        headers=as_new_user,
        json={
            "content": "Use the latest jobs",
            "scope": _scope(job_ids=[job_id, job_id]),
        },
    )
    assert response.status_code == 200
    assert _sse_events(response.text)[-1]["type"] == "done"

    detail_response = await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)
    assert detail_response.status_code == 200
    assert detail_response.json()["scope"]["job_ids"] == [job_id]


@pytest.mark.asyncio
async def test_get_job_metrics_returns_tool_error_for_unreadable_nc(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    user_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ai_almanac.server.services.benchmark_domain import get_job_metrics
    from ai_almanac.server.services.chat_state import ChatScope

    response = await client.get("/chat/sessions", headers=as_new_user)
    assert response.status_code == 200

    job_id = f"job-{uuid4()}"
    await _insert_job(user_id, job_id)

    class UnreadableStorage:
        def list_nc_output_files(self, job_id_arg: str) -> list[str]:
            assert job_id_arg == job_id
            return ["/outputs/spatial_metrics_model_1-15.nc"]

        def open_nc_dataset(self, path: str):
            assert path == "/outputs/spatial_metrics_model_1-15.nc"
            raise RuntimeError("NetCDF: HDF error")

    monkeypatch.setattr(
        "ai_almanac.server.services.storage.get_storage", lambda: UnreadableStorage()
    )

    payload = await get_job_metrics(
        job_id,
        user_id,
        ChatScope(
            kind="benchmark_run_group",
            key="group-1",
            title="Group 1",
            job_ids=[job_id],
        ),
    )

    assert payload["job_id"] == job_id
    assert "Could not read metric output" in payload["error"]
    assert "NetCDF: HDF error" in payload["error"]


@pytest.mark.asyncio
async def test_a_ruleset_model_pin_does_not_override_a_users_own_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ruleset decides wording, never whose API key pays for the turn.

    Pinning a model is how a comparison runs two models under one policy. If the
    pin bypassed profile resolution, a shared-deployment user who chose "use my
    own key" would have their prompts silently sent through the host's provider.
    """
    from ai_almanac.server.services import llm, llm_profiles, rulesets
    from ai_almanac.server.services.chat_state import ChatScope

    resolved: list[str] = []

    async def fake_resolve(user_id: str):
        resolved.append(user_id)
        return llm_profiles.ResolvedLLMProfile(
            provider_type="openai-compatible",
            base_url="http://user-choice.local",
            model_name="user-picked-model",
            api_key="user-key",
        )

    monkeypatch.setattr("ai_almanac.settings.settings.deployment_mode", "shared")
    monkeypatch.setattr(llm_profiles, "resolve_llm_for_user", fake_resolve)

    built: dict = {}
    real_build_agent = llm._build_agent

    def capture(scope, ruleset, model=None, **kwargs):
        built["model"] = model
        return real_build_agent(
            scope, ruleset, TestModel(call_tools=[], custom_output_text="ok"), **kwargs
        )

    monkeypatch.setattr(llm, "_build_agent", capture)

    pinned = rulesets.packaged_ruleset("builtin").model_copy(update={"model": "pinned-model"})
    scope = ChatScope(kind="benchmark_run_group", key="group-1", title="G", job_ids=[])

    events = [
        event
        async for event in llm.stream_response(
            [], "user-1", "session-1", scope, latest_user_message="hi", active_ruleset=pinned
        )
    ]

    assert events[-1]["type"] == "done"
    # The user's profile was consulted despite the pin...
    assert resolved == ["user-1"]
    # ...and the pin only swapped the model name onto that resolved provider,
    # so the credentials in play are still the user's.
    model = built["model"]
    assert model.model_name == "pinned-model"
    assert "user-choice.local" in str(model.client.base_url)


# ---------------------------------------------------------------------------
# Per-session ruleset selection
# ---------------------------------------------------------------------------


async def _archive_ruleset(ruleset_id: str) -> None:
    async with get_db() as conn:
        await conn.execute(
            text("UPDATE assistant_rulesets SET archived = TRUE WHERE id = :id"),
            {"id": ruleset_id},
        )


async def _seed_exposed_rulesets() -> None:
    """Seed the packaged rulesets and expose them to users, as an admin would."""
    from ai_almanac.server.services import rulesets

    await rulesets.seed_packaged_rulesets()
    await rulesets.set_comparison_enabled("builtin", True)
    await rulesets.set_comparison_enabled("unconstrained", True)


def test_stored_history_drops_reproducible_instructions_and_keeps_pending_calls() -> None:
    from pydantic_ai.messages import ModelMessagesTypeAdapter, UserPromptPart

    from ai_almanac.server.services.llm import deserialize_model_messages, serialize_model_messages

    asked = ModelResponse(parts=[ToolCallPart("submit_benchmark", {}, tool_call_id="call-1")])
    old = ModelRequest(parts=[UserPromptPart("Run it")], instructions="Prior workspace defaults")
    legacy = ModelMessagesTypeAdapter.dump_python([old, asked], mode="json")
    compact = serialize_model_messages(deserialize_model_messages(legacy))
    assert "Prior workspace defaults" not in compact
    prompt, pending = deserialize_model_messages(compact)
    assert prompt.parts == old.parts
    assert pending.parts == asked.parts
    assert deserialize_model_messages(json.loads(compact)) == [prompt, pending]


@pytest.mark.asyncio
async def test_page_rerun_needs_approval_and_records_the_decision(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    user_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from ai_almanac.server.services import chat_tools, llm
    from tests.helpers.records import insert_job

    job_id = insert_job(user_id, {"model_name": "AIFS", "romp_params": {}}, run_id="group-1")
    decisions = []

    async def fake_rerun(request, user_id, scope, attribution):
        decisions.append((request.job_id, attribution.approved))
        return {"job": {"id": "new-run"}}

    async def stream(messages, info):
        if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
            yield "OK"
        else:
            yield {
                0: DeltaToolCall(
                    name="rerun_job",
                    json_args=json.dumps({"request": {"job_id": job_id}}),
                    tool_call_id="rerun",
                )
            }

    monkeypatch.setattr(chat_tools, "rerun_job", fake_rerun)
    monkeypatch.setattr(llm, "_build_model", lambda: FunctionModel(stream_function=stream))
    session = await client.post("/chat/sessions", headers=as_new_user, json={"scope": _scope()})
    url = f"/chat/sessions/{session.json()['id']}"
    request = await client.post(
        f"{url}/message", headers=as_new_user, json={"content": "Try the benchmark again."}
    )
    assert any(e["type"] == "tool_approval_request" for e in _sse_events(request.text))
    assert not decisions
    decision = await client.post(
        f"{url}/tool-approval",
        headers=as_new_user,
        json={"tool_call_id": "rerun", "approved": True},
    )
    assert decisions == [(job_id, True)]
    assert not any(e["type"] == "tool_call" for e in _sse_events(decision.text))
    saved = (await client.get(url, headers=as_new_user)).json()
    assert [call["status"] for t in saved["transcript"] for call in t["tool_calls"]] == [
        "completed"
    ]


async def _waiting_on_a_submission(session_id: str) -> None:
    """A conversation whose assistant asked to submit its benchmark and is waiting."""
    from ai_almanac.server.services.llm import serialize_model_messages

    asked = ModelResponse(parts=[ToolCallPart("submit_benchmark", {}, tool_call_id="call-1")])
    async with get_db() as conn:
        await conn.execute(
            text("UPDATE chat_sessions SET provider_state = :p WHERE id = :id"),
            {"p": serialize_model_messages([asked]), "id": session_id},
        )


@pytest.mark.asyncio
async def test_an_approval_resume_runs_under_the_sessions_pinned_ruleset(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Approving a submission continues the conversation, so it must not
    silently switch the assistant back to the platform's active ruleset."""
    await _seed_exposed_rulesets()
    created = await _create_session(client, as_new_user, ruleset_id="unconstrained")
    await _waiting_on_a_submission(created["id"])

    seen_rulesets: list[object] = []

    async def fake_stream_response(*args: object, **kwargs: object) -> AsyncIterator[dict]:
        seen_rulesets.append(kwargs.get("active_ruleset"))
        yield {"type": "done", "turn": {"content": "ok"}, "provider_state": []}

    monkeypatch.setattr(
        "ai_almanac.server.services.chat_turns.stream_response", fake_stream_response
    )

    await client.post(
        f"/chat/sessions/{created['id']}/tool-approval",
        headers=as_new_user,
        json={"tool_call_id": "call-1", "approved": True},
    )

    assert [getattr(r, "id", None) for r in seen_rulesets] == ["unconstrained"]


def _proposes_a_benchmark(monkeypatch: pytest.MonkeyPatch, configs: list[dict]) -> list[dict]:
    """A page-chat assistant that asks to submit its draft, whose config is the last of
    ``configs`` whenever it is read. Returns the configs that were submitted."""
    from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

    from ai_almanac.server.services import chat_tools
    from ai_almanac.server.services.benchmark_state import BenchmarkValidation

    validation = BenchmarkValidation(can_run=True, status="runnable").model_dump(mode="json")
    submitted: list[dict] = []

    async def propose(user_id, scope, session_id) -> dict:
        draft = {"benchmark_config": configs[-1], "benchmark_validation": validation}
        return {**draft, "approval_required": True}

    async def submit(user_id, scope, session_id, attribution) -> dict:
        submitted.append(configs[-1])
        return {
            "benchmark_config": configs[-1],
            "benchmark_validation": validation,
            "run_id": "run-9",
            "jobs": [{"id": "job-1"}],
        }

    async def stream(messages: list, info: AgentInfo):
        if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
            yield "Done."
        else:
            yield {0: DeltaToolCall(name="submit_benchmark", json_args="{}", tool_call_id="call-1")}

    monkeypatch.setattr(chat_tools, "propose_benchmark_submit", propose)
    monkeypatch.setattr(chat_tools, "submit_benchmark_for_session", submit)
    monkeypatch.setattr(
        "ai_almanac.server.services.llm._build_model", lambda: FunctionModel(stream_function=stream)
    )
    return submitted


def _benchmark_config(dataset_id: str) -> dict:
    from ai_almanac.server.services.benchmark_state import BenchmarkRunSpec

    spec = BenchmarkRunSpec(
        region_id="ethiopia",
        dataset_id=dataset_id,
        model_ids=["aifs"],
        advanced_params={"onset_rule": None, "onset_definition": "Default"},
    )
    return spec.model_dump(mode="json")


async def _ask_then_decide(
    client, as_new_user, approved: bool, before_deciding=lambda: None
) -> tuple[str, list[dict]]:
    session = await client.post(
        "/chat/sessions",
        headers=as_new_user,
        json={"title": "Setup", "scope": {"kind": "benchmark_setup", "key": "setup-1"}},
    )
    session_id = session.json()["id"]
    asked = await client.post(
        f"/chat/sessions/{session_id}/message", headers=as_new_user, json={"content": "run it"}
    )
    assert [e for e in _sse_events(asked.text) if e["type"] == "benchmark_approval_request"]
    before_deciding()
    decided = await client.post(
        f"/chat/sessions/{session_id}/tool-approval",
        headers=as_new_user,
        json={"tool_call_id": "call-1", "approved": approved},
    )
    return session_id, _sse_events(decided.text)


@pytest.mark.asyncio
async def test_an_approved_page_chat_benchmark_submits_the_config_its_card_showed(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a reload, the submit step must still show the run it started."""
    configs = [_benchmark_config("chirps")]
    submitted = _proposes_a_benchmark(monkeypatch, configs)

    session_id, events = await _ask_then_decide(client, as_new_user, approved=True)

    [started] = [e for e in events if e["type"] == "benchmark_config"]
    assert (started["run_id"], started["jobs"]) == ("run-9", [{"id": "job-1"}])
    assert submitted == configs
    reloaded = (await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)).json()
    [call] = [c for turn in reloaded["transcript"] for c in turn["tool_calls"]]
    assert call["status"] == "completed" and call["result"]["run_id"] == "run-9"
    assert reloaded["pending_approval"] is None


@pytest.mark.asyncio
async def test_a_page_chat_benchmark_whose_config_moved_after_its_card_is_not_submitted(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configs = [_benchmark_config("chirps")]
    submitted = _proposes_a_benchmark(monkeypatch, configs)

    _, events = await _ask_then_decide(
        client,
        as_new_user,
        approved=True,
        before_deciding=lambda: configs.append(_benchmark_config("era5")),
    )

    [result] = [e for e in events if e["type"] == "tool_result"]
    assert "changed after it was approved" in result["result"]["error"]
    assert submitted == []


@pytest.mark.asyncio
async def test_a_declined_page_chat_benchmark_submits_nothing_and_the_assistant_replies(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submitted = _proposes_a_benchmark(monkeypatch, [_benchmark_config("chirps")])

    session_id, events = await _ask_then_decide(client, as_new_user, approved=False)

    assert events[-1]["type"] == "done" and events[-1]["turn"]["content"] == "Done."
    assert submitted == []
    reloaded = (await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)).json()
    [call] = [c for turn in reloaded["transcript"] for c in turn["tool_calls"]]
    assert call["status"] == "failed" and call["result"] == {"error": "Not approved"}


@pytest.mark.asyncio
async def test_a_streamed_turn_can_be_rated_by_its_transcript_id(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The id the UI rates is the transcript's, so the turn log must use it too.

    Regression test: the log once recorded the LLM layer's internal turn id,
    which made every rating a 404 against a row that was really there.
    """
    monkeypatch.setattr(
        "ai_almanac.server.services.llm._build_model",
        lambda: TestModel(call_tools=[], custom_output_text="Rated answer."),
    )
    created = await _create_session(client, as_new_user)
    session_id = created["id"]

    response = await client.post(
        f"/chat/sessions/{session_id}/message", headers=as_new_user, json={"content": "hi"}
    )
    assert response.status_code == 200
    done = _sse_events(response.text)[-1]
    assert done["type"] == "done"
    turn_id = done["turn"]["id"]

    rating = await client.post(
        f"/chat/sessions/{session_id}/turns/{turn_id}/rating",
        headers=as_new_user,
        json={"value": 1},
    )
    assert rating.status_code == 204, rating.text

    async with get_db() as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT rating FROM assistant_turn_logs "
                        "WHERE session_id = :sid AND turn_id = :tid"
                    ),
                    {"sid": session_id, "tid": turn_id},
                )
            )
            .mappings()
            .fetchone()
        )
    assert row is not None and row["rating"] == 1


@pytest.mark.asyncio
async def test_a_session_carries_its_chosen_ruleset(
    client: httpx.AsyncClient, as_new_user: dict[str, str]
) -> None:
    await _seed_exposed_rulesets()

    created = await _create_session(client, as_new_user, ruleset_id="unconstrained")
    session_id = created["id"]
    assert created["ruleset_id"] == "unconstrained"

    detail = await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)
    assert detail.json()["ruleset_id"] == "unconstrained"

    # A rename does not disturb the ruleset choice.
    renamed = await client.patch(
        f"/chat/sessions/{session_id}", headers=as_new_user, json={"title": "Renamed"}
    )
    assert renamed.json()["title"] == "Renamed"
    assert renamed.json()["ruleset_id"] == "unconstrained"

    # Switching and clearing are both PATCHes on the same field.
    switched = await client.patch(
        f"/chat/sessions/{session_id}", headers=as_new_user, json={"ruleset_id": "builtin"}
    )
    assert switched.json()["ruleset_id"] == "builtin"
    cleared = await client.patch(
        f"/chat/sessions/{session_id}", headers=as_new_user, json={"ruleset_id": None}
    )
    assert cleared.json()["ruleset_id"] is None
    assert cleared.json()["title"] == "Renamed"


@pytest.mark.asyncio
async def test_an_unavailable_ruleset_cannot_be_selected(
    client: httpx.AsyncClient, as_new_user: dict[str, str]
) -> None:
    await _seed_exposed_rulesets()

    unknown = await client.post(
        "/chat/sessions",
        headers=as_new_user,
        json={"title": "S", "scope": _scope(), "ruleset_id": "no-such-ruleset"},
    )
    assert unknown.status_code == 400

    created = await _create_session(client, as_new_user)
    patched = await client.patch(
        f"/chat/sessions/{created['id']}",
        headers=as_new_user,
        json={"ruleset_id": "no-such-ruleset"},
    )
    assert patched.status_code == 400

    await _archive_ruleset("unconstrained")
    try:
        archived = await client.patch(
            f"/chat/sessions/{created['id']}",
            headers=as_new_user,
            json={"ruleset_id": "unconstrained"},
        )
        assert archived.status_code == 400
    finally:
        await _seed_exposed_rulesets()


@pytest.mark.asyncio
async def test_a_sessions_ruleset_governs_its_turns_until_it_disappears(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_exposed_rulesets()

    created = await _create_session(client, as_new_user, ruleset_id="unconstrained")
    session_id = created["id"]

    seen_rulesets: list[object] = []

    async def fake_stream_response(
        provider_state: list,
        user_id: str,
        session_id_arg: str,
        scope: dict,
        *,
        latest_user_message: str | None = None,
        deferred_tool_results=None,
        active_ruleset=None,
        **_comparison: object,
    ) -> AsyncIterator[dict]:
        seen_rulesets.append(active_ruleset)
        yield (
            {
                "type": "done",
                "turn": {"content": "ok", "tool_calls": [], "artifacts": []},
                "provider_state": [],
            }
        )

    monkeypatch.setattr(
        "ai_almanac.server.services.chat_turns.stream_response", fake_stream_response
    )

    response = await client.post(
        f"/chat/sessions/{session_id}/message", headers=as_new_user, json={"content": "hi"}
    )
    assert response.status_code == 200
    assert response.text  # drain the stream

    # The pinned ruleset went missing: the turn degrades to the active one
    # (None lets the LLM layer resolve it) rather than failing the chat.
    await _archive_ruleset("unconstrained")
    try:
        response = await client.post(
            f"/chat/sessions/{session_id}/message", headers=as_new_user, json={"content": "hi"}
        )
        assert response.status_code == 200
        assert response.text
    finally:
        await _seed_exposed_rulesets()

    assert [getattr(r, "id", None) for r in seen_rulesets] == ["unconstrained", None]


@pytest.mark.asyncio
async def test_patch_benchmark_config_keeps_omitted_fields_and_clears_null_ones(
    client: httpx.AsyncClient, as_new_user: dict[str, str]
) -> None:
    session_id = (await _create_session(client, as_new_user))["id"]
    url = f"/chat/sessions/{session_id}/benchmark/config"

    set_region = await client.patch(url, headers=as_new_user, json={"region_id": "india"})
    assert set_region.status_code == 200, set_region.text
    kept = await client.patch(url, headers=as_new_user, json={"intent": "Monsoon onset"})
    assert kept.status_code == 200, kept.text
    assert kept.json()["benchmark_config"]["region_id"] == "india"
    cleared = await client.patch(url, headers=as_new_user, json={"region_id": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["benchmark_config"]["region_id"] is None


@pytest.mark.asyncio
async def test_a_session_stored_with_a_scope_kind_from_a_newer_release_still_opens(
    client: httpx.AsyncClient, as_new_user: dict[str, str]
) -> None:
    session_id = (await _create_session(client, as_new_user))["id"]
    async with get_db() as conn:
        await conn.execute(
            text("UPDATE chat_sessions SET scope = :scope WHERE id = :id"),
            {
                "scope": json.dumps({"kind": "survey", "key": "sv-1", "survey_id": "sv-1"}),
                "id": session_id,
            },
        )

    listed = await client.get("/chat/sessions", headers=as_new_user)
    opened = await client.get(f"/chat/sessions/{session_id}", headers=as_new_user)

    assert listed.status_code == 200
    assert session_id in [session["id"] for session in listed.json()]
    assert opened.status_code == 200
    assert opened.json()["scope"]["kind"] == "general"


@pytest.mark.asyncio
async def test_a_new_session_with_an_unknown_scope_kind_is_still_refused(
    client: httpx.AsyncClient, as_new_user: dict[str, str]
) -> None:
    response = await client.post(
        "/chat/sessions",
        headers=as_new_user,
        json={"title": "Session", "scope": {"kind": "survey", "key": "sv-1"}},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "incoming_scope_kind",
    [pytest.param(None, id="no-scope"), pytest.param("general", id="as-general")],
)
async def test_a_turn_in_a_session_of_a_newer_scope_kind_leaves_its_stored_scope_alone(
    client: httpx.AsyncClient,
    as_new_user: dict[str, str],
    user_id: str,
    monkeypatch: pytest.MonkeyPatch,
    incoming_scope_kind: str | None,
) -> None:
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    from ai_almanac.server.services import chat_turns
    from ai_almanac.server.services.chat_state import ChatScope

    async def reply(messages: list, info: AgentInfo):
        yield "Done."

    monkeypatch.setattr(
        "ai_almanac.server.services.llm._build_model",
        lambda: FunctionModel(stream_function=reply),
    )
    session_id = (await _create_session(client, as_new_user))["id"]
    newer = {"kind": "survey", "key": "sv-1", "survey_id": "sv-1", "job_ids": []}
    async with get_db() as conn:
        await conn.execute(
            text("UPDATE chat_sessions SET scope = :scope WHERE id = :id"),
            {"scope": json.dumps(newer), "id": session_id},
        )

    incoming = (
        ChatScope(kind=incoming_scope_kind, key="sv-1") if incoming_scope_kind is not None else None
    )
    async for _ in chat_turns.stream_chat_turn(session_id, user_id, "Hello", incoming):
        pass

    async with get_db() as conn:
        stored = (
            await conn.execute(
                text("SELECT scope FROM chat_sessions WHERE id = :id"), {"id": session_id}
            )
        ).scalar_one()
    assert json.loads(stored) == newer


def test_benchmark_config_patch_and_validation_allow_15_to_28_day_windows() -> None:
    from pydantic import ValidationError

    from ai_almanac.server.services import benchmark_domain, chat_tools
    from ai_almanac.server.services.benchmark_state import BenchmarkRunSpec

    assert chat_tools.BenchmarkConfigPatch(forecast_window_days=15).forecast_window_days == 15
    assert chat_tools.BenchmarkConfigPatch(forecast_window_days=28).forecast_window_days == 28
    with pytest.raises(ValidationError):
        chat_tools.BenchmarkConfigPatch(forecast_window_days=14)

    catalog = _packaged_catalog(
        models=(
            {
                "id": "e2s-test",
                "region": "bangladesh",
                "start_date": "2020-05-01",
                "end_date": "2022-09-30",
                "start_year_clim": 2020,
                "end_year_clim": 2022,
                "init_days": "0,3",
                "probabilistic": False,
            },
        )
    )
    base_spec = BenchmarkRunSpec(
        region_id="bangladesh",
        dataset_id="demo:bangladesh",
        model_ids=["e2s-test"],
    )
    for valid_days in (15, 28):
        val = benchmark_domain._validation_for_config(
            base_spec.model_copy(update={"forecast_window_days": valid_days}), catalog
        )
        assert not any("forecast_window_days" in err for err in val.errors)

    too_short = benchmark_domain._validation_for_config(
        base_spec.model_copy(update={"forecast_window_days": 14}), catalog
    )
    assert any("at least 15" in err for err in too_short.errors)


def test_per_model_onset_percentage_threshold_is_validated_and_preserved() -> None:
    from pydantic import ValidationError

    from ai_almanac.server.services import benchmark_domain, chat_tools
    from ai_almanac.server.services.benchmark_state import BenchmarkRunSpec

    assert (
        chat_tools.PerModelRompParams(onset_percentage_threshold=0.65).onset_percentage_threshold
        == 0.65
    )
    for bad in (0.0, -0.1, 1.05):
        with pytest.raises(ValidationError):
            chat_tools.PerModelRompParams(onset_percentage_threshold=bad)

    cleaned = benchmark_domain._clean_advanced_params(
        {"per_model_params": {"m1": {"onset_percentage_threshold": 0.7}}},
        ["m1"],
    )
    assert cleaned["per_model_params"]["m1"]["onset_percentage_threshold"] == 0.7

    spec = BenchmarkRunSpec(
        dataset_id="obs",
        model_ids=["m1"],
        advanced_params={"per_model_params": {"m1": {"onset_percentage_threshold": 0.7}}},
    )
    clamped = benchmark_domain._clamp_model_params(
        {
            "id": "m1",
            "start_date": "2020-05-01",
            "end_date": "2022-07-31",
            "start_year_clim": 2020,
            "end_year_clim": 2022,
            "init_days": "0,3",
            "probabilistic": True,
        },
        spec,
    )
    assert clamped["onset_percentage_threshold"] == 0.7
