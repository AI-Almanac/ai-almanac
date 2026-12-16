<script lang="ts">
	import { failureMessage } from '#lib/api/core.js';
	/**
	 * Where the blend beats climatology, per grid point or administrative area.
	 *
	 * The pooled table above says whether the blend wins on average; this says
	 * where. It reads the blend's per-grid-point summary, which nothing consumed
	 * before, and colors each point by its skill against the same Traditional
	 * Climatology baseline the table uses, so a number means the same thing in both.
	 */
	import { untrack } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import '#lib/maplibre-worker.js';
	import {
		BASEMAP_STYLES,
		COMMON_BASEMAPS,
		isDarkBasemap,
		mapCredit,
		type BasemapStyleId
	} from '#lib/basemaps.js';
	import { BoundaryLayers } from '#lib/components/metric-map/boundaries.svelte.js';
	import { LIGHT_TILE_BOUNDARY_STYLES } from '#lib/components/metric-map/constants.js';
	import type { MapImageText } from '#lib/components/metric-map/exportImage.js';
	import MapExportButton from '#lib/components/metric-map/MapExportButton.svelte';
	import { titledMap, type AreaExportContext } from '#lib/components/metric-map/exportTitle.js';
	import type { MapInitialView } from '#lib/components/metric-map/initialView.js';
	import {
		getBlendCellMetrics,
		type BlendCellMetrics,
		type BlendModel,
		type SkillLayer
	} from '#lib/api/index.js';
	import { getRegionBoundary } from '#lib/api/regions.js';
	import SegmentedTabs, { type SegmentedTabOption } from '#lib/components/SegmentedTabs.svelte';
	import { interpolateStops } from '#lib/components/metric-map/gridData.js';
	import { formatSkillValue } from '#lib/skill-series.js';
	import {
		SKILL_STOPS,
		buildAreaSkillCells,
		buildSkillCells,
		centredAreaCount,
		featureBounds,
		isAreaMetric,
		lowCountPoints as countLowPoints,
		shareBeatingBaseline,
		skillBounds
	} from './blend-skill-map';
	import { DEFAULT_BLEND_MODEL, blendLabel } from './blend-summary';

	// revision changes when the job's results grow, which reloads the map in place.
	type Props = {
		jobId: string;
		revision?: string;
		/** How the map opens; read once. Left out, the map opens as it always has. */
		initialView?: MapInitialView;
		/** Offers "Export map", and names the areas the blend was limited to. */
		exportContext?: AreaExportContext;
	};
	let { jobId, revision = '', initialView, exportContext }: Props = $props();

	const opening: MapInitialView = untrack(() => initialView) ?? {};
	const basemapChoices = opening.shortBasemapList ? COMMON_BASEMAPS : BASEMAP_STYLES;

	const SOURCE = 'blend-skill';
	const FILL_LAYER = 'blend-skill-fill';
	const LINE_LAYER = 'blend-skill-outline';
	const MARKER_LAYER = 'blend-skill-markers';

	let mapHost = $state<HTMLDivElement | null>(null);
	let map: maplibregl.Map | null = null;
	let mapReady = $state(false);
	let appliedBasemap: BasemapStyleId | null = null;
	/** The blend the camera is currently framed on; null means it needs fitting. */
	let fittedJob: string | null = null;

	// Dark, as the benchmark and forecast maps are: the diverging scale's midpoint is
	// near-white, which reads as neutral against dark but disappears against light.
	let basemap = $state<BasemapStyleId>(opening.basemap ?? 'carto-dark');
	let metrics = $state<BlendCellMetrics | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);
	let requested = $state<string | null>(null);
	/** Remembered per blend job, so opening another job starts on the default blend. */
	let modelChoice = $state<{ jobId: string; model: BlendModel } | null>(null);
	/** ADM3 outlines for named areas; null draws them as centroid squares instead. */
	let boundaries = $state<GeoJSON.FeatureCollection | null>(null);
	/** Areas with no matching outline, drawn as markers at their centroid. */
	let centredAreas = $state(0);
	/** The basemap style never arrived; the frame would otherwise be silently blank. */
	let stalled = $state(false);
	let styleTimer: ReturnType<typeof setTimeout> | null = null;

	let hover = $state<{
		skill: number;
		observations: number | null;
		lat: number;
		lon: number;
		name: string | null;
		clipped: boolean;
		x: number;
		y: number;
	} | null>(null);

	const grids = $derived<SkillLayer[]>(
		metrics ? (metrics.grids.length ? metrics.grids : metrics.areas) : []
	);
	const grid = $derived<SkillLayer | null>(
		grids.find((g) => g.metric === requested) ?? grids[0] ?? null
	);
	const options = $derived<SegmentedTabOption[]>(
		grids.map((g) => ({ value: g.metric, label: g.label }))
	);
	const model = $derived<BlendModel>(
		modelChoice?.jobId === jobId ? modelChoice.model : DEFAULT_BLEND_MODEL
	);
	const modelOptions = $derived<SegmentedTabOption[]>(
		(metrics?.available_models ?? []).map((m) => ({ value: m, label: blendLabel(m) }))
	);
	const shownBlend = $derived(metrics ? blendLabel(metrics.blend_model).toLowerCase() : 'blend');
	const share = $derived(grid ? shareBeatingBaseline(grid) : null);
	const extent = $derived(grid?.scale_max_abs ?? 0);
	const lowCountPoints = $derived(
		grid && metrics ? countLowPoints(grid, metrics.min_observations) : 0
	);
	const byArea = $derived(grid != null && isAreaMetric(grid));
	const unitWord = $derived(byArea ? 'areas' : 'points');

	const outlines = new BoundaryLayers(
		() => map,
		() => metrics?.region_id ?? undefined,
		LIGHT_TILE_BOUNDARY_STYLES
	);
	if (opening.boundaries) outlines.visibleLevels = new Set(opening.boundaries);

	function basemapUrl(): string {
		return (BASEMAP_STYLES.find((s) => s.id === basemap) ?? BASEMAP_STYLES[0]).url;
	}

	// The scale's midpoint is near-white, so on a host's light tiles a neutral cell
	// is told from the land by a firmer edge that holds at every zoom.
	const edgedForLightTiles = $derived(Boolean(opening.basemap) && !isDarkBasemap(basemap));
	const outlineColor = $derived(
		edgedForLightTiles
			? 'rgba(45,55,65,0.5)'
			: isDarkBasemap(basemap)
				? 'rgba(255,255,255,0.25)'
				: 'rgba(0,0,0,0.2)'
	);
	const outlineWidth = $derived(edgedForLightTiles ? [4, 0.4, 8, 0.9] : [4, 0, 8, 0.6]);

	function renderCells(fit: boolean) {
		if (!map || !mapReady || !grid || !metrics) return;
		const geojson = isAreaMetric(grid)
			? buildAreaSkillCells(grid, boundaries, { minObservations: metrics.min_observations })
			: buildSkillCells(grid, {
					minObservations: metrics.min_observations,
					cellSizeDeg: metrics.cell_size_deg
				});
		centredAreas = centredAreaCount(geojson);
		const existing = map.getSource(SOURCE) as maplibregl.GeoJSONSource | undefined;
		if (existing) {
			existing.setData(geojson);
		} else {
			map.addSource(SOURCE, { type: 'geojson', data: geojson });
			map.addLayer({
				id: FILL_LAYER,
				type: 'fill',
				source: SOURCE,
				paint: { 'fill-color': ['get', 'color'], 'fill-opacity': ['get', 'opacity'] }
			});
			map.addLayer({
				id: LINE_LAYER,
				type: 'line',
				source: SOURCE,
				paint: {
					'line-color': outlineColor,
					// Cell borders would swamp the fills when zoomed out.
					'line-width': ['interpolate', ['linear'], ['zoom'], ...outlineWidth]
				}
			});
			// Fill and line layers ignore points, so unmatched areas need their own layer.
			map.addLayer({
				id: MARKER_LAYER,
				type: 'circle',
				source: SOURCE,
				filter: ['==', ['geometry-type'], 'Point'],
				paint: {
					'circle-color': ['get', 'color'],
					'circle-opacity': ['get', 'opacity'],
					'circle-radius': ['interpolate', ['linear'], ['zoom'], 4, 3, 8, 7],
					'circle-stroke-color': outlineColor,
					'circle-stroke-width': 1
				}
			});
			// The cells were just added, so outlines shown from the start go on top of them.
			untrack(() => {
				outlines.clearFromMap();
				outlines.reloadVisible();
			});
		}
		if (fit) {
			const bounds = isAreaMetric(grid)
				? featureBounds(geojson)
				: skillBounds(grid, metrics.cell_size_deg);
			if (bounds) map.fitBounds(bounds, { padding: 24, duration: 0 });
		}
	}

	function selectModel(value: string) {
		const chosen = metrics?.available_models.find((m) => m === value);
		if (chosen) modelChoice = { jobId, model: chosen };
	}

	/**
	 * Reload when the selected job or blend changes; the component is reused across
	 * jobs. Switching blend within a job keeps the current map, metric and outlines
	 * on screen until the new values arrive, so the camera and basemap stay put.
	 */
	$effect(() => {
		const id = jobId;
		const blend = model;
		void revision;
		const sameJob = untrack(() => metrics?.job_id === id);
		let cancelled = false;
		loading = true;
		error = null;
		if (!sameJob) {
			metrics = null;
			requested = null;
		}
		getBlendCellMetrics(id, blend)
			.then((result) => {
				if (cancelled) return;
				metrics = result;
				if (sameJob) return;
				boundaries = null;
				if (result.areas.length && result.region_id) void loadBoundaries(result.region_id);
			})
			.catch((e) => {
				if (!cancelled) {
					error = failureMessage(e);
				}
			})
			.finally(() => {
				if (!cancelled) loading = false;
			});
		return () => {
			cancelled = true;
		};
	});
	/** Outlines for named areas. A failure leaves centroid squares rather than an error. */
	async function loadBoundaries(regionId: string) {
		try {
			const { geojson } = await getRegionBoundary(regionId, 'adm3');
			if (isFeatureCollection(geojson)) boundaries = geojson;
		} catch {
			boundaries = null;
		}
	}
	function isFeatureCollection(value: unknown): value is GeoJSON.FeatureCollection {
		return (
			typeof value === 'object' &&
			value != null &&
			(value as { type?: unknown }).type === 'FeatureCollection' &&
			Array.isArray((value as { features?: unknown }).features)
		);
	}

	/**
	 * Build the map when its host element appears, not on mount.
	 *
	 * The host sits behind an {#if} that is false while the fetch is in flight, so
	 * during onMount it does not exist yet — constructing the map there leaves a
	 * blank frame forever, because nothing retries once the element arrives.
	 *
	 * basemapUrl() is read untracked: this effect must depend on the host alone, or
	 * changing the basemap would tear the whole map down and rebuild it.
	 */
	$effect(() => {
		const host = mapHost;
		if (!host) return;

		const instance = new maplibregl.Map({
			container: host,
			style: untrack(() => basemapUrl()),
			center: [20, 10],
			zoom: 1.5,
			attributionControl: false
		});
		map = instance;
		appliedBasemap = untrack(() => basemap);
		// A new map opens at the default camera, so it must refit even for a blend
		// that an earlier instance had already framed.
		fittedJob = null;
		instance.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
		// The basemaps are CARTO/OSM, whose licences require the credit.
		instance.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
		/**
		 * 'style.load', not 'load': the cells are local data and must not wait on the
		 * basemap. 'load' only fires once the whole first render completes, including
		 * the basemap's sprites and glyphs, so one stalled third-party request leaves
		 * the frame blank with no error — indistinguishable from a blend with no
		 * points. 'style.load' is the documented point at which sources and layers
		 * can be added, and it depends only on the style JSON.
		 *
		 * Only the flag is set here; the redraw effect below owns every render.
		 */
		instance.on('style.load', () => (mapReady = true));
		// A style that never arrives leaves the same empty frame, so name it.
		instance.on('error', (event: { error?: { message?: string } }) => {
			if (!mapReady) error = event.error?.message ?? 'The map could not be loaded.';
		});
		// Nothing above guarantees an error on a request that merely hangs.
		styleTimer = setTimeout(() => {
			if (!mapReady && !error) stalled = true;
		}, 10_000);

		const showHover = (event: maplibregl.MapLayerMouseEvent) => {
			const feature = event.features?.[0];
			if (!feature) return;
			const p = feature.properties as {
				skill: number;
				observations: number | null;
				lat: number;
				lon: number;
				name: string | null;
				clipped: boolean;
			};
			hover = {
				skill: Number(p.skill),
				observations: p.observations == null ? null : Number(p.observations),
				lat: Number(p.lat),
				lon: Number(p.lon),
				name: p.name == null || p.name === 'null' ? null : String(p.name),
				// maplibre serializes feature properties, so booleans arrive as strings.
				clipped: String(p.clipped) === 'true',
				x: event.point.x + 14,
				y: event.point.y - 8
			};
		};
		instance.on('mousemove', FILL_LAYER, showHover);
		instance.on('mouseleave', FILL_LAYER, () => (hover = null));
		instance.on('mousemove', MARKER_LAYER, showHover);
		instance.on('mouseleave', MARKER_LAYER, () => (hover = null));

		// The panel column changes width as the chat rail collapses.
		const observer = new ResizeObserver(() => instance.resize());
		observer.observe(host);

		return () => {
			if (styleTimer) clearTimeout(styleTimer);
			styleTimer = null;
			observer.disconnect();
			instance.remove();
			if (map === instance) {
				map = null;
				mapReady = false;
				stalled = false;
			}
		};
	});

	// Redraw on metric or blend change, refitting only when the blend changed —
	// every metric shares one grid, so switching metric must not move the camera.
	$effect(() => {
		if (!grid || !metrics || !mapReady) return;
		// Outlines arriving after the first draw reframe once, onto the polygons.
		const frame = `${metrics.job_id}:${boundaries ? 'outlines' : 'centroids'}`;
		const fit = fittedJob !== frame;
		renderCells(fit);
		if (fit) fittedJob = frame;
	});

	// Only restyle on an actual change. The map is built with the current basemap
	// already applied, so without this guard the effect's first run would tear the
	// style down and re-add the cell layers for the style they already match.
	$effect(() => {
		const next = basemap;
		if (!map || !mapReady || appliedBasemap === next) return;
		appliedBasemap = next;
		map.setStyle(basemapUrl());
		// setStyle discards the cell layers, so re-add them once the new style parses.
		map.once('style.load', () => renderCells(false));
	});

	const legendStops = [0, 0.25, 0.5, 0.75, 1].map((t) => interpolateStops(SKILL_STOPS, t));

	// Only exported once both have loaded; the button is disabled until then.
	function exportText(shown: SkillLayer | null, loaded: BlendCellMetrics | null): MapImageText {
		const blend = blendLabel(loaded?.blend_model ?? DEFAULT_BLEND_MODEL);
		return {
			...titledMap(`${shown?.label ?? ''} against Traditional Climatology — ${blend}`, [
				exportContext?.area
			]),
			legend: {
				stops: legendStops,
				low: `−${formatSkillValue(extent)} (worse)`,
				high: `+${formatSkillValue(extent)} (better)`,
				note: [
					lowCountPoints > 0 && loaded
						? `Faded below ${loaded.min_observations} forecast cases`
						: '',
					(shown?.clipped ?? 0) > 0 ? 'Points beyond the scale take its end colour' : ''
				]
					.filter(Boolean)
					.join(' · ')
			},
			credit: mapCredit(basemap, outlines.visibleLayers.length > 0)
		};
	}
</script>

<section
	class="skill-map"
	aria-label={`Blend skill by ${byArea ? 'area' : 'grid point'}`}
	data-tour="blend-maps"
>
	<div class="map-topline">
		<h3>{byArea ? 'By area' : 'By grid point'}</h3>
		<div class="map-choices">
			{#if modelOptions.length > 1}
				<SegmentedTabs
					options={modelOptions}
					value={model}
					onSelect={selectModel}
					ariaLabel="Blend shown on the map"
				/>
			{/if}
			{#if options.length > 1}
				<SegmentedTabs
					{options}
					value={grid?.metric ?? ''}
					onSelect={(value) => (requested = value)}
					ariaLabel="Map metric"
				/>
			{/if}
		</div>
	</div>

	{#if loading && !metrics}
		<p class="muted">Loading per-point skill…</p>
	{:else if error}
		<p class="muted">{error}</p>
	{:else if grids.length === 0}
		<p class="muted">
			This blend has no per-point summary, so its skill can only be read pooled over the region.
		</p>
	{:else}
		<div class="map-frame">
			<div class="map-host" bind:this={mapHost}></div>
			{#if stalled}
				<p class="map-stalled">
					The basemap did not load, so the grid cannot be drawn. Check the browser console for a
					blocked request to <code>basemaps.cartocdn.com</code>.
				</p>
			{/if}
			{#if hover}
				<div class="map-tooltip" style={`left: ${hover.x}px; top: ${hover.y}px`} role="tooltip">
					<strong>{formatSkillValue(hover.skill)}</strong>
					<span>{hover.name ?? `${hover.lat.toFixed(2)}, ${hover.lon.toFixed(2)}`}</span>
					{#if hover.observations != null}
						<span>
							{hover.observations}
							{hover.observations === 1 ? 'forecast case' : 'forecast cases'}
						</span>
					{/if}
					{#if hover.clipped}
						<span class="flag">beyond the scale</span>
					{/if}
				</div>
			{/if}
		</div>

		<div class="legend">
			<span>worse</span>
			<span class="ramp" style={`background: linear-gradient(to right, ${legendStops.join(', ')})`}
			></span>
			<span>better</span>
			<span class="ticks">
				−{formatSkillValue(extent)} · 0 · +{formatSkillValue(extent)}
			</span>
		</div>

		<div class="map-options">
			<label class="basemap">
				Basemap
				<select bind:value={basemap}>
					{#each basemapChoices as style (style.id)}
						<option value={style.id}>{style.label}</option>
					{/each}
				</select>
			</label>
			{#if exportContext}
				<MapExportButton
					map={() => map}
					text={() => exportText(grid, metrics)}
					disabled={!mapReady || !grid || !metrics}
				/>
			{/if}
		</div>

		<p class="caption">
			{#if share && share.total > 0}
				{grid?.label} against Traditional Climatology at each {byArea ? 'area' : 'grid point'}. The
				{shownBlend} beats it at
				<strong>{share.better} of {share.total}</strong>
				{unitWord} ({Math.round((100 * share.better) / share.total)}%).
			{/if}
			{#if grid && grid.clipped > 0 && grid.value_min != null && grid.value_max != null}
				Skill is a ratio, so points where Traditional Climatology scored near zero run far past the
				rest — the scale stops at ±{formatSkillValue(extent)} and {grid.clipped}
				{grid.clipped === 1 ? 'point' : 'points'} sit beyond it, as far as {formatSkillValue(
					Math.abs(grid.value_min) > Math.abs(grid.value_max) ? grid.value_min : grid.value_max
				)}.
			{/if}
			{#if lowCountPoints > 0 && metrics}
				Faded {byArea ? 'areas' : 'points'} ({lowCountPoints}) have fewer than
				{metrics.min_observations} forecast cases.
			{/if}
			Several issue dates can share one season’s outcome.
			{#if centredAreas > 0}
				{centredAreas}
				{centredAreas === 1 ? 'area has' : 'areas have'} no matching outline and {centredAreas === 1
					? 'is'
					: 'are'} drawn as a dot at {centredAreas === 1 ? 'its' : 'their'} centre.
			{/if}
			{#if outlines.visibleLayers.length > 0}
				Boundaries: geoBoundaries.
			{/if}
		</p>
	{/if}
</section>

<style>
	.skill-map {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}

	.map-topline {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.6rem;
	}

	.map-choices {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.6rem;
	}

	.map-topline h3 {
		margin: 0;
		font-size: var(--text-size-caption);
		font-weight: 800;
		color: var(--color-text);
	}

	/* A definite height, as the benchmark and forecast maps use: MapLibre measures
	   its container on construction, and an aspect-ratio box leaves the canvas
	   unsized, so the controls appear over an empty frame. clamp keeps it
	   responsive rather than pinning a pixel height. */
	.map-frame {
		position: relative;
		height: clamp(18rem, 45vh, 27rem);
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
		overflow: hidden;
	}

	.map-host {
		position: absolute;
		inset: 0;
	}

	/* MapLibre sizes its own canvas from inline styles that do not survive this
	   layout; both other maps in the app carry the same override. */
	.map-frame :global(.maplibregl-canvas-container),
	.map-frame :global(.maplibregl-canvas) {
		width: 100% !important;
		height: 100% !important;
	}

	.map-tooltip {
		position: absolute;
		z-index: 2;
		display: flex;
		flex-direction: column;
		gap: 0.1rem;
		padding: 0.35rem 0.5rem;
		border-radius: 0.35rem;
		background: rgba(20, 26, 30, 0.92);
		color: #f4f4f4;
		font-family: var(--font-mono);
		font-size: var(--text-size-caption);
		pointer-events: none;
		white-space: nowrap;
	}

	.map-tooltip .flag {
		color: #f4a582;
	}

	.map-stalled {
		position: absolute;
		inset: auto 0.75rem 0.75rem 0.75rem;
		margin: 0;
		padding: 0.5rem 0.6rem;
		border-radius: 0.35rem;
		background: var(--color-surface);
		border: 1px solid var(--color-danger-border);
		color: var(--color-text);
		font-size: var(--text-size-caption);
		line-height: 1.45;
	}

	.legend {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.45rem;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
	}

	.ramp {
		flex: 1 1 8rem;
		height: 0.5rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 999rem;
	}

	.ticks {
		font-family: var(--font-mono);
		font-variant-numeric: tabular-nums;
	}

	.basemap {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
	}

	.map-options {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.4rem 1rem;
	}

	.basemap select {
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-surface);
		color: var(--color-text);
		font-family: var(--font-body);
		font-size: var(--text-size-caption);
		padding: 0.15rem 0.3rem;
	}

	.caption {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
		line-height: 1.45;
	}

	.muted {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
	}
</style>
