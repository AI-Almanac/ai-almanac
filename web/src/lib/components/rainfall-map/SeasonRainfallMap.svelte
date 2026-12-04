<script lang="ts">
	/**
	 * A raw forecast's rainfall, one lead week at a time.
	 *
	 * A forecast run without a blend has no onset probabilities, only each model's
	 * daily rainfall; this sums it over lead weeks 1–4 for one issue date.
	 */
	import { untrack } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import '$lib/maplibre-worker';
	import { failureMessage } from '$lib/api/core';
	import { getSeasonRainfall, type SeasonRainfall } from '$lib/api';
	import {
		BASEMAP_STYLES,
		COMMON_BASEMAPS,
		isDarkBasemap,
		type BasemapStyleId
	} from '$lib/basemaps';
	import { formatIssueDate } from '$lib/forecast-freshness';
	import SegmentedTabs, { type SegmentedTabOption } from '$lib/components/SegmentedTabs.svelte';
	import { BoundaryLayers } from '$lib/components/metric-map/boundaries.svelte';
	import { LIGHT_TILE_BOUNDARY_STYLES } from '$lib/components/metric-map/constants';
	import { scaleEnd } from '$lib/components/metric-map/colourRange';
	import { boundsFromGrid, interpolateStops } from '$lib/components/metric-map/gridData';
	import type { MapInitialView } from '$lib/components/metric-map/initialView';
	import { modelDisplayName } from '$lib/components/metric-map/mapUi';
	import {
		RAINFALL_STOPS,
		formatRainfall,
		hasWeek,
		rainfallCells,
		rainfallScale,
		weekDates
	} from './season-rainfall';

	type Props = {
		jobId: string;
		/** The forecast's region, for its outlines; none draws the grid alone. */
		regionId?: string | null;
		/** How the map opens; read once. */
		initialView?: MapInitialView;
	};
	let { jobId, regionId = null, initialView }: Props = $props();

	const opening: MapInitialView = untrack(() => initialView) ?? {};
	const basemapChoices = opening.shortBasemapList ? COMMON_BASEMAPS : BASEMAP_STYLES;

	const SOURCE = 'season-rainfall';
	const FILL_LAYER = 'season-rainfall-fill';
	const LINE_LAYER = 'season-rainfall-outline';

	let mapHost = $state<HTMLDivElement | null>(null);
	let map: maplibregl.Map | null = null;
	let mapReady = $state(false);
	let appliedBasemap: BasemapStyleId | null = null;
	/** The grid the camera is framed on; another one needs fitting. */
	let fittedFrame: string | null = null;

	let basemap = $state<BasemapStyleId>(opening.basemap ?? 'carto-light');
	let data = $state<SeasonRainfall | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);
	/** Null follows the forecast's latest issue date. */
	let issueChoice = $state<string | null>(null);
	let modelChoice = $state<string | null>(null);
	let weekIndex = $state(0);
	let hover = $state<{ rainfall: number; lat: number; lon: number; x: number; y: number } | null>(
		null
	);

	const model = $derived(
		data?.models.find((m) => m.model_id === modelChoice) ?? data?.models[0] ?? null
	);
	const scale = $derived(model ? rainfallScale(model) : null);
	const issueDate = $derived(data?.issue_date ?? null);
	const week = $derived(data?.lead_weeks[weekIndex] ?? null);
	const weekOptions = $derived<SegmentedTabOption[]>(
		(data?.lead_weeks ?? []).map((w) => ({
			value: String(w.week),
			label: `Week ${w.week}`,
			hint: issueDate ? weekDates(issueDate, w) : undefined
		}))
	);
	const modelOptions = $derived<SegmentedTabOption[]>(
		(data?.models ?? []).map((m) => ({ value: m.model_id, label: modelDisplayName(m.model_id) }))
	);
	const weekShown = $derived(model != null && hasWeek(model, weekIndex));

	const outlines = new BoundaryLayers(
		() => map,
		() => regionId ?? undefined,
		LIGHT_TILE_BOUNDARY_STYLES
	);
	if (opening.boundaries) outlines.visibleLevels = new Set(opening.boundaries);

	function basemapUrl(): string {
		return (BASEMAP_STYLES.find((s) => s.id === basemap) ?? BASEMAP_STYLES[0]).url;
	}

	const outlineColor = $derived(
		isDarkBasemap(basemap) ? 'rgba(255,255,255,0.25)' : 'rgba(0,0,0,0.2)'
	);

	function renderCells(fit: boolean) {
		if (!map || !mapReady || !model || !scale) return;
		const geojson = rainfallCells(model, weekIndex, scale);
		const existing = map.getSource(SOURCE) as maplibregl.GeoJSONSource | undefined;
		if (existing) {
			existing.setData(geojson);
		} else {
			map.addSource(SOURCE, { type: 'geojson', data: geojson });
			map.addLayer({
				id: FILL_LAYER,
				type: 'fill',
				source: SOURCE,
				paint: { 'fill-color': ['get', 'color'], 'fill-opacity': 0.85 }
			});
			map.addLayer({
				id: LINE_LAYER,
				type: 'line',
				source: SOURCE,
				paint: {
					'line-color': outlineColor,
					// Cell borders would swamp the fills when zoomed out.
					'line-width': ['interpolate', ['linear'], ['zoom'], 4, 0, 8, 0.6]
				}
			});
			// The cells were just added, so outlines shown from the start go on top of them.
			untrack(() => {
				outlines.clearFromMap();
				outlines.reloadVisible();
			});
		}
		const bounds = fit ? boundsFromGrid(model) : null;
		if (bounds) map.fitBounds(bounds, { padding: 24, duration: 0 });
	}

	// Another issue date keeps the map, week and model on screen until it arrives.
	$effect(() => {
		const id = jobId;
		const issue = issueChoice;
		let cancelled = false;
		loading = true;
		error = null;
		getSeasonRainfall(id, issue ?? undefined)
			.then((result) => {
				if (!cancelled) data = result;
			})
			.catch((e) => {
				if (!cancelled) error = failureMessage(e);
			})
			.finally(() => {
				if (!cancelled) loading = false;
			});
		return () => {
			cancelled = true;
		};
	});

	// Built when the host appears (it sits behind an {#if}), never on mount.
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
		fittedFrame = null;
		instance.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
		// The basemaps are CARTO/OSM, whose licences require the credit.
		instance.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
		// 'style.load', not 'load': the cells are local data and must not wait on basemap tiles.
		instance.on('style.load', () => (mapReady = true));
		instance.on('error', (event: { error?: { message?: string } }) => {
			if (!mapReady) error = event.error?.message ?? 'The map could not be loaded.';
		});
		instance.on('mousemove', FILL_LAYER, (event: maplibregl.MapLayerMouseEvent) => {
			const p = event.features?.[0]?.properties;
			if (!p) return;
			hover = {
				rainfall: Number(p.rainfall),
				lat: Number(p.lat),
				lon: Number(p.lon),
				x: event.point.x + 14,
				y: event.point.y - 8
			};
		});
		instance.on('mouseleave', FILL_LAYER, () => (hover = null));

		// The panel column changes width as the chat rail collapses.
		const observer = new ResizeObserver(() => instance.resize());
		observer.observe(host);

		return () => {
			observer.disconnect();
			instance.remove();
			if (map === instance) {
				map = null;
				mapReady = false;
			}
		};
	});

	// Redraw on any change; refit only when the grid itself changed (another model).
	$effect(() => {
		if (!model || !scale || !mapReady) return;
		void weekIndex;
		const frame = `${jobId}:${model.model_id}`;
		const fit = fittedFrame !== frame;
		renderCells(fit);
		if (fit) fittedFrame = frame;
	});

	$effect(() => {
		const next = basemap;
		if (!map || !mapReady || appliedBasemap === next) return;
		appliedBasemap = next;
		map.setStyle(basemapUrl());
		// setStyle discards the cell layers, so re-add them once the new style parses.
		map.once('style.load', () => renderCells(false));
	});

	const legendStops = [0, 0.25, 0.5, 0.75, 1].map((t) => interpolateStops(RAINFALL_STOPS, t));
</script>

<section class="rainfall-map" aria-label="Forecast rainfall by lead week">
	<div class="map-topline">
		<h3>Forecast rainfall</h3>
		<div class="map-choices">
			{#if modelOptions.length > 1}
				<SegmentedTabs
					options={modelOptions}
					value={model?.model_id ?? ''}
					onSelect={(value) => (modelChoice = value)}
					ariaLabel="Model shown on the map"
				/>
			{/if}
			{#if weekOptions.length > 0}
				<SegmentedTabs
					options={weekOptions}
					value={String(week?.week ?? '')}
					onSelect={(value) => (weekIndex = Math.max(0, Number(value) - 1))}
					ariaLabel="Lead week"
				/>
			{/if}
			{#if (data?.issue_dates.length ?? 0) > 1}
				<label class="pick">
					Issued
					<select
						value={issueDate ?? ''}
						onchange={(e) => (issueChoice = e.currentTarget.value)}
						aria-label="Forecast issue date"
					>
						{#each data?.issue_dates ?? [] as iso (iso)}
							<option value={iso}>{formatIssueDate(iso)}</option>
						{/each}
					</select>
				</label>
			{/if}
		</div>
	</div>

	{#if loading && !data}
		<p class="muted">Loading forecast rainfall…</p>
	{:else if error}
		<p class="muted">{error}</p>
	{:else if !model}
		<p class="muted">This forecast has no rainfall to map.</p>
	{:else}
		<div class="map-frame">
			<div class="map-host" bind:this={mapHost}></div>
			{#if hover}
				<div class="map-tooltip" style={`left: ${hover.x}px; top: ${hover.y}px`} role="tooltip">
					<strong>{formatRainfall(hover.rainfall)}</strong>
					<span>{hover.lat.toFixed(2)}, {hover.lon.toFixed(2)}</span>
				</div>
			{/if}
		</div>

		{#if scale}
			<div class="legend">
				<span>{formatRainfall(0)}</span>
				<span
					class="ramp"
					style={`background: linear-gradient(to right, ${legendStops.join(', ')})`}
				></span>
				<span>{scaleEnd(formatRainfall(scale.max), 'high', scale.clippedHigh)}</span>
			</div>
		{/if}

		<div class="map-options">
			<label class="pick">
				Basemap
				<select bind:value={basemap}>
					{#each basemapChoices as style (style.id)}
						<option value={style.id}>{style.label}</option>
					{/each}
				</select>
			</label>
		</div>

		<p class="caption">
			{#if !weekShown}
				This forecast does not reach week {week?.week ?? weekIndex + 1}, so it has no rainfall for
				it.
			{:else if week && issueDate}
				Total rainfall {modelDisplayName(model.model_id)} forecasts for {weekDates(issueDate, week)}
				(week {week.week}), from its forecast issued {formatIssueDate(issueDate)}.
			{/if}
			{#if outlines.visibleLayers.length > 0}
				Boundaries: geoBoundaries.
			{/if}
		</p>
	{/if}
</section>

<style>
	.rainfall-map {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}

	.map-topline,
	.map-choices,
	.map-options {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.6rem;
	}

	.map-topline {
		justify-content: space-between;
	}

	.map-topline h3 {
		margin: 0;
		font-size: var(--text-size-caption);
		font-weight: 800;
		color: var(--color-text);
	}

	/* A definite height: MapLibre measures its container on construction, and an
	   aspect-ratio box leaves the canvas unsized. clamp keeps it responsive. */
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

	.legend {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.45rem;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
		font-variant-numeric: tabular-nums;
	}

	.ramp {
		flex: 1 1 8rem;
		height: 0.5rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 999rem;
	}

	.pick {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
	}

	.pick select {
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-surface);
		color: var(--color-text);
		font-family: var(--font-body);
		font-size: var(--text-size-caption);
		padding: 0.15rem 0.3rem;
	}

	.caption,
	.muted {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
		line-height: 1.45;
	}
</style>
