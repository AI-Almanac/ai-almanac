# Forecast map rendering: quantized field stores and a GPU field layer

Status: proposed (2026-12-04)

## Goal

Render forecast fields the way windy.com or Tropical Tidbits do: smooth,
animated, and fast to scrub. The two products in scope are:

- probabilistic onset forecasts;
- raw forecast variables (daily rainfall today; temperature, pressure, wind
  and others later).

The design targets local deployments first. The cloud deployment is a special
case of the same code path.

### Decisions so far

| Question | Decision |
|---|---|
| Animation axes | **Both.** Lead days within one issue for raw variables. Issue to issue *and* lead bins within one issue for onset. |
| Variables | Only rainfall (`tp`) is stored today. The design must accommodate any gridded variable, including vector fields (wind) and contoured fields (pressure). |
| Spatial extent | Regional now. Global views must remain possible without redesign. |
| Smoothing | Toggleable in the UI. **Off** by default for onset probabilities, **on** for raw variables. |
| `/cog` tile route | Remove. It is unused (see Phase 0). |

## How it works today

### Server

- **Onset.** The blend writes `blended_forecast_probabilities.csv` (and the
  daily variant): one row per point and issue date (`modal/blending_app.py:3090`).
  - `GET /jobs/{id}/blend-forecast` reshapes it into nested JSON rounded to 3
    decimals, covering every issue date and every bin at once
    (`services/blend_forecast.py:113`, `routers/jobs.py:224`).
  - That payload is about 100k numbers, per the code comment.
- **Raw rainfall.** Each model publishes `{model}_season_forecast.nc` with
  `tp[time, day, lat, lon]` on its native grid, cropped to the study area, as
  the ensemble mean.
  - `GET /jobs/{id}/season-rainfall` returns one issue date with all models
    and four weekly totals as nested JSON.
  - Grids larger than `MAX_MAP_CELLS = 40_000` are block-averaged
    (`services/season_rainfall.py`).
- **Caching.** Both payloads go through `derived_outputs.load_or_build`, which
  builds on first read and stores the result under `{job}/derived/` through
  the storage abstraction (local disk or GCS).
- **Compression and HTTP caching.** There is no compression and no cache
  header on either route.

### Client

- Both maps draw **every grid cell as a GeoJSON polygon** in a MapLibre `fill`
  layer, with a colour string computed in JavaScript per cell
  (`BlendForecastMap.svelte:295`, `rainfall-map/season-rainfall.ts:45`).
- Any change to date, bin or mode rebuilds the FeatureCollection and calls
  `setData`. MapLibre then re-tiles every polygon in its worker.
- The onset map's 900 ms issue-date playback repeats that rebuild on every tick.
- Hover runs a linear scan over all points.
- There is no interpolation, and no client-side cache across mounts.

### The real bottleneck

The bottleneck is the render path, not the payload. Sizes are modest:

- A regional 0.25° grid with 46 lead days is about 165 KB (Ethiopia) to about
  720 KB (India) per issue date at one byte per cell.
- Onset data is smaller still.

## Design overview

```
 sources (read-only)                     map store (derived, versioned)              browser
 ───────────────────                     ──────────────────────────────              ───────
 {model}_season_forecast.nc ─┐
 blended_*_probabilities.csv ─┼─► FieldSource ─► encode ─► chunk ─► Zarr v3 ─► /maps route ─► FieldSource (TS)
 trajectory store (later)    ─┘   (adapter)     (pure)    (pure)   {job}/derived/      (auth,     │  chunk cache
                                                                  maps/v1/...          cache)     ▼
                                                                                         FieldLayer (WebGL2 custom layer)
                                                                                         ParticleLayer / isolines (later)
                                                                                         Playback controller
```

The pipeline has three parts:

1. **Adapters.** Each one turns a source into a plain `xarray.Dataset` of
   fields with dims `(issue, step, lat, lon)`. This is the only code that
   knows NetCDF season files, blend CSVs or the trajectory store.
2. **Pure core.** Quantization and chunk layout. Deterministic, I/O-free and
   unit-testable.
3. **Imperative shell.** Writes a Zarr v3 store key by key through
   `storage.write_derived`, then serves keys through one authorized route.
   - Nested derived names already work on both `LocalStorage` and
     `GCSStorage` (`services/storage.py:134`).
   - So local and cloud share one path.

### Why Zarr v3 rather than PNG frames or a custom binary format

The earlier sketch was one binary "frame stack" per issue date. That works for
regional rainfall. Multi-variable and global requirements change the answer.

| Need | Zarr v3 | PNG frames (windy-style) | Custom binary |
|---|---|---|---|
| Many variables per source | One array per variable in a group | One image set per variable, packing conventions per type | Reinvent a group/manifest |
| Global extent | Spatial chunks are tiles; multiscale levels are a convention | Needs a tile pyramid and a URL scheme | Reinvent chunking |
| 16-bit fields (pressure) | Native `uint16` | RGB packing; breaks texture filtering | Possible |
| Writing from Python | `xarray.to_zarr` with encoding | Pillow per frame | Hand-rolled |
| Debugging | `xr.open_zarr` on the derived directory | Image viewer only | None |
| Same bytes local and GCS | Yes: key → object | Yes | Yes |

**Costs of Zarr:**

- A JavaScript reader (`zarrita`) on the client.
- One object per chunk.
- For regional stores each chunk holds one issue date: all lead steps, whole
  domain. So a regional view still loads in **one request per issue date**,
  the same as the frame stack.
- Zarr v3 sharding can bundle chunks later if object counts matter on GCS.

**Not tiles.** Server-rendered tiles (TiTiler, COG) are rejected. They fix the
colour scale on the server, cost one tile fetch per frame during playback, and
cannot do client-side smoothing, thresholds or deltas.

## Store layout

Each source gets one store. For a job, the root is
`{job_id}/derived/maps/v1/{source}/`, where `source` is `raw/{model}` or
`onset/{model}/{resolution}` (a forecast view, e.g. `onset/weekly_model/weekly`).

```
maps/v1/raw/fuxi/                    group  attrs: {format: "almanac-fields/1", provenance}
  issue        int32 days-since-epoch  [issue]
  step         int16 lead offset       [step]        attrs: {unit: "day", labels?}
  lat, lon     float64                 [lat], [lon]  regular; attrs: {spacing}
  tp/                                  group  attrs: variable descriptor (below)
    0          uint8 [issue, step, lat, lon]  chunks (1, step, 256, 256)   full resolution
    1          uint8 ...                      2x coarsened (written only when the grid exceeds one chunk)
  tp_week/  ...                        derived weekly totals, step = week 1..4
  u10/, v10/, msl/, t2m/               later; same shape
```

- **Regional grids** (≤ 256×256 at 0.25°, which covers Ethiopia and India)
  produce one spatial chunk and a single level.
- **Global grids** (721×1440) produce 3×6 chunks at level 0 and multiscale
  levels down to a single chunk.
- Only level 0 is built until global views ship. The layout already has room
  for the other levels.

### Variable descriptors

Descriptors live in the store attrs. They are written from a server-side
registry, so the client stays generic: it never hard-codes per-variable
encodings.

As built, the registry is typed Python in
`src/ai_almanac/server/services/map_store/variables.py`, not YAML. Today it
holds `tp` (daily rainfall, lead days 1–45, day 0 excluded) and `tp_week`
(lead-week totals). The sketch below shows where it is headed:

```yaml
# illustrative
tp:
  label: Daily rainfall
  units: mm/day
  kind: scalar            # scalar | category | vector_u | vector_v
  encoding: {dtype: uint8, transform: sqrt, min: 0, max: 250, nodata: 0}
  display: {colormap: rainfall, smooth: true}
onset_prob:
  label: Chance of onset
  units: probability
  kind: scalar
  encoding: {dtype: uint8, transform: linear, min: 0, max: 1, nodata: 0}
  display: {colormap: plasma, smooth: false}
# Onset steps are lead bins with an open-ended last one: step {unit, values, open_ended: true}.
# The most likely window is not stored: the client derives it from the same chunk.
msl:
  label: Sea-level pressure
  units: hPa
  kind: scalar
  encoding: {dtype: uint16, transform: linear, min: 900, max: 1100, nodata: 0}
  display: {colormap: none, isolines: {interval: 4}, smooth: true}
u10: {kind: vector_u, pair: v10, encoding: {dtype: int8, transform: linear, min: -50, max: 50}}
```

### Quantization

All quantization lives in the pure core:

```python
def encode(values: np.ndarray, enc: Encoding) -> np.ndarray:
    """Map physical values to integer codes; code `enc.nodata` marks missing cells."""
    unit = enc.forward(np.clip(values, enc.min, enc.max))        # 0..1 after the transform
    codes = np.rint(unit * (enc.levels - 2)) + 1                  # reserve 0 for nodata
    return np.where(np.isnan(values), enc.nodata, codes).astype(enc.dtype)
```

- **Rainfall** uses `sqrt`. One byte keeps steps of about 0.004 mm near 0 and
  about 2 mm at 250 mm/day. A linear byte scale would erase light rain.
- **Probabilities** use a linear byte: steps of about 0.4%, finer than the
  current 3-decimal rounding for display purposes.
- **Pressure** needs `uint16` so that isolines do not stair-step.
- **Tests** assert round-trip error bounds per encoding, as behaviour rather
  than internal state.
- **Display only.** Quantized stores feed the map. CSV and Briefing Pack
  exports and the cell inspector keep reading exact values.

## Serving

Three routes (Phases 2 and 4, as built):

- `GET /jobs/{id}/maps` lists a complete job's stores as `{raw, onset}`.
  - `raw` entries have a `model_id`; `onset` entries have the forecast view's
    `model` and `resolution`. Day-level views stay behind
    `enable_day_level_blend`.
  - Each entry has its variables and a `url` that the client opens as the
    store root. The client never builds store URLs itself.
- `GET /jobs/{id}/maps/v1/raw/{model_id}/{key:path}` and
  `GET /jobs/{id}/maps/v1/onset/{model}/{resolution}/{key:path}` serve one
  Zarr object from `storage.read_derived(job_id, "maps/v1/{source}/{key}")`.
  - The format version is part of the URL, so a new store version never
    collides with cached objects.
  - A key with an empty, `.` or `..` segment is a 404.
  - A source that cannot be gridded (district centroids) or read is a 422.
- **Onset grids.** The blend CSV's points are placed on the lattice their
  smallest coordinate gap implies. Points off that lattice, or filling less
  than 1/16 of its bounding box, raise `IrregularGrid`, so district sources
  stay vector areas. A row or column with no points at all cannot be seen
  from the points alone and would double the inferred cell size; country
  masks do not leave such gaps in practice. The store's root attrs carry the
  `onset_threshold`.

- **Authorization.** It goes through the same job authorization as every job
  route. Private jobs stay private; example jobs stay public.
- **Building.** The instance that publishes a job's outputs
  (`artifacts.publish_pending`) builds its stores in the background
  (`map_store/map_builds.py`); a store that build has not reached is built on
  its first read instead. Deleting a job waits out its running build.
  - Its root `zarr.json` is written last, so its presence marks a complete
    store.
  - A build and first reads in one process wait on one lock for each store.
    Duplicate builds across instances are rare, and harmless: the output is
    deterministic and each object is written atomically.
  - Reads of a complete store go straight to storage, without looking up the
    job's outputs.
  - An India-size season (32 issues × 46 days, 104 MB uncompressed) takes
    about 1.8 s locally, mostly reading the season file; encoding is about
    130 ms. Built at publication, the first map read takes about 5 ms.
- **Compression.** Chunks use the Zarr `gzip` (or `zstd`) codec, so there is
  no transport compression to configure.
  - Metadata is small JSON.
  - The paths are versioned, so responses carry
    `Cache-Control: private, max-age=31536000, immutable`.
- **Cloud special case.** Cloud Run proxies GCS reads at first. If bandwidth
  or latency matters, the route can return a short-lived signed URL redirect
  instead. The redirect changes only the shell; the store layout stays the
  same.
- **Rollback.** New derived files and a new route only. There is no migration
  and no change to the Modal jobs. Previous code ignores `maps/v1/`. The old
  JSON routes stay until the new maps replace them, then retire together with
  `MAX_MAP_CELLS` and the GeoJSON cell builders.

## Client

New module `web/src/lib/map-fields/`:

### `fieldSource.ts`

- Opens a store with `zarrita`, reads descriptors, and fetches chunks for a
  given issue, level and viewport.
- Keeps an LRU of decoded chunks.
- Exposes `valueAt(lon, lat, step)` from the CPU copy for hover readouts. That
  is O(1), replacing today's linear scan.

### `FieldLayer.ts`

A MapLibre `CustomLayerInterface` that uses WebGL2.

- **Textures.**
  - Chunk data is uploaded as an integer texture array: `R8UI` or `R16UI`,
    one layer per step.
  - Colour maps are 1-D lookup textures.
- **Manual bilinear filtering** with `texelFetch`, rather than hardware
  `LINEAR`:
  - It works for `uint16` too (integer textures are not filterable).
  - It renormalizes weights over *valid* neighbours, so coasts and missing
    cells do not bleed into "dry" or "zero".
  - The smoothing toggle switches between bilinear and nearest. Category
    variables are always nearest.
  - Smoothed, a field with an area outline is clipped to it: the onset and
    rainfall maps rasterize the region's country border (`adm0`) into a coverage texture over
    the field's extent (`areaMask.ts`, loaded once per region by
    `regionArea.svelte.ts`), and the field fills it from the nearest
    cells. Coarse cells (India's 2° onset grid) rarely follow a coastline, so
    their own edges would draw a staircase. Without an outline, the smoothed
    field stops at its cells' edges.
- **Interpolate values, then colour.** This is correct for diverging and
  thresholded scales. Interpolating colours is not.
- **Projection.** Each fragment computes latitude from Web Mercator y
  (`lat = atan(sinh(π(1 − 2y)))`) and samples by latitude. A plain image quad
  would misplace northern cells.
  - Computing lat/lon per fragment also makes MapLibre's globe projection an
    extension, not a rewrite.
  - The globe is the natural home for global views.
- **Time blending.** `mix(frameA, frameB, t)` between adjacent steps during
  playback only. Paused frames always show real data.
- **Onset delta mode.** Computed in the shader from two issues' textures. No
  server product is needed.

```glsl
float field(float layer) {                     // valid-weighted bilinear in data space
  vec2 p = dataCoord(lonLatAt(fragMerc)) - 0.5;
  ivec2 i = ivec2(floor(p)); vec2 f = fract(p);
  vec4 v = vec4(texel(i, layer), texel(i + ivec2(1,0), layer),
                texel(i + ivec2(0,1), layer), texel(i + ivec2(1,1), layer));
  vec4 w = vec4((1.-f.x)*(1.-f.y), f.x*(1.-f.y), (1.-f.x)*f.y, f.x*f.y) * valid(v);
  return dot(decode(v), w) / max(dot(w, vec4(1)), 1e-6);
}
```

### Later renderers on the same `fieldSource`

- **`ParticleLayer.ts`.** GPU particle advection from paired `u` and `v`
  textures, the windy-style wind animation.
- **Isolines.** In the field shader (`fwidth`-based contour lines) for
  pressure and geopotential. An optional worker running marching squares can
  produce labelled contours.

### `playback.svelte.ts`

- A `requestAnimationFrame` timeline over one axis: lead step or issue date.
- Speed control.
- Prefetches the next issue's chunks.
- Replaces the onset map's `setInterval`.

### Component changes

- **Rainfall map.** `SeasonRainfallMap` moves onto `FieldLayer` and gains
  lead-day playback.
- **Onset map, grid sources.** `BlendForecastMap` uses `FieldLayer` with a
  Cells/Smooth toggle (default Cells) and both playback axes.
- **Onset map, district areas** (Ethiopia ADM3). These are polygons, not a
  grid, so they stay a vector `fill` layer. Colours update through numeric
  feature-state and a GPU `interpolate` expression instead of rebuilding
  GeoJSON.
- **Exports.** The PNG and Briefing Pack capture the shared WebGL canvas, so
  the custom layer is included without changes.

## Upstream: more variables in the trajectory store

The store keeps reduced daily `tp` only. The map pipeline does not depend on
that: adapters hand the core any `(issue, step, lat, lon)` dataset.

Adding variables is a separate decision about the trajectory store. It needs
three things:

- the variable list;
- sub-daily steps for phenomena such as wind and pressure, which are 6-hourly
  in most models;
- the storage budget. One global 0.25° float32 field is about 4 MB per step,
  so 45 days at 6-hourly is about 720 MB per variable per issue.

When it happens, `step` carries hours instead of days, and a trajectory-store
adapter builds shared, model-scoped map stores. These follow the region-free
store, rather than being per job.

## Phases

0. **Remove the `/cog` tile route.**
   - `routers/tiles.py`, its mount and exception handlers in `app.py`, and the
     `titiler-core` dependency (via `pixi remove`).
   - Regenerate the API types.
1. **Spike.**
   - Write one quantized Zarr v3 store from a real India season file.
   - Read it with `zarrita`, confirming codec support for gzip or zstd and
     sharding.
   - Draw one frame with a minimal `FieldLayer` on MapLibre 6, with Mercator
     correction.
   - Measure store size, load time and frame time against today's routes.
2. **Server map store for raw rainfall.** Done (2026-12-04); building at
   publication added 2026-12-07.
   - Variable registry, encodings, chunk layout and season-file adapter.
   - Build at completion and on first read; the `/maps` route.
   - Tests:
     - encoding round-trip bounds;
     - nodata handling;
     - weekly totals that match `weekly_totals`;
     - route authorization for private, example and anonymous access.
3. **Client field layer.**
   - `fieldSource`, `FieldLayer` and playback.
   - Smoothing toggle and hover readout.
   - Move `SeasonRainfallMap`, then retire `/season-rainfall`.
4. **Onset.** Server stores and the "By window" GPU view done (2026-12-04).
   - As built: `BlendForecastMap` draws the selected window's chance from the
     onset store with `FieldLayer`, one frame per issue date
     (`binAcrossIssues`), so issue playback blends forecasts. Cells whose onset
     has passed are muted in the frames (`muteCells`): the field layer draws
     them in the passed grey, smoothed along with the rest. The vector cells
     stay, transparent, for hover, clicks, outlines and the inspector.
     Shading toggles Cells (default) and Smooth.
   - "Play windows" plays the onset windows within one issue date on the field
     layer (the store's chunk as is), so both playback axes blend.
   - Vector cells and district areas are drawn once per payload and recoloured
     with feature state, so stepping never re-tessellates district polygons.
   - Kept vector on purpose: expected onset is a category (nothing to smooth or
     blend), and shift vs previous is calendar-matched across issue dates
     (`windowDelta`), which a shader would have to duplicate.
   - `/blend-forecast` still feeds hover, the inspector, exports and region
     context. Replacing it from the store pays off only with global grids, so it
     moves to Phase 5.
   - Blend-CSV adapter. Parse points into a regular grid at the boundary, and
     raise if the points are irregular, so district sources stay vector.
   - Probability variable (the most likely window is derived on the client),
     shader delta, both playback axes.
   - `BlendForecastMap` grid mode.
   - Feature-state fix for district areas.
   - Then retire `/blend-forecast`'s map use. Keep its CSV paths.
5. **Global views** and 6. **New variables** are planned in
   [forecast-map-global-and-variables.md](forecast-map-global-and-variables.md).
   - Global stores come from the trajectory store, which is already global,
     rather than from a job's cropped outputs.
   - A 1° overview comes first. Full-resolution viewport loading waits for
     demand.
   - New variables are recommended ahead of global views.
   - `/blend-forecast` stays.

## Spike results (2026-12-04)

### Source data

No India season file exists locally. The spike used a real Ethiopia season
file: 8 issues × 46 days × 49×61 at 0.25°. It also resampled that file to
India size (125×121) and to global size (721×1440) to measure.

Resampling smooths the field, so the India and global sizes are optimistic.
Real rainfall compresses about 1.7× (the Ethiopia row), so a real global issue
is closer to 27 MB than 5 MB. Revised sizes are in
[forecast-map-global-and-variables.md](forecast-map-global-and-variables.md#sizes).

### Per issue, one model, gzip level 6

| Grid | All 46 daily frames | 4 weekly totals | Today's weekly JSON (raw / gzipped) |
|---|---|---|---|
| Ethiopia 49×61 (real) | 80 KB | 17 KB | 199 KB / 22 KB |
| India-sized 125×121 (resampled) | 300 KB | 63 KB | 315 KB / 68 KB |
| Global 721×1440 (resampled) | 250 KB per 256² chunk; 41 MB store | — | 21 MB / 1.9 MB |

### Findings

- **Quantization error** (square-root `uint8`): at most 0.53 mm per day
  (scale maximum 250) and 2.6 mm per week (scale maximum 1000).
- **Weekly totals transfer about the same as gzipped JSON.** The gain is the
  46 daily frames for the price of today's 4 weekly totals, and no
  JSON-to-polygon work. That confirms the render path, not transfer, was the
  bottleneck.
- **Compression barely helps.** Ensemble-mean rainfall in `uint8` compresses
  only about 1.7× with gzip, zstd or blosc-bitshuffle.
  - A frame-to-frame delta then gzip is about 45% smaller.
  - zarrita has a `delta` codec, but zarr-python 3.4 does not ship one.
  - PNG per frame is about 25% smaller but needs one request per frame.
  - **Decision:** plain gzip for now.
- **Build time.** Encoding and writing take about 30 ms for Ethiopia, about
  130 ms for India size, and about 10 s for one global issue. Global builds
  belong at completion, not on first read.
- **Server dependency.** `zarr` is not in the server's Pixi environments.
  Phase 2 must run `pixi add --pypi zarr`. The spike used the analysis
  managed environment.
- **zarrita 0.7.7 works.**
  - It reads the xarray and zarr-python v3 store over `FetchStore`.
  - Loading one issue (46 frames) takes about 50 ms locally.
  - Gzip is native; zstd, blosc and lz4 load on demand as wasm; sharding is
    supported.
  - `FetchStore` needs an absolute URL.
- **The WebGL field layer works on MapLibre 6**, in both Web Mercator and
  globe, from one shader.
  - It uses the `shaderData.vertexShaderPrelude` + `projectTile` path with
    `defaultProjectionData`, on a 64×64 subdivided mesh in Mercator 0–1
    coordinates.
  - Do not use `modelViewProjectionMatrix` with Mercator 0–1 coordinates.
    Since v5 that matrix expects world (pixel-scaled) coordinates, so the
    geometry lands off-screen.
- **Smoothing behaves as intended.**
  - Smooth mode (valid-weighted bilinear) gives a continuous field and stops
    at the data's edge.
  - Cells mode shows crisp, square 0.25° cells. Latitude is computed per
    pixel, so cells stay aligned across India's 6–37°N span.
  - Bilinear shows faint diamond artefacts at 0.25°. Bicubic is a possible
    later refinement.
- **Rendering cost is negligible.**
  - On the India-sized grid at 2048×1454 device pixels: about 0.3 ms per
    frame in cells mode and about 0.6 ms smoothed, against about 0.3 ms for
    the basemap alone.
  - Measured with `map.redraw()` + `gl.finish()`. The preview pane throttles
    `requestAnimationFrame` to about 1 Hz, so its frame rate is not
    meaningful.
  - Playback time advances correctly, with frames blended in between.
- **Svelte 5 pitfall.**
  - `$effect(() => layer?.setView({ frame, smooth }))` never re-runs. While
    `layer` is still undefined, optional chaining skips evaluating the
    argument, so the effect records no dependencies.
  - Read the reactive values first, then make the call.
- **Things the real layer needs.**
  - Insert it below the basemap's symbol layers (`beforeId`) so place labels
    stay readable.
  - Bind `null` as the vertex array (VAO) before setting attributes, so
    MapLibre's VAO is not modified.
  - Resolve store URLs to absolute ones for `FetchStore`.
- **A data artefact to check separately.** The local Ethiopia season file
  (agent-workspace data directory) has a sharp rectangular step in rainfall
  near 40°E and 10.75°N. That points to how the file was assembled, not to the
  renderer.

## Risks and open items

- **`zarrita` codec and v3 sharding support** needs confirming in the spike,
  before Phase 2 commits to a codec.
- **MapLibre 6 custom-layer projection hooks** for globe: confirm the shader
  prelude and projection data API before Phase 5.
- **WebGL2 is required.** Integer textures and texture arrays need it. That is
  acceptable for current browsers; the fallback is the existing vector path.
- **Basemaps are online-only** (CARTO, OpenFreeMap). For local-first and
  offline use, a bundled basemap is a related but separate piece of work.
