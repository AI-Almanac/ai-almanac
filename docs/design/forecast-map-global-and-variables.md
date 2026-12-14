# Forecast maps after Phase 4: global views and new variables

Status: proposed (2026-12-04). Plans the phases after Phase 4 of
[forecast-map-rendering.md](forecast-map-rendering.md) and replaces its
Phase 5 and Phase 6 entries.

## Summary

- **Global rainfall data already exists, in the trajectory store.** Rollouts
  store the reduced daily `tp` on the model's native, global grid
  (`forecast_pipeline.py`, "Trajectory store"). Only *assembly* crops it to the
  job's bounds (`season_slice`). So a global rainfall map needs no new Modal
  output and no new upstream storage. It needs a map store built from the
  trajectory store, not from the job's outputs.
- **So "build at job completion" cannot make a global store.** A job's outputs
  are already cropped. Global stores have to be built where the trajectories
  are written: on Modal after a rollout, and in the local forecast
  environment. The "being prepared" state belongs to those stores.
- **The spike's global sizes are about 5× too optimistic.** It resampled the
  smooth Ethiopia field. Real `uint8` rainfall compresses only about 1.7×
  (Ethiopia: 137 KB raw → 80 KB). Realistic figures are in
  [Sizes](#sizes).
- **Most of the old Phase 5 is only needed for zoomable, full-resolution daily
  global playback.** A global overview at about 1° for daily frames, plus
  weekly totals at 0.25°, works with today's single-texture `FieldLayer`.
  It needs only longitude wrap. Viewport loading, an LRU cache, multiscale
  levels and a two-frame GPU ring can wait for a demonstrated need.
- **Onset maps are regional by construction.** Blends are trained against a
  region's observations and onset rule, so there is no global onset product.
  Retiring `/blend-forecast` therefore never pays off. Recommendation: keep
  it, and gzip it.
- **New variables are worth more now than global readiness.** They are
  useful at regional scale today, and every later renderer (particles,
  isolines) depends on them.

## Sizes

These are per model per issue date, as `uint8` codes, using the measured
1.7× gzip ratio. The tp store holds 45 lead days.

| Grid | Raw codes | Over the wire | GPU texture |
|---|---|---|---|
| India 0.25°, 45 daily frames | 0.68 MB | ~0.4 MB | 0.68 MB |
| Global 0.25°, 45 daily frames (level 0) | 46.7 MB | ~27 MB | 46.7 MB |
| Global 0.25°, 4 weekly totals | 4.2 MB | ~2.5 MB | 4.2 MB |
| Global 0.5°, 45 daily frames (level 1) | 11.7 MB | ~7 MB | 11.7 MB |
| Global 1°, 45 daily frames (level 2) | 2.9 MB | ~1.7 MB | 2.9 MB |

For a 26-date season:

| Store contents | Storage per model per season |
|---|---|
| Level 0 daily | ~700 MB |
| All four levels | ~940 MB |
| Overview only (1° daily + 0.25° weekly) | ~110 MB |

**Storage** cost is small either way (GCS standard, about $0.02/GB-month).

**Transfer** is the cloud cost that scales with use:
- Playing one model's season at level 0 moves about 700 MB.
- At internet egress (about $0.12/GB) that is about $0.08 per user per
  model-season.
- The overview moves about 110 MB.

**GPU memory.** WebGL2 guarantees 2048-texel textures and 256 array layers.
A 1440-wide global grid fits on every WebGL2 device. A 47 MB texture array is
fine on desktop GPUs, but heavy on phones and integrated graphics.

**Build time.** The spike measured about 10 s per global issue for level 0.
- With levels, that is about 13 s.
- For 26 dates that is about 6 min of CPU per model, serially.
- In parallel per issue on Modal, it adds seconds of wall time.

## Where each kind of store comes from

| Store | Built from | Scope | Built when | Written to |
|---|---|---|---|---|
| Regional rainfall (as built) | `{model}_season_forecast.nc` | job | first read (~100 ms) | `{job}/derived/maps/v1/raw/{model}/` |
| Onset (as built) | blend probabilities CSV | job | first read | `{job}/derived/maps/v1/onset/...` |
| **Global rainfall (new)** | stored trajectory, one issue date | model + init source + issue date | after the rollout that writes the trajectory, plus a one-off backfill | beside the trajectory store: `{store}/maps/v1/{model}/{init}/lead{N}d/{issue}/` |

Global stores are deterministic, like the trajectories they come from: a past
issue date's trajectory never changes. So each one is written once and shared
by every job and user of that model.

### Serving a global store through a job

The client should keep opening one store with an issue axis, as it does today.
The objects on storage are one store per issue date. The server bridges the
two as a **virtual job-scoped store**:

- **Route.** `GET /jobs/{id}/maps/v1/global/{model_id}/{key}`.
- **Metadata.** The server synthesizes the root and array metadata, with the
  issue axis set to the job's planned issue dates for that model.
- **Chunks.** It maps chunk key `tp/0/c/{i}/...` to issue date `i`'s store,
  key `tp/0/c/0/...`.
- **Missing dates.** An issue date whose store is missing returns 404. zarrita
  reads a missing chunk as fill value 0, which is nodata, so a failed rollout
  shows as an empty frame rather than an error.
- **Authorization.** It stays job-based. The job must be readable, and the
  issue date must be in its plan. There is no new public surface over the
  shared store.

The alternative is a model-scoped route outside jobs. That would need its own
authorization rule for shared data. See decision D3.

## Phase 5a: global overview (recommended first step, if global views are wanted)

Global daily rainfall at about 1° and weekly totals at 0.25°, on the globe and
in Mercator. It uses one texture per issue date, so no viewport loading.

| # | Work item | Size |
|---|---|---|
| 1 | Move the pure core (`encoding`, `variables`, `fields`, `writer`) to `packages/ai-almanac-tools`, so Modal's CPU image and the local forecast environment can build stores. Add `zarr` to those environments. The server keeps the shell (`service.py`). | S |
| 2 | `coarsen(field, factor)`: block mean over valid cells in physical units, then encode. Nodata only where every child is missing. A ragged last row or column (721 → 361) keeps its partial block. Category variables would take the mode, but none are global. | S |
| 3 | Trajectory adapter: one stored trajectory → `FieldSet`. Flip latitude to ascending, and roll 0–360° longitudes to −180–180° so the seam sits on the antimeridian. Set a `wraps: true` grid attr when `nx·dlon ≈ 360`. Reuse `regular_grid`; a model on a non-regular grid raises `IrregularGrid` and gets no global store. | S |
| 4 | Store levels as `tp/0`, `tp/1`, `tp/2`. Write each level's grid (`lon0, lat0, dlon, dlat, nx, ny`) in the variable group's attrs as a `levels` list, rather than one coordinate array per level. The client already models a `RegularGrid`. | S |
| 5 | Build hook: a CPU Modal function per newly rolled issue date, fanned out like `assemble_season_bundle`. Call the same function from `forecast_entrypoint` after a local rollout. Write the root `zarr.json` last, as today. | M |
| 6 | Backfill: a Modal entrypoint and a local CLI command that build stores for trajectories already stored. | S |
| 7 | "Being prepared" state. `GET /jobs/{id}/maps` lists a `global` entry per model, with a `ready` count of issue dates whose root marker exists. The map shows "Global map being prepared (12 of 26 dates)" until they are all ready. No new table: the marker is the state. | S |
| 8 | Virtual job-scoped route (above): metadata synthesis, key rewrite, plan check, and a 404 on a missing issue. Tests cover authorization for private, example and anonymous jobs, and the key mapping. | M |
| 9 | Storage reader for the trajectory-store root. Locally that is `cache_dir()/season-forecasts`. In the cloud it is the data bucket, so confirm that the Cloud Run service account can read its `season-forecasts/` prefix. Not verified here. | S |
| 10 | `FieldLayer` wrap: neighbour index `mod(i, nx)` when `wraps`, and a full-world mesh. Find out whether MapLibre 6 repeats custom layers per world copy. If it does not, draw the mesh at each visible world offset, or set `renderWorldCopies: false` on global views. | M |
| 11 | Client: open the global entry, choose the level (1° for daily, 0.25° for weekly), and default to the globe projection for a global view. `fieldStore` reads `levels` attrs and keeps accepting single-level stores. | M |
| 12 | Product placement in the workspace: a "Whole world" extent toggle on the rainfall map, rather than a new page (see D1). | S |

**Not in 5a:**
- **Poles.** Mercator ends at ±85.05°. MapLibre's globe draws its pole caps as
  plain colour, and a `projectTile` mesh in Mercator coordinates cannot reach
  past that latitude. The layer stays clipped at ±85°, the same as MapLibre's
  own raster layers. Filling the caps needs a separate globe-only polar mesh
  outside `projectTile`. That is size L and fragile across MapLibre releases.
  Revisit only for a polar product.
- **Regional grids that cross the antimeridian.** `select_lat_lon_bounds`
  already relabels longitudes into the region's convention, and no region
  crosses 180° today.

**Dependencies:**
- Decisions D1–D3.
- Item 1 comes before items 3–6.
- Item 9 needs the IAM check before cloud use.

**Rough size:** about 2 weeks.

**Rollback:** additive. New objects go under a new prefix, plus a new route
and a new optional `global` key in `/maps`. Previous code ignores all of
them. The Modal function deploys separately, and an older server never calls
it.

## Phase 5b: full-resolution zoomable global (defer until there is demand)

This phase gives 0.25° daily frames anywhere on the globe, loaded by viewport.
**Before committing to it, ask:**

- Who zooms into a place at 0.25° without running a regional forecast for it?
- A regional job already gives that resolution, plus a blend.

| # | Work item | Size |
|---|---|---|
| 1 | Level 0 and all intermediate levels in the global build. Builds grow from ~2 s to ~13 s per issue. | S |
| 2 | Chunking for partial reads. Today a chunk is `(1, all steps, 256, 256)`: 3 MB raw, so every tile brings all 45 days. Use Zarr sharding: shard `(1, steps, 256, 256)`, inner chunk `(1, 1, 256, 256)`. zarrita reads an inner chunk with an HTTP range request. | M |
| 3 | `Range` support on the store route. `Response(data)` ignores it today. Alternatively, a short-lived signed-URL redirect to GCS, which supports ranges natively (already noted in the main doc's "Cloud special case"). | M |
| 4 | Viewport loading. From the map's bounds and zoom, choose the level where one cell is about one screen pixel. Fetch the intersecting chunks, wrapped across the seam. Prefetch the next issue date. | M |
| 5 | One viewport texture, assembled from chunks with `texSubImage3D`, with one grid uniform for that window. Bilinear smoothing then crosses chunk seams without per-tile edge handling. Per-chunk textures and draws would break bilinear at every seam. | M |
| 6 | An LRU of decoded chunks by bytes, keyed `(variable, level, issue, chunk)`, with a budget of about 128 MB. This replaces today's count-based `MIN_CACHED_FRAMES`. | S |
| 7 | **Two-frame GPU ring** (frames A and B of the blend; re-upload one layer when playback crosses a step). Only if phones or integrated GPUs are targets (D5). On desktop, a viewport texture at the right level is already ≤ 15 MB. The ring makes every frame change an upload, and the regional onset playback gains nothing from it. | M |

**Rough size:** 3–4 weeks.

**Dependencies:**
- Phase 5a.
- A measured user need.

## Retiring `/blend-forecast` from the onset map: recommendation, don't

What the onset map reads from the JSON today, and what a store-only map would
need instead:

| Use | Needs | From the store? |
|---|---|---|
| Hover readout | probability per bin at a point | Yes, quantized to 0.4% steps (fine for display) |
| Cell inspector | per-issue series of exact probabilities | Only as quantized values; the inspector shows exact ones |
| CSV and Briefing Pack | exact probabilities, point ids | No. The main doc already keeps exports on exact values |
| Passed-onset grey (`consensusOnsetDay`) | every issue date's probabilities per point | Yes, but it means reading every issue's chunk first (it already does for issue playback) |
| Region context | region name and onset definition | **No.** Region descriptions are editable and read per request, so they cannot live in immutable store attrs |
| District sources (Ethiopia ADM3) | points with ids, no grid | **No.** These never get a store |

So retiring the route would still leave it in place for district sources,
exports and region context. The map would end up with two data paths instead
of one. The benefit was going to come from global grids. But onset is
regional: India's onset grid is 13×14 cells and the payload is about 100k
numbers.

**Do instead (size S):**
- Serve `/blend-forecast` gzipped. There is no `GZipMiddleware` today, and the
  derived JSON could be stored precompressed.
- Add a weak `ETag`. It cannot be `immutable`, because region context is read
  live.

**Revisit if:**
- onset grids pass about 50k cells (for example 0.25° India at about 15k is
  still fine); or
- the product gains a continental onset view.

## Phase 6: new variables

The trajectory store keeps reduced daily `tp` only (`_TRAJECTORY_ENCODING`).
Every new variable starts there. Phase 6 does not depend on Phase 5: regional
stores work as soon as the season file carries the variable.

### 6a. Variables in the trajectory store and season file

| # | Work item | Size |
|---|---|---|
| 1 | Choose the variables and their steps (D6, D7). | — |
| 2 | Rollout reduction writes each new variable to its own file beside the `tp` one, e.g. `{issue}.{var}.nc`. `_issue_date_from_name` already ignores such names, so `tp` lookups are unaffected. Do not add them to the `tp` file and bump `TRAJECTORY_CACHE_VERSION`: a bump invalidates every stored `tp` trajectory and forces GPU re-runs. `unstored_issue_dates` stays keyed on `tp`; new variables have their own "stored" check. | M |
| 3 | Backfill policy for past issue dates (D8). Without a backfill, new variables exist only for dates rolled out after the change. | — |
| 4 | Season assembly crops the new variables into the season bundle, as separate `{model}_{var}_season_forecast.nc` files. Scoring and the blend keep reading only `tp`, so previous code ignores the new files. | M |
| 5 | Variable registry entries and encodings. `t2m` as `uint16` linear over 180–340 K (steps under 0.01 K). `msl` as `uint16` 900–1100 hPa. `u`/`v` as `uint8` linear ±50 m/s (0.4 m/s steps, enough for particles). No `int8` is needed. | S |
| 6 | A generic raw adapter: `raw_forecast_fields` becomes per variable, driven by the registry, rather than `tp`-specific. | S |
| 7 | An `hour` step unit, in `MapVariable.step_unit` and in `fieldStore.parseDescriptor` (which rejects anything but day and week today). Playback labels read the step unit. | S |
| 8 | Client: the rainfall map becomes the "Forecast map", with a variable picker and colour maps and legends from descriptors. The component and copy are renamed accordingly. | M |
| 9 | Each new variable becomes a layer on the onset map: an entry in `MAP_OVERLAYS` (`web/src/lib/components/map-layers/overlays.ts`) naming its store variable per window length, its style and its reading. Forecast rainfall is the first entry. | S |

**Storage**, per variable per model per issue, global, float32 before
compression:

| Steps | Size |
|---|---|
| Daily, 45 days | ~190 MB |
| 6-hourly, 45 days | ~750 MB |
| 6-hourly to day 15, then daily (D7) | ~400 MB |

Assuming zlib roughly halves these, four variables for five models and 26
dates would be about 100–200 GB per season. That costs a few dollars a month.
Modal memory and write time are the tighter limits, so the assembly step must
keep streaming one slice at a time.

**Rough size:** 2–3 weeks.

**Dependencies:**
- D6–D8.
- A Modal deploy, separate from the server deploy.

### 6b. Isolines

| # | Work item | Size |
|---|---|---|
| 1 | In-shader contour lines for `uint16` fields: `fwidth` on the decoded value at `display.isolines.interval`. They can be drawn alone or over a fill. | S | On the onset map they are an `isolines` overlay style with its renderer in `overlayOnMap.ts`, and can take a slot of their own beside the one fill.
| 2 | Labelled contours: a worker runs marching squares on the CPU copy of the current frame and feeds MapLibre `line` and `symbol` layers. They are rebuilt per paused frame, not during playback. | M |

**Depends on:** 6a, with `msl` stored.

### 6c. Wind particles

| # | Work item | Size |
|---|---|---|
| 1 | Descriptor pairing (`kind: vector_u`, `pair: v10`). `fieldStore` loads both arrays of a pair together. | S |
| 2 | `ParticleLayer`, a `particles` overlay style: particle positions in a float texture, advected in a shader from bilinear `u`/`v` (time-blended like `FieldLayer`), and drawn as points. Trails come from an off-screen framebuffer that fades each frame. It must restore MapLibre's GL state (framebuffer, VAO, blend) exactly. | L |
| 3 | Particles in the globe projection. Advect in lon/lat and project with `projectTile`. Fading trails across the globe's horizon need care. | M |

**Depends on:** 6a, with `u`/`v` stored.

**A product caveat:** 6-hourly wind at lead day 30 has no skill as weather.
Animated particles that far out invite over-reading. Consider particles only
to the sub-daily horizon (D7), and weekly-mean flow beyond it.

### 6d. Anomalies (optional, ask first)

Rainfall relative to the model's own hindcast climatology is what seasonal
forecasters usually read. It needs a climatology per model, lead and calendar
day. The regional historical archives (`{year}.nc`) the blend trains on could
supply it for `tp` at regional scale. There is no global equivalent.

**Size:** M, regional `tp` only.

## Kept vector on purpose: confirmed

- **Expected onset** is a category. There is nothing to smooth, and nothing to
  blend between frames. The shader could take the argmax over a chunk's bins
  cheaply. But at 182 cells (India) the GPU buys nothing visible.
- **Shift vs previous issue** compares calendar-matched windows across issue
  dates (`windowDelta`). A shader would have to duplicate that calendar logic.
  It also cannot blend meaningfully between issue dates during playback.

**Revisit both** only together with the `/blend-forecast` trigger above: onset
grids past about 50k cells, or a continental onset view.

## Decisions for the user

| # | Decision | Affects | Recommendation |
|---|---|---|---|
| D1 | Which global views, for whom. A world overview for context (where the rain is, monsoon trough and ITCZ position)? Or zoomable global analysis? | 5a vs 5b | 5a only. Regional jobs cover zoomed-in use |
| D2 | Global overview resolution | 5a size, transfer | 1° daily, 0.25° weekly |
| D3 | Who may see global stores | 5a route | Through a readable job whose plan includes the date (no new public surface) |
| D4 | Cloud cost ceiling for map transfer (Cloud Run proxying GCS) | 5a/5b serving | Proxy is fine for the overview; signed-URL redirect only with 5b |
| D5 | Are phones or integrated GPUs targets? | 5b item 7 | No: drop the ring |
| D6 | Which variables first | 6a | Ask forecasters. Candidates for monsoon onset: 850 hPa wind (monsoon flow), `msl`, `t2m`, total column water vapour |
| D7 | Sub-daily steps and horizon | 6a storage, 6c | 6-hourly to day 15, daily after |
| D8 | Backfill new variables for past dates (GPU re-runs) or going forward only | 6a cost | Going forward, plus one backfilled season for demos |

## Recommended order

1. **Now (regional, about 1 day): gzip `/blend-forecast` and add an `ETag`.**
   Done (2026-12-07): `revalidated_json_response` in `compressed_json.py`
   gzips it for clients that accept gzip and answers a matching
   `If-None-Match` with a 304.
2. **Phase 6a (2–3 weeks), after D6–D8.** This is the most user value per
   week, and it unblocks 6b and 6c. Regional stores pick new variables up with
   no further map work beyond items 5–8.
3. **Phase 6b item 1 (in-shader isolines, S)**, as soon as `msl` is stored.
4. **Phase 5a (about 2 weeks), if D1 says a world overview is wanted.** It can
   run in parallel with 6a. The two only share the variable registry, and 5a
   needs only `tp`.
5. **Phase 6c (particles, 2–3 weeks)**, after `u`/`v` are stored.
6. **Phase 5b, 6b item 2 and 6d** only on demonstrated demand.
7. **Not planned:** pole caps, retiring `/blend-forecast`, and GPU expected
   onset and shift.
