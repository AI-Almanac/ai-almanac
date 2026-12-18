"""Request-scoped async reads of the catalog: regions and registered models.

Replaces the synchronous registry shims that previously lived in
`ai_almanac.settings`, which opened a fresh blocking DB connection per query
from inside async handlers. Handlers load a `CatalogSnapshot` once per
request and pass it to pure helpers.
"""

from __future__ import annotations

from dataclasses import dataclass

from ai_almanac.server.services import coverage, data_sources, region_catalog


def _registry_entry(source: dict) -> dict:
    # Spread metadata first: the seeder copies the whole YAML entry into
    # metadata (including its slug `id`), so the canonical data_source id and
    # the other fields below must win. Otherwise model_name reaching job
    # submission is the slug, not the row id, and get_source() can't find it.
    return {
        **source["metadata"],
        "id": source["id"],
        "display_name": source["name"],
        "region": source.get("region") or "",
        "model_dir": source["path"],
        "forecast_steps": source["metadata"].get("forecast_steps"),
    }


async def load_model_registry(
    region: str | None = None,
    *,
    user_id: str | None = None,
    is_admin: bool = False,
) -> list[dict]:
    """Ready model sources in the shape ROMP job assembly expects.

    Pass `user_id` to hide other users' private sources; unscoped calls (job
    display, validation of already-submitted ids) see everything.
    """
    sources = await data_sources.get_model_sources(region, user_id=user_id, is_admin=is_admin)
    entries = [_registry_entry(s) for s in sources if s.get("status") == "ready"]
    entries.sort(key=lambda entry: (entry["region"], entry["display_name"]))
    return entries


async def load_models_scored_with(
    dataset_id: str, *, user_id: str | None = None, is_admin: bool = False
) -> list[dict]:
    """The ready model sources that have data where an observation dataset does; none
    for a dataset the user cannot see."""
    observation = await data_sources.get_source(dataset_id)
    if observation is None or not data_sources.visible_to(observation, user_id):
        return []
    models = await load_model_registry(user_id=user_id, is_admin=is_admin)
    return [model for model in models if coverage.scored_together(observation, model)]


@dataclass(frozen=True)
class CatalogSnapshot:
    regions: tuple[dict, ...]
    models: tuple[dict, ...]
    observations: tuple[dict, ...] = ()

    def region(self, region_id: str | None) -> dict | None:
        if not region_id:
            return None
        wanted = region_id.strip().lower()
        for region in self.regions:
            if region["id"].lower() == wanted:
                return region
        return None

    def region_by_romp_name(self, romp_name: str | None) -> dict | None:
        if not romp_name:
            return None
        wanted = romp_name.lower()
        if wanted == "custom":
            return None
        for region in self.regions:
            if (region.get("romp_name") or "custom").lower() == wanted:
                return region
        return None

    def observation(self, dataset_id: str | None) -> dict | None:
        return next((source for source in self.observations if source["id"] == dataset_id), None)

    def models_for(self, dataset_id: str | None, region_id: str | None) -> list[dict]:
        """The forecast sources that can be scored against the chosen observations.
        Before any are chosen, the ones filed under the region."""
        dataset = self.observation(dataset_id)
        if dataset is None:
            return self.models_for_region(region_id)
        return [model for model in self.models if coverage.scored_together(dataset, model)]

    def models_for_region(self, region_id: str | None) -> list[dict]:
        if not region_id:
            return list(self.models)
        wanted = region_id.lower()
        return [model for model in self.models if (model.get("region") or "").lower() == wanted]


async def load_catalog(*, user_id: str | None = None) -> CatalogSnapshot:
    return CatalogSnapshot(
        regions=tuple(await region_catalog.list_regions()),
        models=tuple(await load_model_registry(user_id=user_id)),
        observations=tuple(await data_sources.get_obs_sources(user_id=user_id)),
    )
