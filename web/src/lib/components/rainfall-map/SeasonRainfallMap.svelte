<script lang="ts">
	/**
	 * A raw forecast's rainfall: lead-week totals, or every lead day played as an
	 * animation.
	 *
	 * A forecast run without a blend has no onset probabilities, only each model's
	 * daily rainfall. The server keeps it as a quantized map store per model; the
	 * field layer draws it on the GPU, smoothed or as grid cells.
	 */
	import { untrack } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import '$lib/maplibre-worker';
	import { failureMessage } from '$lib/api/core';
	import {
		getRainfallMapSources,
		mapStoreFetch,
		mapStoreUrl,
		type RainfallMapSource
	} from '$lib/api';
	import {
		BASEMAP_STYLES,
		COMMON_BASEMAPS,
		isDarkBasemap,
		type BasemapStyleId
	} from '$lib/basemaps';
	import { formatIssueDate } from '$lib/forecast-freshness';
	import { dayToIso } from '$lib/onset';
	import SegmentedTabs, { type SegmentedTabOption } from '$lib/components/SegmentedTabs.svelte';
	import { BoundaryLayers } from '$lib/components/metric-map/boundaries.svelte';
	import { LIGHT_TILE_BOUNDARY_STYLES } from '$lib/components/metric-map/constants';
	import { scaleEnd } from '$lib/components/metric-map/colourRange';
	import { interpolateStops } from '$lib/components/metric-map/gridData';
	import type { MapInitialView } from '$lib/components/metric-map/initialView';
	import { modelDisplayName } from '$lib/components/metric-map/mapUi';
	import {
		openFieldStore,
		robustMax,
		stepHasData,
		valueAt,
		type FieldFrames,
		type FieldStore
	} from '$lib/map-fields/fieldStore';
	import { FieldLayer, firstLabelLayerId } from '$lib/map-fields/FieldLayer';
	import { insideArea } from '$lib/map-fields/areaMask';
	import { Playback } from '$lib/map-fields/playback.svelte';
	import { RegionArea } from '$lib/map-fields/regionArea.svelte';
	import { RAINFALL_OVERLAY, type StepUnit } from '$lib/components/map-layers/overlays';
	import {
		RAINFALL_STOPS,
		formatRainfall,
		leadDayDate,
		rainfallReading,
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

	type Span = 'weekly' | 'daily';
	const SPAN_UNIT: Record<Span, StepUnit> = { weekly: 'week', daily: 'day' };
	const VARIABLE = (span: Span) => RAINFALL_OVERLAY.variables[SPAN_UNIT[span]];
	/** Amounts below these (mm) fade out, so dry ground shows the basemap. */
	const FADE_BELOW = (span: Span) => RAINFALL_OVERLAY.style.fadeBelow[SPAN_UNIT[span]];
	const SPAN_OPTIONS: SegmentedTabOption[] = [
		{ value: 'weekly', label: 'Weekly totals' },
		{ value: 'daily', label: 'Daily' }
	];
	const LAYER_ID = 'season-rainfall-field';
	const rampColour = (t: number) => interpolateStops(RAINFALL_STOPS, t);

	let mapHost = $state<HTMLDivElement | null>(null);
	let map: maplibregl.Map | null = null;
	let mapReady = $state(false);
	let layer: FieldLayer | null = null;
	let appliedBasemap: BasemapStyleId | null = null;
	/** The store the camera is framed on; another one needs fitting. */
	let fittedStore: string | null = null;

	let basemap = $state<BasemapStyleId>(opening.basemap ?? 'carto-light');
	let sources = $state<RainfallMapSource[]>([]);
	let store = $state.raw<FieldStore | null>(null);
	let frames = $state.raw<FieldFrames | null>(null);
	let loading = $state(true);
	let error = $state<string | null>(null);
	let modelChoice = $state<string | null>(null);
	let span = $state<Span>('weekly');
	/** Null follows the forecast's latest issue date. */
	let issueChoice = $state<number | null>(null);
	/** Null follows the layer's own default (smooth for rainfall). */
	let smoothChoice = $state<boolean | null>(null);
	let hover = $state<{ rainfall: number; lat: number; lon: number; x: number; y: number } | null>(
		null
	);

	const playback = new Playback(() => frames?.steps ?? 0);

	const source = $derived(sources.find((s) => s.model_id === modelChoice) ?? sources[0] ?? null);
	const issueDays = $derived(store?.issueDays ?? []);
	const issueIndex = $derived(issueChoice ?? issueDays.length - 1);
	const issueIso = $derived(issueIndex >= 0 ? dayToIso(issueDays[issueIndex]) : null);
	const step = $derived(Math.round(playback.frame));
	const stepNumber = $derived(frames?.descriptor.step.values[step] ?? step + 1);
	const scaleMax = $derived(frames ? Math.max(robustMax(frames) ?? 1, 1) : 1);
	const smooth = $derived(smoothChoice ?? frames?.descriptor.display.smooth ?? true);
	const stepShown = $derived(frames != null && stepHasData(frames, step));
	const modelOptions = $derived<SegmentedTabOption[]>(
		sources.map((s) => ({ value: s.model_id, label: modelDisplayName(s.model_id) }))
	);
	const weekOptions = $derived<SegmentedTabOption[]>(
		span === 'weekly' && frames
			? frames.descriptor.step.values.map((week) => ({
					value: String(week),
					label: `Week ${week}`,
					hint: issueIso ? weekDates(issueIso, week) : undefined
				}))
			: []
	);

	const outlines = new BoundaryLayers(
		() => map,
		() => regionId ?? undefined,
		LIGHT_TILE_BOUNDARY_STYLES
	);
	if (opening.boundaries) outlines.visibleLevels = new Set(opening.boundaries);

	const regionArea = new RegionArea(() => regionId);
	const areaMask = $derived(regionArea.maskFor(store?.grid));

	$effect(() => {
		if (store) regionArea.load();
	});

	$effect(() => {
		const mask = areaMask;
		layer?.setArea(mask);
	});

	function basemapUrl(): string {
		return (BASEMAP_STYLES.find((s) => s.id === basemap) ?? BASEMAP_STYLES[0]).url;
	}

	function fitToGrid(shown: FieldFrames) {
		const { lon0, lat0, dlon, dlat, nx, ny } = shown.grid;
		map?.fitBounds(
			[
				[lon0 - dlon / 2, lat0 - dlat / 2],
				[lon0 + dlon * (nx - 0.5), lat0 + dlat * (ny - 0.5)]
			],
			{ padding: 24, duration: 0 }
		);
	}

	/** Add the field beneath the basemap's labels, with any outlines back on top. */
	function addLayer(shown: FieldFrames) {
		if (!map) return;
		if (map.getLayer(LAYER_ID)) map.removeLayer(LAYER_ID);
		layer = new FieldLayer(LAYER_ID, shown, rampColour, {
			frame: playback.frame,
			smooth,
			scaleMin: 0,
			scaleMax,
			fadeBelow: FADE_BELOW(span),
			opacity: 0.9
		});
		layer.setArea(areaMask);
		map.addLayer(layer, firstLabelLayerId(map));
		untrack(() => {
			outlines.clearFromMap();
			outlines.reloadVisible();
		});
	}

	$effect(() => {
		const id = jobId;
		let cancelled = false;
		loading = true;
		error = null;
		getRainfallMapSources(id)
			.then((result) => {
				if (!cancelled) sources = result;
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

	$effect(() => {
		const chosen = source;
		if (!chosen) return;
		let cancelled = false;
		// Another model starts clean: one model's unreadable map must not hide the next.
		error = null;
		openFieldStore(mapStoreUrl(chosen), chosen.variables, mapStoreFetch)
			.then((opened) => {
				if (cancelled) return;
				issueChoice = null;
				store = opened;
			})
			.catch((e) => {
				if (!cancelled) error = failureMessage(e);
			});
		return () => {
			cancelled = true;
		};
	});

	// Another issue date or span keeps the current frames on screen until it arrives.
	$effect(() => {
		const opened = store;
		const variable = VARIABLE(span);
		const issue = issueIndex;
		if (!opened || issue < 0) return;
		let cancelled = false;
		opened
			.frames(variable, issue)
			.then((next) => {
				if (!cancelled) frames = next;
			})
			.catch((e) => {
				if (!cancelled) error = failureMessage(e);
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
		fittedStore = null;
		instance.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
		// The basemaps are CARTO/OSM, whose licences require the credit.
		instance.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
		// 'style.load', not 'load': the field is local data and must not wait on basemap tiles.
		instance.on('style.load', () => (mapReady = true));
		instance.on('error', (event: { error?: { message?: string } }) => {
			if (!mapReady) error = event.error?.message ?? 'The map could not be loaded.';
		});
		instance.on('mousemove', (event: maplibregl.MapMouseEvent) => {
			const shown = frames;
			const { lng, lat } = event.lngLat;
			const rainfall = shown ? valueAt(shown, lng, lat, Math.round(playback.frame)) : null;
			// Smoothed, the field is clipped to the region; cells past it are not drawn.
			const clipped = smooth && areaMask != null && !insideArea(areaMask, lng, lat);
			if (!shown || rainfall == null || clipped) {
				hover = null;
				return;
			}
			const { lon0, lat0, dlon, dlat } = shown.grid;
			hover = {
				rainfall,
				lat: lat0 + Math.round((lat - lat0) / dlat) * dlat,
				lon: lon0 + Math.round((lng - lon0) / dlon) * dlon,
				x: event.point.x + 14,
				y: event.point.y - 8
			};
		});
		instance.on('mouseout', () => (hover = null));

		// The panel column changes width as the chat rail collapses.
		const observer = new ResizeObserver(() => instance.resize());
		observer.observe(host);

		return () => {
			playback.stop();
			observer.disconnect();
			instance.remove();
			if (map === instance) {
				map = null;
				layer = null;
				mapReady = false;
			}
		};
	});

	// New frames go into the existing layer; the camera refits only for another store.
	$effect(() => {
		const shown = frames;
		if (!shown || !mapReady || !source) return;
		untrack(() => {
			if (layer) layer.setFrames(shown);
			else addLayer(shown);
			if (fittedStore !== source.url) {
				fitToGrid(shown);
				fittedStore = source.url;
			}
		});
	});

	$effect(() => {
		const view = {
			frame: playback.frame,
			smooth,
			scaleMin: 0,
			scaleMax,
			fadeBelow: FADE_BELOW(span)
		};
		layer?.setView(view);
	});

	$effect(() => {
		const next = basemap;
		if (!map || appliedBasemap === next) return;
		appliedBasemap = next;
		// setStyle discards the field layer; the map's style.load handler marks it
		// ready again, and the frames effect then re-adds the layer once.
		layer = null;
		mapReady = false;
		map.setStyle(basemapUrl());
	});

	function chooseSpan(next: Span) {
		playback.stop();
		playback.seek(0);
		span = next;
	}

	const legendStops = [0, 0.25, 0.5, 0.75, 1].map(rampColour);
</script>

<section class="rainfall-map" aria-label="Forecast rainfall">
	<div class="map-topline">
		<h3>Forecast rainfall</h3>
		<div class="map-choices">
			{#if modelOptions.length > 1}
				<SegmentedTabs
					options={modelOptions}
					value={source?.model_id ?? ''}
					onSelect={(value) => (modelChoice = value)}
					ariaLabel="Model shown on the map"
				/>
			{/if}
			<SegmentedTabs
				options={SPAN_OPTIONS}
				value={span}
				onSelect={(value) => chooseSpan(value as Span)}
				ariaLabel="Weekly totals or daily rainfall"
			/>
			{#if issueDays.length > 1}
				<label class="pick">
					Issued
					<select
						value={String(issueIndex)}
						onchange={(e) => (issueChoice = Number(e.currentTarget.value))}
						aria-label="Forecast issue date"
					>
						{#each issueDays as day, i (day)}
							<option value={String(i)}>{formatIssueDate(dayToIso(day))}</option>
						{/each}
					</select>
				</label>
			{/if}
		</div>
	</div>

	{#if loading && sources.length === 0}
		<p class="muted">Loading forecast rainfall…</p>
	{:else if error}
		<p class="muted">{error}</p>
	{:else if !source}
		<p class="muted">This forecast has no rainfall to map.</p>
	{:else}
		{#if span === 'weekly' && weekOptions.length > 0}
			<SegmentedTabs
				options={weekOptions}
				value={String(stepNumber)}
				onSelect={(value) => playback.seek(Number(value) - 1)}
				ariaLabel="Lead week"
			/>
		{:else if span === 'daily' && frames}
			<div class="timeline">
				<button
					type="button"
					class="play"
					onclick={() => playback.toggle()}
					aria-label={playback.playing ? 'Pause' : 'Play the lead days'}
				>
					{playback.playing ? 'Pause' : 'Play'}
				</button>
				<input
					type="range"
					min="0"
					max={frames.steps - 1}
					step="1"
					value={step}
					oninput={(e) => {
						playback.stop();
						playback.seek(Number(e.currentTarget.value));
					}}
					aria-label="Lead day"
				/>
				<span class="step-label">
					Day {stepNumber}{issueIso ? ` · ${leadDayDate(issueIso, stepNumber)}` : ''}
				</span>
			</div>
		{/if}

		<div class="map-frame">
			<div class="map-host" bind:this={mapHost}></div>
			{#if hover}
				<div class="map-tooltip" style={`left: ${hover.x}px; top: ${hover.y}px`} role="tooltip">
					<strong
						>{rainfallReading(hover.rainfall, frames?.descriptor.encoding.max ?? Infinity)}</strong
					>
					<span>{hover.lat.toFixed(2)}, {hover.lon.toFixed(2)}</span>
				</div>
			{/if}
		</div>

		{#if frames}
			<div class="legend">
				<span>{formatRainfall(0)}</span>
				<span
					class="ramp"
					style={`background: linear-gradient(to right, ${legendStops.join(', ')})`}
				></span>
				<span>{scaleEnd(formatRainfall(scaleMax), 'high', true)}</span>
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
			<label class="pick">
				<input
					type="checkbox"
					checked={smooth}
					onchange={(e) => (smoothChoice = e.currentTarget.checked)}
				/>
				Smooth
			</label>
		</div>

		<p class="caption">
			{#if frames && !stepShown}
				This forecast does not reach {span === 'weekly' ? 'week' : 'day'}
				{stepNumber}, so it has no rainfall for it.
			{:else if issueIso && span === 'weekly'}
				Total rainfall {modelDisplayName(source.model_id)} forecasts for {weekDates(
					issueIso,
					stepNumber
				)} (week {stepNumber}), from its forecast issued {formatIssueDate(issueIso)}.
			{:else if issueIso}
				Rainfall {modelDisplayName(source.model_id)} forecasts for {leadDayDate(
					issueIso,
					stepNumber
				)} (day {stepNumber}), from its forecast issued {formatIssueDate(issueIso)}.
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
	.map-options,
	.timeline {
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

	.timeline input[type='range'] {
		flex: 1 1 10rem;
	}

	.play {
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-surface);
		color: var(--color-text);
		font-size: var(--text-size-caption);
		padding: 0.15rem 0.6rem;
		cursor: pointer;
	}

	.step-label {
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
		font-variant-numeric: tabular-nums;
		white-space: nowrap;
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
