<script lang="ts">
	import { failureMessage } from '$lib/api/core';
	import { onMount, onDestroy, untrack } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import '$lib/maplibre-worker';
	import {
		DEFAULT_BLEND_FORECAST_VIEW,
		getBlendForecast,
		getOnsetMapSources,
		getRainfallMapSources,
		mapStoreFetch,
		mapStoreUrl,
		type BlendForecastData,
		type BlendForecastModel,
		type BlendForecastPoint,
		type BlendForecastResolution,
		type BlendForecastView,
		type OnsetMapSource,
		type RainfallMapSource
	} from '$lib/api';
	import {
		openFieldStore,
		valueAt,
		type FieldFrames,
		type FieldStore
	} from '$lib/map-fields/fieldStore';
	import { insideArea } from '$lib/map-fields/areaMask';
	import { FieldLayer, type FieldView } from '$lib/map-fields/FieldLayer';
	import { RegionArea } from '$lib/map-fields/regionArea.svelte';
	import { ForecastOverlay, type OverlayWanted } from './map-layers/forecastOverlay.svelte';
	import MapLayerList, { type LayerRow } from './map-layers/MapLayerList.svelte';
	import BandLegend from './map-layers/BandLegend.svelte';
	import { OverlayOnMap, type OverlayDrawing, type OverlayMotion } from './map-layers/overlayOnMap';
	import {
		MAP_OVERLAYS,
		fillBands,
		overlayLead,
		windowPlaybackFrame,
		type LayerDisplay,
		type MapOverlay
	} from './map-layers/overlays';
	import { modelDisplayName } from '$lib/components/metric-map/mapUi';
	import {
		binAcrossIssues,
		muteCells,
		storeIssueOrder,
		type FrameCell
	} from '$lib/map-fields/onsetFrames';
	import { Playback } from '$lib/map-fields/playback.svelte';
	import { getRegionBoundary } from '$lib/api/regions';
	import {
		probGradient,
		windowColor,
		windowGradient,
		ONSET_PASSED_COLOR,
		NO_DELTA_COLOR,
		rampColor,
		deltaColor,
		deltaGradient,
		deltaScaleMax,
		consensusOnsetDay,
		onsetHasPassed,
		argmax,
		binDateLabel,
		binsFor,
		probScaleMax,
		fmtProb,
		fmtDelta,
		fmtDate,
		monthLabel,
		onsetEventName,
		windowDelta
	} from '$lib/onset';
	import { ONSET_ESTIMATE_CAVEAT } from '$lib/onset-outlook';
	import CellInspector from './CellInspector.svelte';
	import MapTooltip from './MapTooltip.svelte';
	import {
		BASEMAP_STYLES,
		COMMON_BASEMAPS,
		isDarkBasemap,
		mapCredit,
		type BasemapStyleId
	} from '$lib/basemaps';
	import { formatLatLon } from '$lib/geo/coordinates';
	import { latestIssueDate, formatIssueDate } from '$lib/forecast-freshness';
	import {
		buildAdm3ForecastGeoJson,
		usesNamedAreas,
		type ForecastFeatureCollection
	} from './blend-map/adm3';
	import { BoundaryLayers } from '$lib/components/metric-map/boundaries.svelte';
	import {
		BOUNDARY_LEVELS,
		LIGHT_TILE_BOUNDARY_STYLES
	} from '$lib/components/metric-map/constants';
	import type { BoundaryLevel, BoundaryStyleDef } from '$lib/components/metric-map/types';
	import { renderMapImageBlob, type MapImageText } from '$lib/components/metric-map/exportImage';
	import MapExportButton from '$lib/components/metric-map/MapExportButton.svelte';
	import type { AreaExportContext } from '$lib/components/metric-map/exportTitle';
	import { forecastLegend, forecastMapTitle } from '$lib/components/metric-map/forecastExport';
	import {
		buildForecastBriefingCsv,
		downloadForecastCsv,
		forecastBriefingFilename
	} from '$lib/components/metric-map/forecastBriefingCsv';
	import {
		buildBriefingPackZip,
		downloadBriefingPackZip,
		forecastBriefingPackFilename
	} from '$lib/components/metric-map/forecastBriefingPack';
	import type { MapInitialView } from '$lib/components/metric-map/initialView';

	type Props = {
		jobId: string;
		regionId?: string | null;
		/** How the map opens; read once. Left out, the map opens as it always has. */
		initialView?: MapInitialView;
		/** Offers "Export map", and names the areas the forecast was limited to. */
		exportContext?: AreaExportContext;
	};
	let { jobId, regionId = null, initialView, exportContext }: Props = $props();

	const opening: MapInitialView = untrack(() => initialView) ?? {};
	const basemapChoices = opening.shortBasemapList ? COMMON_BASEMAPS : BASEMAP_STYLES;

	let mapHost = $state<HTMLDivElement | null>(null);
	let map: maplibregl.Map | null = null;
	let mapReady = $state(false);

	let selectedBasemap = $state<BasemapStyleId>(opening.basemap ?? 'carto-dark');
	let appliedBasemap: BasemapStyleId = opening.basemap ?? 'carto-dark';
	let fullscreen = $state(false);
	const isDark = $derived(isDarkBasemap(selectedBasemap));

	function basemapStyle() {
		return BASEMAP_STYLES.find((s) => s.id === selectedBasemap) ?? BASEMAP_STYLES[0];
	}

	// Dot outlines flip with the basemap so a cell stays visible on light or
	// dark tiles regardless of its fill.
	function dotStroke(): string {
		return isDark ? 'rgba(255,255,255,0.35)' : 'rgba(20,25,35,0.4)';
	}

	// One payload per (model, resolution) view, fetched on first selection: the
	// daily payload is several times the weekly one, so it never loads up front.
	let payloads = $state.raw<Record<string, BlendForecastData>>({});
	let viewErrors = $state.raw<Record<string, string>>({});
	const requestedViews = new Set<string>();

	let resolution = $state<BlendForecastResolution>('weekly');
	// Only the day-level blend has daily probabilities; the weekly view offers both.
	let weeklyModel = $state<BlendForecastModel>('weekly_model');
	const view = $derived<BlendForecastView>(
		resolution === 'daily'
			? { model: 'daily_model', resolution: 'daily' }
			: { model: weeklyModel, resolution: 'weekly' }
	);
	const data = $derived(payloads[viewKey(view)] ?? null);
	const error = $derived(viewErrors[viewKey(view)] ?? null);
	const loading = $derived(!data && !error);
	const bins = $derived(binsFor(view.resolution));

	// Read from the default payload, which every forecast has and loads first.
	const availableViews = $derived(
		payloads[viewKey(DEFAULT_BLEND_FORECAST_VIEW)]?.available_views ?? []
	);
	const offersDailyView = $derived(availableViews.some((v) => v.resolution === 'daily'));
	const offersModelChoice = $derived(
		availableViews.some((v) => v.resolution === 'weekly' && v.model === 'daily_model')
	);

	function viewKey(v: BlendForecastView): string {
		return `${v.model}.${v.resolution}`;
	}

	let adm3Boundaries = $state<GeoJSON.FeatureCollection | null>(null);
	let boundaryError = $state<string | null>(null);

	let selectedDate = $state('');
	// The highlighted onset bin, remembered per resolution so toggling keeps each.
	let selectedBins = $state<Record<BlendForecastResolution, number>>({ weekly: 0, daily: 0 });
	const selectedBin = $derived(selectedBins[view.resolution]);
	// 'window' colors by the selected window's probability (magnitude); 'expected'
	// collapses the distribution to each point's most-likely window (which window);
	// 'change' shows the calendar-matched probability shift vs the previous issue.
	let colorMode = $state<'window' | 'expected' | 'change'>('window');

	// Which end of the ordinal ramp is the soonest window. 'yellow' (imminent =
	// hot) is our default; 'purple' matches the science team's static legend.
	let soonestColor = $state<'yellow' | 'purple'>('yellow');
	// The toggle flips the whole plasma direction: the vivid end marks both the
	// soonest window and the highest probability.
	const reversed = $derived(soonestColor === 'purple');

	// Per-cell estimated onset day (index-aligned to data.points), used to gray a
	// cell once the shown forecast was issued after onset likely occurred.
	const cellConsensus = $derived.by(() =>
		data ? data.points.map((pt) => consensusOnsetDay(bins, data!.issue_dates, pt.probs)) : []
	);

	// Continuous while playing, so the drawn field blends each issue date into the next.
	const ISSUES_PER_SECOND = 1.1;
	const issuePlayback = new Playback(() => data?.issue_dates.length ?? 0, ISSUES_PER_SECOND);
	const playing = $derived(issuePlayback.playing);
	// Playing the onset windows within one issue date: the other animation axis.
	const windowPlayback = new Playback(
		() => bins.laterIndex + 1,
		() => (view.resolution === 'daily' ? 4 : 1.2)
	);
	let collapsed = $state(false);
	let resizeObserver: ResizeObserver | null = null;

	let tooltipVisible = $state(false);
	let tooltipX = $state(0);
	let tooltipY = $state(0);
	let tooltipLat = $state(0);
	let tooltipLon = $state(0);
	let tooltipPointIdx = $state<number | null>(null);

	// Keyed rather than held, so the inspector follows the cell across views.
	let selectedCellKey = $state<string | null>(null);
	const selectedCell = $derived(
		selectedCellKey && data
			? (data.points.find((pt) => pointKey(pt) === selectedCellKey) ?? null)
			: null
	);

	function pointKey(pt: BlendForecastPoint): string {
		return pt.id ?? `${pt.lat}_${pt.lon}`;
	}

	// Subtler boundary styling than the benchmark map's: this map's bright plasma
	// cells are the focus, so thin translucent lines over a soft dark halo keep
	// the admin outlines legible without the heavy white halos flooding the grid.
	const FORECAST_BOUNDARY_STYLES: Record<BoundaryLevel, BoundaryStyleDef> = {
		adm1: {
			...BOUNDARY_LEVELS.adm1,
			strokeColor: 'rgba(236, 240, 245, 0.7)',
			haloColor: 'rgba(10, 14, 20, 0.55)',
			strokeWidth: 1.1,
			haloWidth: 2.4
		},
		adm2: {
			...BOUNDARY_LEVELS.adm2,
			strokeColor: 'rgba(236, 240, 245, 0.42)',
			haloColor: 'rgba(10, 14, 20, 0.4)',
			strokeWidth: 0.6,
			haloWidth: 1.5
		}
	};

	// Optional admin-boundary overlays, reusing the benchmark map's layer
	// manager. Keyed by the forecast's region id (from the parent), which the
	// blend-forecast payload itself doesn't carry.
	const boundaries = new BoundaryLayers(
		() => map,
		() => regionId ?? undefined,
		// A host that opens the map on light tiles gets outlines that read on them.
		opening.basemap && !isDarkBasemap(opening.basemap)
			? LIGHT_TILE_BOUNDARY_STYLES
			: FORECAST_BOUNDARY_STYLES
	);
	const boundaryLevels = Object.keys(BOUNDARY_LEVELS) as BoundaryLevel[];
	if (opening.boundaries) boundaries.visibleLevels = new Set(opening.boundaries);

	const EMPTY_PROBS: number[] = [];
	// Dim enough that the basemap shows through a cell whose forecast is stale.
	const PASSED_OPACITY = 0.45;

	// Smallest positive gap between unique coordinate values — the native grid
	// step. Using the min (not the mean) keeps cells from overlapping when the
	// grid has occasional gaps.
	function minPositiveDiff(values: number[]): number | null {
		const uniq = [...new Set(values)].sort((a, b) => a - b);
		let min = Infinity;
		for (let i = 1; i < uniq.length; i++) {
			const d = uniq[i] - uniq[i - 1];
			if (d > 0 && d < min) min = d;
		}
		return Number.isFinite(min) ? min : null;
	}

	// Cell size inferred from the data so squares tile the native lat/lon grid
	// instead of overlapping like fixed-radius dots — Ethiopia's grid is far
	// finer than India's, and a pixel radius can't serve both.
	const gridStep = $derived.by(() => {
		const fallback = { dx: 0.25, dy: 0.25 };
		if (!data?.points.length) return fallback;
		return {
			dx: minPositiveDiff(data.points.map((p) => p.lon)) ?? fallback.dx,
			dy: minPositiveDiff(data.points.map((p) => p.lat)) ?? fallback.dy
		};
	});

	// Precompute each dot's color + opacity in JS (functional core) so the map
	// paint stays a static `['get', …]`; the mode logic lives here, not in the
	// MapLibre expression.
	function featureStyle(
		row: number[],
		bin: number,
		passed: boolean,
		prevRow: number[] | null = null,
		date: string = selectedDate
	): { color: string; opacity: number } {
		// The field layer beneath draws the chance and the passed cells; the cell stays
		// for hover and clicks.
		if (gridMode) return { color: ONSET_PASSED_COLOR, opacity: 0 };
		// Onset already occurred by this issue date: the forward outlook is stale,
		// so drain the color to a dim gray rather than show a misleading dot.
		if (passed) return { color: ONSET_PASSED_COLOR, opacity: PASSED_OPACITY };
		if (effectiveColorMode === 'change' && prevDate) {
			const d = windowDelta(bins, date, row, prevDate, prevRow, bin).delta;
			if (d === null) return { color: NO_DELTA_COLOR, opacity: 0.5 };
			return { color: deltaColor(d, deltaScale), opacity: 0.9 };
		}
		if (effectiveColorMode === 'expected') {
			const w = argmax(row);
			// Fainter where the timing is uncertain — a weak plurality reads as
			// "we don't really know when," with a visible floor so no dot vanishes.
			const certainty = Math.min(1, (row[w] ?? 0) / scaleMax);
			return { color: windowColor(bins, w, reversed), opacity: 0.4 + 0.55 * certainty };
		}
		return { color: rampColor((row[bin] ?? 0) / scaleMax, reversed), opacity: 0.9 };
	}

	function stylePoint(
		d: BlendForecastData,
		pt: BlendForecastPoint,
		idx: number,
		date: string,
		bin: number
	) {
		const dateIdx = d.issue_dates.indexOf(date);
		const row = dateIdx >= 0 ? (pt.probs[dateIdx] ?? EMPTY_PROBS) : EMPTY_PROBS;
		const prevRow = dateIdx > 0 ? (pt.probs[dateIdx - 1] ?? null) : null;
		const passed = dateIdx >= 0 && onsetHasPassed(date, cellConsensus[idx] ?? null);
		return featureStyle(row, bin, passed, prevRow, date);
	}

	function buildPointGeoJson(
		d: BlendForecastData,
		date: string,
		bin: number
	): ForecastFeatureCollection {
		const dateIdx = d.issue_dates.indexOf(date);
		const hx = gridStep.dx / 2;
		const hy = gridStep.dy / 2;
		return {
			type: 'FeatureCollection' as const,
			features: d.points.map((pt, i) => {
				const row = dateIdx >= 0 ? (pt.probs[dateIdx] ?? EMPTY_PROBS) : EMPTY_PROBS;
				const prevRow = dateIdx > 0 ? (pt.probs[dateIdx - 1] ?? null) : null;
				const passed = dateIdx >= 0 && onsetHasPassed(date, cellConsensus[i] ?? null);
				const { color, opacity } = featureStyle(row, bin, passed, prevRow, date);
				// A square covering the point's grid cell, so cells tile the grid
				// and scale with zoom (geographic units) rather than overlapping.
				const ring = [
					[pt.lon - hx, pt.lat - hy],
					[pt.lon + hx, pt.lat - hy],
					[pt.lon + hx, pt.lat + hy],
					[pt.lon - hx, pt.lat + hy],
					[pt.lon - hx, pt.lat - hy]
				];
				return {
					type: 'Feature' as const,
					id: i,
					geometry: { type: 'Polygon' as const, coordinates: [ring] },
					properties: { color, opacity, idx: i, passed }
				};
			})
		};
	}

	function buildGeoJson(
		d: BlendForecastData,
		date: string,
		bin: number
	): ForecastFeatureCollection {
		if (adm3Boundaries && usesAdm3Polygons(d)) {
			const polygonGeojson = buildAdm3ForecastGeoJson(d, adm3Boundaries, (pt, idx) =>
				stylePoint(d, pt, idx, date, bin)
			);
			if (polygonGeojson) return polygonGeojson;
		}
		return buildPointGeoJson(d, date, bin);
	}

	// Cell and district geometry is drawn once per payload and boundary set; each
	// step after that only recolours it, so playback never re-tessellates areas.
	let drawnGeometry: {
		data: BlendForecastData;
		adm3: GeoJSON.FeatureCollection | null;
	} | null = null;

	function restyleCells(d: BlendForecastData) {
		if (!map?.getSource('blend')) return;
		d.points.forEach((pt, idx) =>
			map!.setFeatureState(
				{ source: 'blend', id: idx },
				stylePoint(d, pt, idx, selectedDate, selectedBin)
			)
		);
	}

	function drawGeometry(d: BlendForecastData, src: maplibregl.GeoJSONSource) {
		src.setData(buildGeoJson(d, selectedDate, selectedBin));
		drawnGeometry = { data: d, adm3: adm3Boundaries };
	}

	function updateSource() {
		if (!map || !data || !selectedDate) return;
		const src = map.getSource('blend') as maplibregl.GeoJSONSource | undefined;
		if (!src) return initLayer(data);
		if (drawnGeometry?.data !== data || drawnGeometry.adm3 !== adm3Boundaries)
			drawGeometry(data, src);
		restyleCells(data);
	}

	// Nudge the dark basemap so land reads as a surface a shade above the void
	// and water sits below it — gives the dot field something to rest on.
	// Carto layer names vary, so match defensively and skip anything absent.
	function liftBasemap() {
		if (!map || !isDark) return;
		try {
			for (const layer of map.getStyle().layers ?? []) {
				if (layer.type === 'background')
					map.setPaintProperty(layer.id, 'background-color', '#151b24');
				else if (layer.id.includes('water'))
					map.setPaintProperty(layer.id, 'fill-color', '#0b0e13');
			}
		} catch {
			/* basemap has no matching layers; leave the default style */
		}
	}

	function initLayer(d: BlendForecastData, { fit = true } = {}) {
		if (!map) return;
		const existing = map.getSource('blend') as maplibregl.GeoJSONSource | undefined;
		if (existing) {
			drawGeometry(d, existing);
			restyleCells(d);
			return;
		}
		map.addSource('blend', { type: 'geojson', data: buildGeoJson(d, selectedDate, selectedBin) });
		drawnGeometry = { data: d, adm3: adm3Boundaries };
		restyleCells(d);
		map.addLayer({
			id: 'blend-cells',
			type: 'fill',
			source: 'blend',
			paint: {
				'fill-color': ['coalesce', ['feature-state', 'color'], ['get', 'color']],
				'fill-opacity': ['*', onsetDisplay.opacity, CELL_OPACITY],
				'fill-outline-color': dotStroke()
			}
		});
		map.addLayer({
			id: 'blend-outlines',
			type: 'line',
			source: 'blend',
			paint: {
				'line-color': dotStroke(),
				'line-opacity': 0.7,
				'line-width': ['interpolate', ['linear'], ['zoom'], 3, 0.45, 7, 1.2]
			}
		});
		applyCellsDisplay();
		// Outlines shown from the start are drawn once the cells are, so they sit on top.
		if (opening.boundaries?.length) {
			untrack(() => {
				boundaries.clearFromMap();
				boundaries.reloadVisible();
			});
		}
		if (fit) fitToData(d);
	}

	function usesAdm3Polygons(d: BlendForecastData): boolean {
		return d.region_id === 'ethiopia' && usesNamedAreas(d.points);
	}

	function isFeatureCollection(value: unknown): value is GeoJSON.FeatureCollection {
		return (
			typeof value === 'object' &&
			value != null &&
			(value as { type?: unknown }).type === 'FeatureCollection' &&
			Array.isArray((value as { features?: unknown }).features)
		);
	}

	async function loadAdm3Boundaries(d: BlendForecastData) {
		if (!usesAdm3Polygons(d)) return;
		const regionId = d.region_id;
		if (!regionId) return;
		try {
			const { geojson } = await getRegionBoundary(regionId, 'adm3');
			if (!isFeatureCollection(geojson)) throw new Error('ADM3 boundary response was not GeoJSON');
			const joined = buildAdm3ForecastGeoJson(d, geojson, (pt, idx) =>
				stylePoint(d, pt, idx, selectedDate, selectedBin)
			);
			if (!joined) throw new Error('ADM3 boundaries did not match forecast areas');
			adm3Boundaries = geojson;
			boundaryError = null;
			// The view may have changed while the boundaries loaded; draw the current one.
			if (mapReady && data) {
				initLayer(data, { fit: false });
				fitToData(data);
			}
		} catch (e) {
			boundaryError = failureMessage(e);
			adm3Boundaries = null;
			if (mapReady && data) initLayer(data, { fit: false });
		}
	}

	function extendBoundsWithCoordinates(bounds: maplibregl.LngLatBounds, coordinates: unknown) {
		if (!Array.isArray(coordinates)) return;
		if (
			coordinates.length >= 2 &&
			typeof coordinates[0] === 'number' &&
			typeof coordinates[1] === 'number'
		) {
			bounds.extend([coordinates[0], coordinates[1]]);
			return;
		}
		for (const child of coordinates) extendBoundsWithCoordinates(bounds, child);
	}

	// Frame the map on the region's grid points, leaving room for the left rail
	// and bottom scrubber so no dots hide behind the chrome.
	function fitToData(d: BlendForecastData) {
		if (!map || !d.points.length) return;
		const bounds = new maplibregl.LngLatBounds();
		const geojson = buildGeoJson(d, selectedDate, selectedBin);
		if (geojson.features.some((feature) => feature.geometry.type !== 'Point')) {
			for (const feature of geojson.features)
				extendBoundsWithCoordinates(bounds, feature.geometry.coordinates);
		} else {
			for (const pt of d.points) bounds.extend([pt.lon, pt.lat]);
		}
		map.fitBounds(bounds, {
			padding: { top: 48, right: 48, bottom: 80, left: collapsed ? 48 : 240 },
			maxZoom: 6,
			duration: 0
		});
	}

	const BLEND_LAYERS = ['blend-cells', 'blend-outlines'];

	function setCellsVisible(visible: boolean) {
		if (!map) return;
		for (const id of BLEND_LAYERS) {
			if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', visible ? 'visible' : 'none');
		}
	}

	const CELL_OPACITY: maplibregl.ExpressionSpecification = [
		'coalesce',
		['feature-state', 'opacity'],
		['get', 'opacity']
	];

	// The onset cells follow their layer: hidden with it and faded by its opacity.
	// They also wait for the selected view's payload, so the map never disagrees
	// with the legend and controls. Their outlines would draw a grid over a
	// smoothed field.
	function applyCellsDisplay() {
		if (!map) return;
		const { visible, opacity } = onsetDisplay;
		setCellsVisible(data != null && visible);
		if (map.getLayer('blend-cells'))
			map.setPaintProperty('blend-cells', 'fill-opacity', ['*', opacity, CELL_OPACITY]);
		if (map.getLayer('blend-outlines'))
			map.setPaintProperty(
				'blend-outlines',
				'line-opacity',
				gridMode && gridSmooth ? 0 : 0.7 * opacity
			);
	}

	$effect(() => {
		if (mapReady && data && selectedDate) {
			selectedBin; // track
			effectiveColorMode; // track
			soonestColor; // track
			deltaScale; // track
			gridMode; // track
			updateSource();
		}
	});

	// Swap the basemap tiles without moving the camera; setStyle drops our
	// custom layer, so re-add it (and re-lift the land) once the style loads.
	$effect(() => {
		const next = selectedBasemap;
		if (!map || !mapReady || next === appliedBasemap) return;
		appliedBasemap = next;
		map.once('style.load', () => {
			liftBasemap();
			if (data) initLayer(data, { fit: false });
			fieldLayer = null;
			syncFieldLayer();
			for (const layer of fieldLayers) layer.onMap.forget();
			syncFieldLayers();
			// setStyle wipes every custom layer, so drop the manager's stale layer
			// state and re-add the visible boundary levels on top of the cells.
			boundaries.clearFromMap();
			boundaries.reloadVisible();
		});
		map.setStyle(basemapStyle().url);
	});

	// Returns a CSS calc() that positions a tick/label along the track,
	// keeping it inside the 1.4rem insets on each side.
	function tlLeft(i: number, n: number): string {
		const frac = n > 1 ? i / (n - 1) : 0.5;
		return `calc(1.4rem + ${frac} * (100% - 2.8rem))`;
	}

	// Width of the played-so-far fill, from the track's left inset to tick i.
	function tlWidth(i: number, n: number): string {
		const frac = n > 1 ? i / (n - 1) : 0;
		return `calc(${frac} * (100% - 2.8rem))`;
	}

	const dataThrough = $derived(data ? latestIssueDate(data.issue_dates) : null);
	function newestIssueDate(dates: string[]): string {
		return dates.reduce((newest, date) => (date > newest ? date : newest), dates[0] ?? '');
	}

	const dateIndex = $derived(data ? data.issue_dates.indexOf(selectedDate) : -1);
	const dateCount = $derived(data?.issue_dates.length ?? 0);
	const prevDate = $derived(dateIndex > 0 && data ? data.issue_dates[dateIndex - 1] : null);
	const effectiveColorMode = $derived<'window' | 'expected' | 'change'>(
		colorMode === 'change' && !prevDate ? 'window' : colorMode
	);

	const tooltipProbs = $derived(
		tooltipPointIdx != null && data && dateIndex >= 0
			? (data.points[tooltipPointIdx]?.probs[dateIndex] ?? null)
			: null
	);
	const tooltipPassed = $derived(
		tooltipPointIdx != null && data && dateIndex >= 0
			? onsetHasPassed(selectedDate, cellConsensus[tooltipPointIdx] ?? null)
			: false
	);
	$effect(() => {
		void data;
		untrack(() => {
			tooltipPointIdx = null;
			tooltipVisible = false;
		});
	});

	const tooltipShift = $derived.by(() => {
		if (tooltipPointIdx == null || !data || dateIndex <= 0 || !prevDate || tooltipPassed) {
			return null;
		}
		const pt = data.points[tooltipPointIdx];
		if (!pt) return null;
		const row = pt.probs[dateIndex] ?? EMPTY_PROBS;
		const prevRow = pt.probs[dateIndex - 1] ?? null;
		if (!prevRow) return null;
		const targetBin = effectiveColorMode === 'expected' ? argmax(row) : selectedBin;
		return {
			...windowDelta(bins, selectedDate, row, prevDate, prevRow, targetBin),
			isTail: targetBin >= bins.laterIndex
		};
	});

	// Top of the colour ramp for the shown issue date: 100% for weeks, the peak
	// daily probability for days (see probScaleMax). Expected-onset mode scales
	// its certainty fade by the same peak.
	const scaleMax = $derived(
		data && dateIndex >= 0
			? probScaleMax(
					bins,
					data.points.map((pt) => pt.probs[dateIndex] ?? EMPTY_PROBS),
					effectiveColorMode === 'window' ? selectedBin : undefined
				)
			: 1
	);

	const cellDeltas = $derived.by(() => {
		if (!data || dateIndex < 0 || !prevDate) return [];
		const prevIdx = dateIndex - 1;
		return data.points.map((pt, i) => {
			if (onsetHasPassed(selectedDate, cellConsensus[i] ?? null)) return null;
			const row = pt.probs[dateIndex] ?? EMPTY_PROBS;
			const prevRow = pt.probs[prevIdx] ?? null;
			return windowDelta(bins, selectedDate, row, prevDate, prevRow, selectedBin).delta;
		});
	});

	const deltaScale = $derived(deltaScaleMax(cellDeltas));

	const hasNewToHorizon = $derived.by(() => {
		if (!data || dateIndex < 0 || !prevDate) return false;
		for (let i = 0; i < data.points.length; i++) {
			if (onsetHasPassed(selectedDate, cellConsensus[i] ?? null)) continue;
			if (cellDeltas[i] === null) return true;
		}
		return false;
	});

	const noDeltaLabel = $derived(
		selectedBin >= bins.laterIndex ? 'Horizon shifted — not comparable' : 'New to 4-week horizon'
	);

	const passedCellCount = $derived.by(() => {
		if (!data || dateIndex < 0) return 0;
		let count = 0;
		for (let i = 0; i < data.points.length; i++) {
			if (onsetHasPassed(selectedDate, cellConsensus[i] ?? null)) count++;
		}
		return count;
	});

	const passedLegendLabel = $derived.by(() => {
		const total = data?.points.length ?? 0;
		if (passedCellCount <= 0 || total <= 0) return null;
		if (passedCellCount === total) return 'Peak onset window passed for all cells';
		if (passedCellCount * 2 >= total) {
			return `Peak onset window passed (${passedCellCount} of ${total} cells)`;
		}
		return 'Peak onset window passed';
	});

	const inlineLegendTitle = $derived.by(() => {
		if (effectiveColorMode === 'expected') return 'Most likely onset';
		if (effectiveColorMode === 'change' && prevDate) {
			if (selectedBin >= bins.laterIndex) {
				return `Shift in >4-week tail vs ${fmtDate(prevDate)}`;
			}
			return `Shift in ${bins.labels[selectedBin]} (${binDateLabel(bins, selectedDate, selectedBin)}) vs ${fmtDate(prevDate)}`;
		}
		if (view.resolution === 'daily' && selectedDate && selectedBin < bins.laterIndex) {
			return `${binDateLabel(bins, selectedDate, selectedBin)} probability`;
		}
		return `${bins.labels[selectedBin]} probability`;
	});

	function withoutKey<T>(record: Record<string, T>, key: string): Record<string, T> {
		const { [key]: _removed, ...rest } = record;
		return rest;
	}

	async function loadView(v: BlendForecastView) {
		const key = viewKey(v);
		if (requestedViews.has(key)) return;
		requestedViews.add(key);
		viewErrors = withoutKey(viewErrors, key);
		try {
			const payload = await getBlendForecast(jobId, v);
			payloads = { ...payloads, [key]: payload };
		} catch (e) {
			const message = failureMessage(e);
			viewErrors = { ...viewErrors, [key]: message };
			// Selecting this view again retries it.
			requestedViews.delete(key);
		}
	}

	$effect(() => {
		const v = view;
		// Track only the selected view; loadView reads and writes the error map.
		untrack(() => void loadView(v));
	});

	// A forecaster wants the newest issue first; views share issue dates, but the
	// selection is kept valid if one ever differs.
	$effect(() => {
		if (data && !data.issue_dates.includes(selectedDate))
			selectedDate = newestIssueDate(data.issue_dates);
	});

	let adm3Requested = false;
	$effect(() => {
		if (!data || adm3Requested) return;
		adm3Requested = true;
		void loadAdm3Boundaries(data);
	});

	function setBin(idx: number) {
		selectedBins = { ...selectedBins, [view.resolution]: idx };
	}

	function selectBin(idx: number) {
		stopWindowPlay();
		setBin(idx);
	}

	// While playing the windows, the controls and vector cells follow the nearest one.
	$effect(() => {
		if (!windowPlayback.playing) return;
		const nearest = Math.round(windowPlayback.position) % (bins.laterIndex + 1);
		if (nearest !== untrack(() => selectedBin)) untrack(() => setBin(nearest));
	});

	function toggleWindowPlay() {
		if (windowPlayback.playing) return stopWindowPlay();
		stopPlay();
		windowPlayback.seek(selectedBin);
		windowPlayback.toggle();
	}

	function stopWindowPlay() {
		if (!windowPlayback.playing) return;
		windowPlayback.stop();
		setBin(windowPlayback.position);
	}

	// ---- Window chances on the GPU ---------------------------------------------
	//
	// A forecast on a regular grid also has an onset map store per view. The
	// selected window's chance is drawn from it with the field layer, one frame per
	// issue date. District areas and the other colour modes stay vector.
	const ONSET_VARIABLE = 'onset_prob';
	const FIELD_LAYER_ID = 'blend-field';

	let onsetSources: Promise<OnsetMapSource[]> | null = null;
	let onsetStores = $state.raw<Record<string, FieldStore | null>>({});
	let gridFrames = $state.raw<{ view: string; frames: FieldFrames } | null>(null);
	// How each map layer is shown. Onset chances open alone and as cells; the
	// forecast's fields open smoothed, once switched on.
	const ONSET_LAYER = 'onset';
	let layerDisplay = $state<Record<string, LayerDisplay>>({
		[ONSET_LAYER]: { visible: true, opacity: 1, smooth: false },
		...Object.fromEntries(
			MAP_OVERLAYS.map((o) => [o.id, { visible: false, opacity: 1, smooth: true }])
		)
	});
	const onsetDisplay = $derived(layerDisplay[ONSET_LAYER]);
	const gridSmooth = $derived(onsetDisplay.smooth);
	let fieldLayer: FieldLayer | null = null;

	const onsetStore = $derived(onsetStores[viewKey(view)] ?? null);
	let leadFrames = $state.raw<{ view: string; date: string; frames: FieldFrames } | null>(null);
	const leadAxis = $derived(
		windowPlayback.playing && leadFrames?.view === viewKey(view) && leadFrames.date === selectedDate
	);
	const shownFrames = $derived(leadAxis ? leadFrames!.frames : (gridFrames?.frames ?? null));

	const gridMode = $derived(
		gridFrames?.view === viewKey(view) &&
			effectiveColorMode === 'window' &&
			data != null &&
			!usesAdm3Polygons(data)
	);

	async function openOnsetStore(v: BlendForecastView): Promise<FieldStore | null> {
		onsetSources ??= getOnsetMapSources(jobId).catch(() => []);
		const source = (await onsetSources).find(
			(s) => s.model === v.model && s.resolution === v.resolution
		);
		if (!source) return null;
		// A store that cannot be read leaves the map on its vector cells.
		return openFieldStore(mapStoreUrl(source), source.variables, mapStoreFetch).catch(() => null);
	}

	async function loadBinFrames(
		store: FieldStore,
		issueDates: string[],
		bin: number
	): Promise<FieldFrames> {
		const order = storeIssueOrder(store.issueDays, issueDates);
		if (order.includes(-1)) throw new Error('The map store does not match the forecast');
		const perIssue = await Promise.all(order.map((i) => store.frames(ONSET_VARIABLE, i)));
		return binAcrossIssues(perIssue, bin);
	}

	$effect(() => {
		const v = view;
		const key = viewKey(v);
		if (key in untrack(() => onsetStores)) return;
		onsetStores = { ...untrack(() => onsetStores), [key]: null };
		void openOnsetStore(v).then((store) => (onsetStores = { ...onsetStores, [key]: store }));
	});

	// Cells whose onset has passed by an issue date draw grey there, as the vector
	// cells do without the field layer, and smooth along with the rest of the field.
	const passedCells = $derived.by((): FrameCell[] => {
		if (!data) return [];
		const d = data;
		return d.points.flatMap((pt, i) =>
			d.issue_dates.flatMap((issue, frame) =>
				onsetHasPassed(issue, cellConsensus[i] ?? null) ? [{ frame, lat: pt.lat, lon: pt.lon }] : []
			)
		);
	});

	$effect(() => {
		const store = onsetStore;
		const d = data;
		const bin = selectedBin;
		const passed = passedCells;
		const key = viewKey(view);
		// Playing the windows shows one issue date's frames; restack once it stops.
		if (!store || !d || windowPlayback.playing) return;
		let current = true;
		loadBinFrames(store, d.issue_dates, bin).then(
			(frames) => current && (gridFrames = { view: key, frames: muteCells(frames, passed) }),
			() => current && (gridFrames = null)
		);
		return () => (current = false);
	});

	// One issue date's windows, for playing through them on the field layer.
	$effect(() => {
		const store = onsetStore;
		const d = data;
		const date = selectedDate;
		const passed = passedCells;
		const key = viewKey(view);
		if (!store || !d || !windowPlayback.playing) return;
		const [storeIndex] = storeIssueOrder(store.issueDays, [date]);
		const issue = d.issue_dates.indexOf(date);
		if (storeIndex < 0) return;
		let current = true;
		store.frames(ONSET_VARIABLE, storeIndex).then(
			(frames) => {
				if (!current) return;
				const windows = Array.from({ length: frames.steps }, (_, w) => w);
				const cleared = passed
					.filter((cell) => cell.frame === issue)
					.flatMap((cell) => windows.map((w) => ({ ...cell, frame: w })));
				leadFrames = { view: key, date, frames: muteCells(frames, cleared) };
			},
			() => {}
		);
		return () => (current = false);
	});

	// The country the forecast covers. Smoothed, the field is clipped to its border
	// rather than to the coarse cells, which rarely follow a coastline.
	const regionArea = new RegionArea(() => data?.region_id ?? regionId);

	$effect(() => {
		if (onsetStore || fieldLayers.some((l) => l.data.grid)) regionArea.load();
	});

	const areaMask = $derived(regionArea.maskFor(onsetStore?.grid));

	$effect(() => {
		const mask = areaMask;
		fieldLayer?.setArea(mask);
	});

	function fieldFrame(): number {
		if (leadAxis) return windowPlayback.position;
		return issuePlayback.playing ? issuePlayback.position : Math.max(dateIndex, 0);
	}

	function fieldView(): FieldView {
		return {
			frame: fieldFrame(),
			smooth: gridSmooth,
			scaleMin: 0,
			scaleMax,
			fadeBelow: 0,
			opacity: 0.9 * onsetDisplay.opacity,
			muted: { colour: ONSET_PASSED_COLOR, opacity: PASSED_OPACITY * onsetDisplay.opacity }
		};
	}

	function onsetRamp(): (t: number) => string {
		const flip = reversed;
		return (t) => rampColor(t, flip);
	}

	function removeFieldLayer() {
		if (map?.getLayer(FIELD_LAYER_ID)) map.removeLayer(FIELD_LAYER_ID);
		fieldLayer = null;
	}

	function syncFieldLayer() {
		if (!map) return;
		if (!gridMode || !shownFrames || !onsetDisplay.visible) return removeFieldLayer();
		if (fieldLayer && map.getLayer(FIELD_LAYER_ID)) return fieldLayer.setFrames(shownFrames);
		fieldLayer = new FieldLayer(FIELD_LAYER_ID, shownFrames, onsetRamp(), fieldView());
		fieldLayer.setArea(areaMask);
		// Beneath the vector cells, which stay for hover, clicks and outlines.
		map.addLayer(fieldLayer, map.getLayer('blend-cells') ? 'blend-cells' : undefined);
	}

	$effect(() => {
		if (!mapReady) return;
		void gridMode;
		void shownFrames;
		void onsetDisplay.visible;
		untrack(syncFieldLayer);
	});

	$effect(() => {
		const next = fieldView();
		fieldLayer?.setView(next);
	});

	$effect(() => {
		const ramp = onsetRamp();
		fieldLayer?.setRamp(ramp);
	});

	$effect(() => {
		if (!mapReady) return;
		void onsetDisplay.visible;
		void onsetDisplay.opacity;
		void gridMode;
		void gridSmooth;
		void data;
		untrack(applyCellsDisplay);
	});

	// ---- The forecast's fields as map layers ---------------------------------------
	//
	// Each layer in map-layers/overlays.ts loads and draws on its own, for the issue
	// date and window on the map: above the onset cells, beneath their outlines.
	let fieldSources = $state.raw<RainfallMapSource[]>([]);

	$effect(() => {
		const id = jobId;
		let current = true;
		getRainfallMapSources(id).then(
			(sources) => current && (fieldSources = sources),
			() => current && (fieldSources = [])
		);
		return () => (current = false);
	});

	// While playing dates, overlays draw the date playback last passed and blend it into
	// the next; the controls meanwhile follow the nearest date.
	const overlayIssueIndex = $derived(
		issuePlayback.playing ? Math.floor(issuePlayback.position) : dateIndex
	);
	const overlayIssueIso = $derived(data?.issue_dates[overlayIssueIndex] ?? (selectedDate || null));
	const overlayNextIssueIso = $derived(
		issuePlayback.playing ? (data?.issue_dates[overlayIssueIndex + 1] ?? null) : null
	);
	// Likewise while playing windows: the window last passed, blending into the next.
	const overlayBin = $derived(
		windowPlayback.playing ? Math.floor(windowPlayback.position) : selectedBin
	);
	const anyPlaying = $derived(issuePlayback.playing || windowPlayback.playing);

	const fieldLayers = MAP_OVERLAYS.map((overlay) => ({
		overlay,
		data: new ForecastOverlay(overlay, (): OverlayWanted => ({
			sources: fieldSources,
			shown: layerDisplay[overlay.id].visible,
			issueIso: overlayIssueIso,
			nextIssueIso: overlayNextIssueIso,
			lead: overlayLead(overlay, bins, overlayBin)
		})),
		onMap: new OverlayOnMap(`blend-layer-${overlay.id}`)
	}));
	type FieldMapLayer = (typeof fieldLayers)[number];

	/** The frames a layer draws: the shown date's, or a nearby date's while those load. */
	function drawnFrames(
		field: FieldMapLayer['data']
	): { frames: FieldFrames; frame: number } | null {
		if (field.drawn && field.frames) return { frames: field.frames, frame: field.frame };
		return field.standIn;
	}

	/** Where playback is for one layer; read every animation frame, so kept out of the drawings. */
	function overlayMotion({ data: field, overlay }: FieldMapLayer): OverlayMotion {
		return { frame: windowPlaybackPosition(field, overlay), nextShare: issuePlayback.position % 1 };
	}

	/** The window's frame; while playing windows, part way into the next window's. */
	function windowPlaybackPosition(field: FieldMapLayer['data'], overlay: MapOverlay): number {
		const drawn = drawnFrames(field);
		if (!drawn) return -1;
		if (!windowPlayback.playing) return drawn.frame;
		const frame = windowPlaybackFrame(overlay, drawn.frames, bins, windowPlayback.position);
		return frame < 0 ? drawn.frame : frame;
	}

	/** The layers this forecast has data for, whether shown or not. */
	const offeredFieldLayers = $derived(fieldLayers.filter((l) => l.data.sources.length > 0));
	const fieldMasks = $derived(fieldLayers.map((l) => regionArea.maskFor(l.data.grid)));
	const fieldDrawings = $derived(
		fieldLayers.map((layer, i): OverlayDrawing | null => {
			const { data: field, overlay } = layer;
			const drawn = drawnFrames(field);
			if (!drawn) return null;
			const { opacity, smooth } = layerDisplay[overlay.id];
			return {
				overlay,
				frames: drawn.frames,
				frame: drawn.frame,
				next: issuePlayback.playing && field.drawn ? field.nextFrames : null,
				display: { opacity, smooth },
				area: fieldMasks[i]
			};
		})
	);
	const fieldMotions = $derived(fieldLayers.map(overlayMotion));
	/** Whether a shown layer draws one onset window, so the window picker applies. */
	const windowInUse = $derived(
		(onsetDisplay.visible && effectiveColorMode !== 'expected') ||
			offeredFieldLayers.some((l) => layerDisplay[l.overlay.id].visible)
	);

	function syncFieldLayers() {
		const shown = map;
		if (!shown) return;
		fieldLayers.forEach((layer, i) =>
			layer.onMap.draw(shown, fieldDrawings[i], fieldMotions[i], 'blend-outlines')
		);
	}

	$effect(() => {
		if (!mapReady) return;
		void fieldDrawings;
		void fieldMotions;
		untrack(syncFieldLayers);
	});

	/**
	 * Each drawn field's value under the pointer. Only the shown date's own frames are
	 * read out, and none while playing, when what is drawn sits between two dates or windows.
	 */
	const tooltipReadings = $derived(
		fieldDrawings.flatMap((drawing, i) => {
			if (!drawing || anyPlaying || !fieldLayers[i].data.drawn) return [];
			const value = valueAt(drawing.frames, tooltipLon, tooltipLat, drawing.frame);
			const mask = drawing.area;
			const clipped =
				drawing.display.smooth && mask != null && !insideArea(mask, tooltipLon, tooltipLat);
			if (value == null || clipped) return [];
			const reading = drawing.overlay.reading(value, drawing.frames.descriptor.encoding.max);
			return [{ id: drawing.overlay.id, text: `${drawing.overlay.quantity} · ${reading}` }];
		})
	);

	function fieldLegend(layer: FieldMapLayer) {
		const { overlay, data } = layer;
		const model = modelDisplayName(data.source?.model_id ?? '');
		const window = bins.labels[selectedBin]?.toLowerCase() ?? '';
		const frames = drawnFrames(data)?.frames;
		return {
			id: overlay.id,
			title: `${model} ${overlay.quantity.toLowerCase()}, ${window}`,
			bands: frames ? fillBands(overlay.style, frames) : null,
			units: frames?.descriptor.units ?? ''
		};
	}

	const fieldLegends = $derived(fieldLayers.filter((l) => drawnFrames(l.data)).map(fieldLegend));

	function fieldGapNote(layer: FieldMapLayer): string | null {
		const quantity = layer.overlay.quantity.toLowerCase();
		switch (layer.data.gap) {
			case 'no-lead':
				return selectedBin >= bins.laterIndex
					? `Shown for set windows, not for “${bins.labels[bins.laterIndex]}”.`
					: `This forecast’s ${quantity} does not reach this window.`;
			case 'no-issue':
				return `This forecast has no ${quantity} for this issue date.`;
			case 'failed':
				return `The ${quantity} could not be loaded.`;
			case 'loading':
				return layer.data.standIn
					? `Showing a nearby issue date while this date’s ${quantity} loads.`
					: null;
			default:
				return null;
		}
	}

	const ONSET_VIEW_NAMES = {
		window: 'By window',
		expected: 'Expected onset',
		change: 'Shift vs prev'
	} as const;

	const onsetSummary = $derived(
		offersModelChoice && resolution === 'weekly'
			? `${ONSET_VIEW_NAMES[effectiveColorMode]} · ${weeklyModel === 'daily_model' ? 'Day' : 'Week'}-level blend`
			: ONSET_VIEW_NAMES[effectiveColorMode]
	);

	function fieldSummary(layer: FieldMapLayer): string {
		const model = modelDisplayName(layer.data.source?.model_id ?? '');
		const missing = layer.data.gap && layer.data.gap !== 'loading';
		return missing ? `${model} · nothing here` : model;
	}

	const layerRows = $derived.by((): LayerRow[] => [
		{
			id: ONSET_LAYER,
			label: `Chance of ${onsetName.toLowerCase()}`,
			summary: onsetSummary,
			visible: onsetDisplay.visible
		},
		...offeredFieldLayers.map((layer) => ({
			id: layer.overlay.id,
			label: layer.overlay.label,
			summary: fieldSummary(layer),
			visible: layerDisplay[layer.overlay.id].visible
		}))
	]);
	let openLayer = $state<string | null>(ONSET_LAYER);

	function setLayerVisible(id: string, visible: boolean) {
		layerDisplay[id].visible = visible;
	}

	function fieldLayerById(id: string): FieldMapLayer | null {
		return fieldLayers.find((layer) => layer.overlay.id === id) ?? null;
	}

	// While playing, the controls and vector cells follow the nearest issue date.
	$effect(() => {
		if (!issuePlayback.playing || !data) return;
		const nearest = data.issue_dates[Math.round(issuePlayback.position)];
		if (nearest && nearest !== untrack(() => selectedDate)) selectedDate = nearest;
	});

	function selectDate(d: string) {
		stopPlay();
		stopWindowPlay();
		selectedDate = d;
	}

	function stepDate(dir: 1 | -1) {
		stopPlay();
		stopWindowPlay();
		if (!data) return;
		const next = dateIndex + dir;
		if (next >= 0 && next < data.issue_dates.length) selectedDate = data.issue_dates[next];
	}

	function togglePlay() {
		if (issuePlayback.playing) return stopPlay();
		if (!data?.issue_dates.length) return;
		stopWindowPlay();
		issuePlayback.seek(dateIndex);
		issuePlayback.toggle();
	}

	function stopPlay() {
		if (!issuePlayback.playing) return;
		issuePlayback.stop();
		const settled = data?.issue_dates[issuePlayback.position];
		if (settled) selectedDate = settled;
	}

	function monthMarkers(dates: string[]) {
		const seen = new Set<string>();
		return dates.flatMap((d, i) => {
			const ym = d.slice(0, 7);
			if (seen.has(ym)) return [];
			seen.add(ym);
			return [{ label: monthLabel(d), i }];
		});
	}

	const onsetName = $derived(onsetEventName(data?.region_id ?? regionId));

	// Plain-language statement of what the colors mean, tied to the current
	// selection so the reader never has to infer the reference frame.
	const caption = $derived.by(() => {
		if (effectiveColorMode === 'expected') {
			const unit = view.resolution === 'daily' ? 'day' : 'window';
			return `Most likely onset ${unit} per location. Fainter dots mean the timing is less certain.`;
		}
		if (effectiveColorMode === 'change' && prevDate) {
			const target =
				selectedBin >= bins.laterIndex ? 'beyond the 4-week horizon' : binPhrase(selectedBin);
			return `Change in ${onsetName.toLowerCase()} chance ${target} compared with ${fmtDate(prevDate)}.`;
		}
		const thr = data?.onset_threshold;
		const onset = `${onsetName.toLowerCase()}${thr != null ? ` (rainfall ≥ ${thr} mm)` : ''}`;
		return `Chance ${onset} begins ${binPhrase(selectedBin)}.`;
	});

	function exportTitle() {
		const expected = `Most likely ${view.resolution === 'daily' ? 'day' : 'week'} of ${onsetName.toLowerCase()}`;
		return forecastMapTitle({
			what: effectiveColorMode === 'expected' ? expected : caption,
			issued: formatIssueDate(selectedDate),
			area: exportContext?.area ?? data?.region_name,
			blend:
				availableViews.length > 1
					? view.model === 'daily_model'
						? 'Day-level blend'
						: 'Week-level blend'
					: null
		});
	}

	function exportText(issued: string): MapImageText {
		return {
			...exportTitle(),
			legend: forecastLegend({
				colorMode: effectiveColorMode,
				daily: view.resolution === 'daily',
				reversed,
				bins,
				scaleMax,
				deltaMax: deltaScale,
				soonest: binDateLabel(bins, issued, 0)
			}),
			credit: mapCredit(selectedBasemap, boundaries.visibleLayers.length > 0)
		};
	}

	function exportCsv() {
		if (!data || !selectedDate) return;
		const csv = buildForecastBriefingCsv({
			data,
			bins,
			selectedDate,
			selectedBin,
			cellConsensus
		});
		downloadForecastCsv(
			forecastBriefingFilename(exportContext?.area ?? regionId, selectedDate, view.resolution),
			csv
		);
	}

	let packingBriefing = $state(false);
	let briefingError = $state<string | null>(null);

	$effect(() => {
		void jobId;
		void selectedDate;
		void view.model;
		void view.resolution;
		untrack(() => {
			briefingError = null;
		});
	});

	async function exportBriefingPack() {
		if (!map || !data || !selectedDate || packingBriefing) return;
		if (fieldLayers.some((l) => l.data.standIn)) {
			briefingError = 'The map is still loading this issue date. Try again in a moment.';
			return;
		}
		// Snapshot reactive inputs before awaiting map capture so mid-export view
		// changes cannot mix map.png from one state with CSV/HTML from another.
		const snapshotData = data;
		const snapshotBins = bins;
		const snapshotDate = selectedDate;
		const snapshotBin = selectedBin;
		const snapshotConsensus = cellConsensus;
		const snapshotResolution = view.resolution;
		const snapshotModel = view.model;
		const snapshotColorMode = effectiveColorMode;
		const snapshotArea = exportContext?.area ?? snapshotData.region_name ?? regionId;
		const { title, subtitle } = exportTitle();
		const text = exportText(snapshotDate);

		packingBriefing = true;
		briefingError = null;
		try {
			const pngBlob = await renderMapImageBlob(map, text);
			const mapPngBytes = new Uint8Array(await pngBlob.arrayBuffer());
			const zipBytes = buildBriefingPackZip({
				data: snapshotData,
				bins: snapshotBins,
				selectedDate: snapshotDate,
				selectedBin: snapshotBin,
				cellConsensus: snapshotConsensus,
				title,
				subtitle,
				area: snapshotArea,
				resolution: snapshotResolution,
				blendModel: snapshotModel,
				colorMode: snapshotColorMode,
				mapPngBytes
			});
			downloadBriefingPackZip(
				forecastBriefingPackFilename(snapshotArea, snapshotDate, snapshotResolution),
				zipBytes
			);
		} catch {
			briefingError =
				'Could not build the briefing pack. Try again once the map has finished drawing.';
		} finally {
			packingBriefing = false;
		}
	}

	// "in Week 2 (Jun 9–Jun 15)", "on Jun 12", or "after Jun 29" for the shown forecast.
	function binPhrase(idx: number): string {
		if (!selectedDate) {
			return idx === bins.laterIndex ? 'more than 4 weeks after issue' : `in ${bins.labels[idx]}`;
		}
		const dates = binDateLabel(bins, selectedDate, idx);
		if (idx === bins.laterIndex) return dates;
		return view.resolution === 'daily' ? `on ${dates}` : `in ${bins.labels[idx]} (${dates})`;
	}

	// The day selector's readout: the calendar date, with its lead day for context.
	function dayBinLabel(idx: number): string {
		if (!selectedDate) return bins.labels[idx];
		if (idx === bins.laterIndex)
			return `${bins.labels[idx]} (${binDateLabel(bins, selectedDate, idx)})`;
		return `${binDateLabel(bins, selectedDate, idx)} · ${bins.labels[idx]}`;
	}

	function nearestPointIndex(lng: number, lat: number): number | null {
		if (!data) return null;
		let bestIdx: number | null = null;
		let bestDist = Infinity;
		for (let i = 0; i < data.points.length; i++) {
			const pt = data.points[i];
			const d = (pt.lon - lng) ** 2 + (pt.lat - lat) ** 2;
			if (d < bestDist) {
				bestDist = d;
				bestIdx = i;
			}
		}
		return bestDist < 4 ? bestIdx : null; // ~2 degrees snap radius
	}

	function featurePointIndex(point: maplibregl.PointLike): number | null {
		if (!map || !data) return null;
		const features = map.queryRenderedFeatures(point, {
			layers: ['blend-cells'].filter((id) => map?.getLayer(id))
		});
		const idx = Number(features[0]?.properties?.idx);
		return Number.isInteger(idx) && data.points[idx] ? idx : null;
	}

	function selectFeatureCell(e: maplibregl.MapMouseEvent) {
		const idx = featurePointIndex(e.point);
		const pt = idx != null && data ? (data.points[idx] ?? null) : null;
		if (pt) selectedCellKey = pointKey(pt);
	}

	onMount(() => {
		if (!mapHost) return;
		map = new maplibregl.Map({
			container: mapHost,
			style: basemapStyle().url,
			center: [20, 10],
			zoom: 1.8,
			attributionControl: false
		});
		map.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
		map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
		// A host's view is ready once the style is in, which is all the cells need:
		// `load` also waits for every basemap tile, and inside a workspace run view it
		// has been seen never to fire. The Forecasts page keeps waiting for `load`.
		map.once(initialView ? 'style.load' : 'load', () => {
			mapReady = true;
			liftBasemap();
			if (data) initLayer(data);
		});

		// Keep the GL canvas fitted as the rail collapses/expands (and on any
		// container resize); fires through the width transition for a smooth redraw.
		resizeObserver = new ResizeObserver(() => map?.resize());
		resizeObserver.observe(mapHost);

		map.on('mousemove', (e) => {
			tooltipX = e.point.x + 16;
			tooltipY = e.point.y - 10;
			tooltipLat = e.lngLat.lat;
			tooltipLon = e.lngLat.lng;
			tooltipVisible = true;
			tooltipPointIdx = featurePointIndex(e.point) ?? nearestPointIndex(e.lngLat.lng, e.lngLat.lat);
		});
		map.on('mouseout', () => {
			tooltipVisible = false;
			tooltipPointIdx = null;
		});

		// Click a grid cell to open its season inspector.
		map.on('click', 'blend-cells', selectFeatureCell);
		map.on('mouseenter', 'blend-cells', () => {
			if (map) map.getCanvas().style.cursor = 'pointer';
		});
		map.on('mouseleave', 'blend-cells', () => {
			if (map) map.getCanvas().style.cursor = '';
		});
	});

	onDestroy(() => {
		stopPlay();
		stopWindowPlay();
		resizeObserver?.disconnect();
		map?.remove();
		map = null;
	});
</script>

{#snippet layerSettings(id: string)}
	{#if id === ONSET_LAYER}
		{@render onsetSettings()}
	{:else}
		{@const layer = fieldLayerById(id)}
		{#if layer}
			{@render fieldSettings(layer)}
		{/if}
	{/if}
{/snippet}

{#snippet shadingControl(id: string)}
	<div class="setting">
		<span class="rail-label">Shading</span>
		<div class="mode-toggle">
			<button
				class:active={!layerDisplay[id].smooth}
				onclick={() => (layerDisplay[id].smooth = false)}>Cells</button
			>
			<button
				class:active={layerDisplay[id].smooth}
				onclick={() => (layerDisplay[id].smooth = true)}>Smooth</button
			>
		</div>
	</div>
{/snippet}

{#snippet opacityControl(id: string)}
	{@const percent = Math.round(layerDisplay[id].opacity * 100)}
	<div class="setting">
		<label class="rail-label" for="opacity-{id}">Opacity</label>
		<div class="opacity-row">
			<input
				id="opacity-{id}"
				class="day-slider"
				type="range"
				min="0"
				max="100"
				step="5"
				value={percent}
				aria-valuetext="{percent}%"
				oninput={(e) => (layerDisplay[id].opacity = Number(e.currentTarget.value) / 100)}
			/>
			<span class="opacity-value">{percent}%</span>
		</div>
	</div>
{/snippet}

{#snippet onsetSettings()}
	{#if offersModelChoice && resolution === 'weekly'}
		<div class="setting">
			<span class="rail-label">Blend</span>
			<div class="mode-toggle">
				<button
					class:active={weeklyModel === 'weekly_model'}
					onclick={() => (weeklyModel = 'weekly_model')}
				>
					Week-level blend
				</button>
				<button
					class:active={weeklyModel === 'daily_model'}
					onclick={() => (weeklyModel = 'daily_model')}
				>
					Day-level blend
				</button>
			</div>
		</div>
	{/if}

	<div class="setting">
		<span class="rail-label">View</span>
		<div class="mode-toggle">
			<button class:active={effectiveColorMode === 'window'} onclick={() => (colorMode = 'window')}>
				By window
			</button>
			<button
				class:active={effectiveColorMode === 'expected'}
				onclick={() => (colorMode = 'expected')}
			>
				Expected onset
			</button>
			<button
				class:active={effectiveColorMode === 'change'}
				disabled={!prevDate}
				title="Select an issue date after the first to see probability shifts"
				onclick={() => (colorMode = 'change')}
			>
				Shift vs prev
			</button>
		</div>
	</div>

	{#if effectiveColorMode !== 'change'}
		<div class="setting">
			<span class="rail-label">Soonest onset color</span>
			<div class="mode-toggle">
				<button class:active={soonestColor === 'yellow'} onclick={() => (soonestColor = 'yellow')}>
					Yellow
				</button>
				<button class:active={soonestColor === 'purple'} onclick={() => (soonestColor = 'purple')}>
					Purple
				</button>
			</div>
		</div>
	{/if}

	{#if gridMode}
		{@render shadingControl(ONSET_LAYER)}
	{/if}
	{@render opacityControl(ONSET_LAYER)}

	<details class="setting layer-legend">
		<summary class="rail-label">Legend</summary>
		<p class="legend-caption">{caption}</p>
		{#if effectiveColorMode === 'change'}
			<div class="legend-bar" style="background: {deltaGradient()}"></div>
			<div class="legend-ticks">
				<span></span>
				<span></span>
				<span></span>
			</div>
			<div class="legend-labels">
				<span>-{fmtProb(deltaScale)}</span>
				<span>0%</span>
				<span>+{fmtProb(deltaScale)}</span>
			</div>
			{#if hasNewToHorizon}
				<div class="swatch-item passed-note">
					<span class="swatch" style="background: {NO_DELTA_COLOR}"></span>
					<span>{noDeltaLabel}</span>
				</div>
			{/if}
		{:else if effectiveColorMode === 'window'}
			<div class="legend-bar" style="background: {probGradient(reversed)}"></div>
			<div class="legend-ticks">
				<span></span>
				<span></span>
				<span></span>
			</div>
			<div class="legend-labels">
				<span>0%</span>
				<span>{fmtProb(scaleMax / 2)}</span>
				<span>{fmtProb(scaleMax)}</span>
			</div>
			{#if scaleMax < 1}
				<p class="legend-note">
					Daily chances are small, so the scale tops out at this forecast's highest daily chance.
				</p>
			{/if}
		{:else if view.resolution === 'daily'}
			<div class="legend-bar" style="background: {windowGradient(reversed)}"></div>
			<div class="legend-labels">
				<span>{selectedDate ? binDateLabel(bins, selectedDate, 0) : bins.labels[0]}</span>
				<span>Later</span>
			</div>
		{:else}
			<div class="window-swatches">
				{#each bins.labels as label, i (label)}
					<div class="swatch-item">
						<span class="swatch" style="background: {windowColor(bins, i, reversed)}"></span>
						<span>{label}</span>
					</div>
				{/each}
			</div>
		{/if}
		<div class="swatch-item passed-note">
			<span class="swatch" style="background: {ONSET_PASSED_COLOR}"></span>
			<span>Peak onset window passed</span>
		</div>
		<p class="legend-note">
			Gray means this forecast was issued after onset likely began here, so its outlook no longer
			applies. {ONSET_ESTIMATE_CAVEAT}
		</p>
	</details>
{/snippet}

{#snippet fieldSettings(layer: FieldMapLayer)}
	{@const id = layer.overlay.id}
	{@const note = layerDisplay[id].visible ? fieldGapNote(layer) : null}
	{#if layer.data.sources.length > 1}
		<div class="setting">
			<label class="rail-label" for="layer-model-{id}">Model</label>
			<select
				id="layer-model-{id}"
				class="rail-select"
				value={layer.data.source?.model_id}
				onchange={(e) => (layer.data.model = e.currentTarget.value)}
			>
				{#each layer.data.sources as source (source.model_id)}
					<option value={source.model_id}>{modelDisplayName(source.model_id)}</option>
				{/each}
			</select>
		</div>
	{/if}
	{@render shadingControl(id)}
	{@render opacityControl(id)}
	{#if note}
		<p class="legend-note">{note}</p>
	{/if}
	{#if layer.data.drawn}
		{@const legend = fieldLegend(layer)}
		<details class="setting layer-legend">
			<summary class="rail-label">Legend</summary>
			<p class="legend-caption">{legend.title}</p>
			{#if legend.bands}
				<BandLegend bands={legend.bands} units={legend.units} />
			{/if}
		</details>
	{/if}
{/snippet}

{#snippet windowPlayButton()}
	<button
		class="week-btn"
		class:active={windowPlayback.playing}
		aria-label={windowPlayback.playing ? 'Pause the onset windows' : 'Play the onset windows'}
		onclick={toggleWindowPlay}
	>
		{windowPlayback.playing ? '❙❙ Pause' : '▶ Play windows'}
	</button>
{/snippet}

<div class="blend-map-wrap" class:fullscreen>
	<aside class="control-rail" class:collapsed data-tour="forecast-controls">
		<div class="rail-top">
			<div class="rail-header">
				<span class="rail-title">{onsetName}</span>
				<button class="rail-collapse" aria-label="Hide controls" onclick={() => (collapsed = true)}>
					«
				</button>
			</div>
			{#if data?.onset_definition}
				<p class="rail-def">
					{#if data.region_name}<span class="rail-def-region">{data.region_name}</span>{/if}
					{data.onset_definition}
				</p>
			{/if}
			{#if dataThrough}
				<p class="rail-def">Data through {formatIssueDate(dataThrough)}</p>
			{/if}
		</div>

		<div class="rail-group">
			<span class="rail-label">Layers</span>
			<MapLayerList
				layers={layerRows}
				open={openLayer}
				onToggle={setLayerVisible}
				onOpen={(id) => (openLayer = id)}
				settings={layerSettings}
			/>
		</div>

		{#if (offersDailyView && onsetDisplay.visible) || windowInUse}
			<div class="rail-group">
				<span class="rail-label">Forecast window</span>
				{#if offersDailyView}
					<div class="mode-toggle">
						<button class:active={resolution === 'weekly'} onclick={() => (resolution = 'weekly')}>
							By week
						</button>
						<button class:active={resolution === 'daily'} onclick={() => (resolution = 'daily')}>
							By day
						</button>
					</div>
				{/if}
				{#if windowInUse && view.resolution === 'weekly'}
					<div class="week-buttons">
						{#each bins.labels as label, i (label)}
							<button
								class="week-btn"
								class:active={i === selectedBin}
								onclick={() => selectBin(i)}
							>
								{label}
							</button>
						{/each}
						{@render windowPlayButton()}
					</div>
				{:else if windowInUse}
					<span class="day-readout">{dayBinLabel(selectedBin)}</span>
					<input
						class="day-slider"
						type="range"
						min="0"
						max={bins.laterIndex}
						step="1"
						value={selectedBin}
						aria-label="Forecast day"
						aria-valuetext={dayBinLabel(selectedBin)}
						oninput={(e) => selectBin(Number(e.currentTarget.value))}
					/>
					<div class="day-slider-ends">
						<span>{selectedDate ? binDateLabel(bins, selectedDate, 0) : bins.labels[0]}</span>
						<span>Later</span>
					</div>
					{@render windowPlayButton()}
				{/if}
			</div>
		{/if}

		<div class="rail-group">
			<span class="rail-label" id="basemap-label">Base map</span>
			<select class="rail-select" aria-labelledby="basemap-label" bind:value={selectedBasemap}>
				{#each basemapChoices as style (style.id)}
					<option value={style.id}>{style.label}</option>
				{/each}
			</select>
		</div>

		{#if regionId}
			<div class="rail-group">
				<span class="rail-label">Admin boundaries</span>
				<div class="mode-toggle">
					{#each boundaryLevels as level (level)}
						<button
							class:active={boundaries.visibleLevels.has(level)}
							disabled={boundaries.loading.has(level)}
							onclick={() => boundaries.toggle(level)}
						>
							{opening.boundaryLabels?.[level] ?? BOUNDARY_LEVELS[level].label}
						</button>
					{/each}
				</div>
				{#each boundaryLevels as level (level)}
					{#if boundaries.errors[level]}
						<p class="boundary-error">{boundaries.errors[level]}</p>
					{/if}
				{/each}
				{#if boundaries.visibleLayers.length > 0}
					<p class="legend-note">
						Boundaries: geoBoundaries ({boundaries.visibleLayers.map((l) => l.label).join('; ')})
					</p>
				{/if}
			</div>
		{/if}

		<div class="rail-group">
			<div class="map-export-actions">
				{#if exportContext}
					<MapExportButton
						map={() => map}
						text={() => exportText(selectedDate ?? '')}
						disabled={!data || !selectedDate}
					/>
				{/if}
				<button
					type="button"
					class="csv-export-btn"
					disabled={!data || !selectedDate}
					title="Download forecast briefing table as CSV"
					onclick={exportCsv}
				>
					Export CSV
				</button>
				<button
					type="button"
					class="csv-export-btn"
					disabled={!data || !selectedDate || !mapReady || packingBriefing}
					title="Download a ZIP containing a printable bulletin, stamped map PNG, probability CSV, and metadata"
					onclick={exportBriefingPack}
				>
					{packingBriefing ? 'Building…' : 'Briefing pack'}
				</button>
			</div>
			{#if briefingError}
				<p class="briefing-error" role="alert">{briefingError}</p>
			{/if}
		</div>
	</aside>

	<div class="map-area" data-tour="forecast-map">
		{#if collapsed}
			<button class="rail-reopen" aria-label="Show controls" onclick={() => (collapsed = false)}>
				»
			</button>
		{/if}
		<button
			class="fullscreen-btn"
			aria-label={fullscreen ? 'Exit full screen' : 'View full screen'}
			title={fullscreen ? 'Exit full screen' : 'View full screen'}
			onclick={() => (fullscreen = !fullscreen)}
		>
			{fullscreen ? '⤡' : '⤢'}
		</button>
		<div class="map-host" bind:this={mapHost}></div>

		{#if data && data.points.length > 0 && selectedDate && (onsetDisplay.visible || fieldLegends.length > 0)}
			<div
				class="map-legend"
				class:dark={isDark}
				class:rail-collapsed={collapsed}
				role="region"
				aria-label="Map legend"
			>
				{#if onsetDisplay.visible}
					<div class="map-legend-row">
						<span class="map-legend-title">{inlineLegendTitle}</span>
						{#if effectiveColorMode === 'change'}
							<div class="map-legend-ramp">
								<span class="map-legend-end">-{fmtProb(deltaScale)}</span>
								<div class="map-legend-bar-wrap">
									<div class="map-legend-bar" style="background: {deltaGradient()}"></div>
									<span class="map-legend-mid">0%</span>
								</div>
								<span class="map-legend-end">+{fmtProb(deltaScale)}</span>
							</div>
						{:else if effectiveColorMode === 'window'}
							<div class="map-legend-ramp">
								<span class="map-legend-end">0%</span>
								<div class="map-legend-bar" style="background: {probGradient(reversed)}"></div>
								<span class="map-legend-end">{fmtProb(scaleMax)}</span>
							</div>
						{:else}
							<div class="map-legend-ramp">
								<span class="map-legend-end">Soonest</span>
								<div class="map-legend-bar" style="background: {windowGradient(reversed)}"></div>
								<span class="map-legend-end">Later</span>
							</div>
						{/if}
					</div>
					{#if effectiveColorMode === 'change' && hasNewToHorizon}
						<div class="map-legend-passed">
							<span class="map-legend-swatch" style="background: {NO_DELTA_COLOR}"></span>
							<span>{noDeltaLabel}</span>
						</div>
					{/if}
					{#if passedLegendLabel}
						<div class="map-legend-passed">
							<span class="map-legend-swatch" style="background: {ONSET_PASSED_COLOR}"></span>
							<span>{passedLegendLabel}</span>
						</div>
					{/if}
				{/if}
				{#each fieldLegends as legend (legend.id)}
					<div class="map-legend-row">
						<span class="map-legend-title">{legend.title}</span>
						{#if legend.bands}
							<div class="map-legend-bands">
								<BandLegend bands={legend.bands} units={legend.units} />
							</div>
						{/if}
					</div>
				{/each}
			</div>
		{/if}

		{#if selectedCell && data}
			<CellInspector
				point={selectedCell}
				{bins}
				issueDates={data.issue_dates}
				{onsetName}
				{selectedDate}
				{soonestColor}
				onClose={() => (selectedCellKey = null)}
			/>
		{/if}

		{#if loading}
			<div class="overlay muted">Loading blend forecast…</div>
		{:else if error}
			<div class="overlay error">{error}</div>
		{:else if !data?.points.length}
			<div class="overlay muted">No blend forecast data for this job.</div>
		{/if}

		{#if boundaryError && data && usesAdm3Polygons(data)}
			<div class="boundary-note">ADM3 boundaries unavailable; showing centroids.</div>
		{/if}

		{#if tooltipVisible && !loading && (onsetDisplay.visible || tooltipReadings.length > 0)}
			<MapTooltip x={tooltipX} y={tooltipY} coords={formatLatLon(tooltipLat, tooltipLon)}>
				{#if onsetDisplay.visible && tooltipProbs && view.resolution === 'daily'}
					{@const probs = tooltipProbs}
					{@const peak = argmax(probs)}
					{@const top = Math.max(0.01, probs[peak] ?? 0)}
					<span class="tt-caption">{onsetName} timing</span>
					<div class="tt-days">
						{#each bins.labels as label, i (label)}
							<div
								class="tt-day"
								class:active={effectiveColorMode !== 'expected' && i === selectedBin}
								class:later={i === bins.laterIndex}
								title="{dayBinLabel(i)}: {fmtProb(probs[i] ?? 0)}"
							>
								<div
									class="tt-bar-fill"
									style="height: {Math.max(
										3,
										((probs[i] ?? 0) / top) * 100
									)}%; background: {windowColor(bins, i, reversed)}"
								></div>
							</div>
						{/each}
					</div>
					<span class="tt-summary"
						>Most likely {dayBinLabel(peak)} · {fmtProb(probs[peak] ?? 0)}</span
					>
					{#if effectiveColorMode !== 'expected' && selectedBin !== peak}
						<span class="tt-summary">
							{dayBinLabel(selectedBin)} · {fmtProb(probs[selectedBin] ?? 0)}
						</span>
					{/if}
				{:else if onsetDisplay.visible && tooltipProbs}
					<span class="tt-caption">{onsetName} timing</span>
					<div class="tt-spark">
						{#each bins.labels as label, i (label)}
							<div
								class="tt-col"
								class:active={effectiveColorMode !== 'expected' && i === selectedBin}
							>
								<div class="tt-bar-track">
									<div
										class="tt-bar-fill"
										style="height: {Math.max(
											3,
											(tooltipProbs[i] ?? 0) * 100
										)}%; background: {windowColor(bins, i, reversed)}"
									></div>
								</div>
								<span class="tt-val">{fmtProb(tooltipProbs[i] ?? 0)}</span>
								<span class="tt-lbl">{label}</span>
							</div>
						{/each}
					</div>
				{/if}
				{#each tooltipReadings as reading (reading.id)}
					<span class="tt-summary">{reading.text}</span>
				{/each}
				{#if onsetDisplay.visible && tooltipShift && prevDate}
					<span class="tt-shift">
						{#if tooltipShift.delta === null}
							{tooltipShift.isTail ? 'Horizon shifted — not comparable' : 'New to 4-week horizon'}
						{:else}
							Shift vs {fmtDate(prevDate)}: {fmtDelta(tooltipShift.delta)}
						{/if}
					</span>
				{/if}
			</MapTooltip>
		{/if}

		{#if dateCount > 0}
			<div class="scrubber">
				<div class="scrub-controls">
					<button
						class="scrub-btn"
						aria-label="Previous forecast"
						disabled={dateIndex <= 0}
						onclick={() => stepDate(-1)}>‹</button
					>
					<button
						class="scrub-btn play"
						aria-label={playing ? 'Pause' : 'Play'}
						onclick={togglePlay}>{playing ? '❙❙' : '▶'}</button
					>
					<button
						class="scrub-btn"
						aria-label="Next forecast"
						disabled={dateIndex >= dateCount - 1}
						onclick={() => stepDate(1)}>›</button
					>
				</div>
				<div class="scrub-meta">
					<span class="scrub-label">Forecast issued</span>
					<span class="scrub-date">{selectedDate ? fmtDate(selectedDate) : '—'}</span>
				</div>
				<div class="scrub-track">
					<div class="tl-track"></div>
					<div
						class="tl-progress"
						style="width: {tlWidth(Math.max(0, dateIndex), dateCount)}"
					></div>
					{#each monthMarkers(data?.issue_dates ?? []) as m (m.label)}
						<span class="tl-month" style="left: {tlLeft(m.i, dateCount)}">{m.label}</span>
					{/each}
					{#each data?.issue_dates ?? [] as d, i (d)}
						<button
							class="tl-tick"
							class:active={d === selectedDate}
							style="left: {tlLeft(i, dateCount)}"
							aria-label={fmtDate(d)}
							onclick={() => selectDate(d)}
						></button>
					{/each}
				</div>
			</div>
		{/if}
	</div>
</div>

<style>
	.blend-map-wrap {
		position: absolute;
		inset: 0;
		display: flex;
		background: var(--color-bg);
	}

	.map-area {
		position: relative;
		flex: 1;
		min-width: 0;
	}

	.blend-map-wrap.fullscreen {
		position: fixed;
		inset: 0;
		z-index: 1000;
	}

	.fullscreen-btn {
		position: absolute;
		top: 0.6rem;
		right: 3.4rem;
		z-index: 3;
		width: 1.9rem;
		height: 1.9rem;
		display: flex;
		align-items: center;
		justify-content: center;
		border: 1px solid rgba(0, 0, 0, 0.12);
		border-radius: 0.25rem;
		background: rgba(255, 255, 255, 0.9);
		color: #333;
		font-size: 1rem;
		line-height: 1;
		cursor: pointer;
		box-shadow: 0 1px 4px rgba(0, 0, 0, 0.18);
		transition: background 0.1s;
	}

	.fullscreen-btn:hover {
		background: #fff;
		color: #111;
	}

	/* Keep the map credit above the date scrubber, which spans the bottom edge. */
	.map-area:has(.scrubber) :global(.maplibregl-ctrl-bottom-right) {
		bottom: 3.4rem;
	}

	.scrubber {
		position: absolute;
		bottom: 0;
		left: 0;
		right: 0;
		z-index: 2;
		display: flex;
		align-items: center;
		gap: 0.9rem;
		height: 3.4rem;
		padding: 0 1rem;
		background: rgba(255, 255, 255, 0.9);
		backdrop-filter: blur(8px);
		border-top: 1px solid rgba(0, 0, 0, 0.08);
		pointer-events: auto;
	}

	.scrub-controls {
		display: flex;
		align-items: center;
		gap: 0.3rem;
		flex: none;
	}

	.scrub-btn {
		width: 1.9rem;
		height: 1.9rem;
		display: flex;
		align-items: center;
		justify-content: center;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: #fff;
		color: #444;
		font-size: 0.9rem;
		line-height: 1;
		cursor: pointer;
		transition:
			background 0.12s,
			border-color 0.12s,
			opacity 0.12s;
	}

	.scrub-btn:hover:not(:disabled) {
		background: var(--color-surface-muted);
		border-color: var(--color-text-dim);
		color: #111;
	}

	.scrub-btn:disabled {
		opacity: 0.3;
		cursor: not-allowed;
	}

	.scrub-btn.play {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: #fff;
		font-size: 0.7rem;
	}

	.scrub-btn.play:hover:not(:disabled) {
		background: var(--color-accent-hover);
		border-color: var(--color-accent-hover);
	}

	.scrub-meta {
		flex: none;
		display: flex;
		flex-direction: column;
		line-height: 1.15;
		min-width: 4.5rem;
	}

	.scrub-label {
		font-size: 0.56rem;
		font-weight: 700;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}

	.scrub-date {
		font-size: 0.95rem;
		font-weight: 800;
		color: var(--color-text);
		font-variant-numeric: tabular-nums;
	}

	.scrub-track {
		position: relative;
		flex: 1;
		height: 100%;
	}

	.tl-track {
		position: absolute;
		left: 1.4rem;
		right: 1.4rem;
		top: 1.35rem;
		height: 1px;
		background: rgba(0, 0, 0, 0.12);
		pointer-events: none;
	}

	.tl-progress {
		position: absolute;
		left: 1.4rem;
		top: 1.35rem;
		height: 2px;
		transform: translateY(-50%);
		background: var(--color-accent);
		border-radius: 999px;
		pointer-events: none;
	}

	.tl-month {
		position: absolute;
		top: 2rem;
		transform: translateX(-50%);
		font-size: 0.6rem;
		font-weight: 700;
		letter-spacing: 0.07em;
		text-transform: uppercase;
		color: var(--color-text-dim);
		pointer-events: none;
		white-space: nowrap;
	}

	.tl-tick {
		position: absolute;
		top: 1.35rem;
		width: 1.5rem;
		height: 1.5rem;
		transform: translate(-50%, -50%);
		background: transparent;
		border: none;
		padding: 0;
		cursor: pointer;
		display: flex;
		align-items: center;
		justify-content: center;
	}

	.tl-tick::after {
		content: '';
		width: 0.4rem;
		height: 0.4rem;
		border-radius: 50%;
		background: rgba(0, 0, 0, 0.18);
		border: 1px solid rgba(0, 0, 0, 0.12);
		transition:
			background 0.1s,
			transform 0.1s;
	}

	.tl-tick:hover::after {
		background: rgba(0, 0, 0, 0.4);
		transform: scale(1.5);
	}

	.tl-tick.active::after {
		width: 0.7rem;
		height: 0.7rem;
		background: var(--color-accent);
		border-color: var(--color-accent);
		box-shadow: 0 0 0 3px var(--color-accent-border);
	}

	.map-host {
		position: absolute;
		inset: 0;
	}

	.map-legend {
		position: absolute;
		top: 0.7rem;
		left: 0.75rem;
		z-index: 3;
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
		max-width: calc(100% - 8rem);
		padding: 0.45rem 0.65rem;
		border: 1px solid rgba(31, 43, 52, 0.14);
		border-radius: 0.4rem;
		background: rgba(255, 255, 255, 0.88);
		backdrop-filter: blur(8px);
		box-shadow: 0 0.15rem 0.65rem rgba(3, 14, 25, 0.14);
		color: #1f2b34;
		pointer-events: none;
		transition: left 0.22s ease;
	}

	.map-legend.rail-collapsed {
		left: 3.4rem;
		max-width: calc(100% - 9.5rem);
	}

	.map-legend.dark {
		border-color: rgba(255, 255, 255, 0.14);
		background: rgba(15, 20, 28, 0.82);
		box-shadow: 0 0.15rem 0.65rem rgba(0, 0, 0, 0.35);
		color: #eef2f6;
	}

	.map-legend-row {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.35rem 0.6rem;
	}

	.map-legend-title {
		font-size: 0.66rem;
		font-weight: 700;
		white-space: nowrap;
	}

	.map-legend-bands {
		display: flex;
		flex: 1 1 14rem;
		min-width: 0;
	}

	.map-legend-ramp {
		display: flex;
		align-items: center;
		gap: 0.35rem;
	}

	.map-legend-bar-wrap {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 0.1rem;
	}

	.map-legend-bar {
		width: 5.5rem;
		height: 0.4rem;
		border-radius: 999px;
		box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.18);
		flex: none;
	}

	.map-legend.dark .map-legend-bar {
		box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.2);
	}

	.map-legend-end,
	.map-legend-mid {
		font-size: 0.64rem;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: #46555c;
		white-space: nowrap;
	}

	.map-legend-mid {
		font-size: 0.58rem;
		line-height: 1;
	}

	.map-legend.dark .map-legend-end,
	.map-legend.dark .map-legend-mid {
		color: rgba(238, 242, 246, 0.8);
	}

	.map-legend-passed {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		padding-top: 0.3rem;
		border-top: 1px solid rgba(31, 43, 52, 0.1);
		font-size: 0.65rem;
		font-weight: 700;
		line-height: 1.25;
	}

	.map-legend.dark .map-legend-passed {
		border-top-color: rgba(255, 255, 255, 0.12);
	}

	.map-legend-swatch {
		width: 0.7rem;
		height: 0.7rem;
		border-radius: 0.18rem;
		box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.2);
		flex: none;
	}

	.map-legend.dark .map-legend-swatch {
		box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.22);
	}

	:global(.blend-map-wrap .maplibregl-canvas-container),
	:global(.blend-map-wrap .maplibregl-canvas) {
		width: 100% !important;
		height: 100% !important;
	}

	.overlay {
		position: absolute;
		inset: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		font-size: 0.85rem;
		font-weight: 600;
		pointer-events: none;
		z-index: 3;
	}

	.overlay.error {
		color: #f87171;
	}

	.overlay.muted {
		color: var(--color-text-muted);
	}

	.boundary-note {
		position: absolute;
		top: 0.7rem;
		left: 50%;
		z-index: 3;
		transform: translateX(-50%);
		max-width: min(90%, 28rem);
		padding: 0.45rem 0.7rem;
		border: 1px solid rgba(31, 43, 52, 0.14);
		border-radius: 0.35rem;
		background: rgba(255, 255, 255, 0.92);
		box-shadow: 0 0.35rem 1.1rem rgba(3, 14, 25, 0.16);
		color: #35424a;
		font-size: 0.68rem;
		font-weight: 700;
		pointer-events: none;
	}

	.tt-caption {
		font-size: 0.58rem;
		font-weight: 700;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: #627174;
		margin-top: 0.15rem;
	}

	.tt-spark {
		display: flex;
		gap: 0.3rem;
		align-items: flex-end;
	}

	.tt-col {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 0.15rem;
		width: 2.4rem;
	}

	.tt-bar-track {
		width: 100%;
		height: 2.2rem;
		display: flex;
		align-items: flex-end;
		border-radius: 0.2rem;
		background: rgba(31, 43, 52, 0.06);
	}

	.tt-bar-fill {
		width: 100%;
		border-radius: 0.2rem;
		box-shadow: inset 0 0 0 1px rgba(31, 43, 52, 0.18);
	}

	.tt-val {
		font-size: 0.62rem;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: #46555c;
	}

	.tt-lbl {
		font-size: 0.56rem;
		font-weight: 600;
		color: #627174;
		white-space: nowrap;
	}

	.tt-days {
		display: flex;
		align-items: flex-end;
		gap: 0.08rem;
		width: 14rem;
		height: 2.6rem;
	}

	.tt-day {
		flex: 1;
		height: 100%;
		display: flex;
		align-items: flex-end;
		border-radius: 0.1rem;
		background: rgba(31, 43, 52, 0.06);
	}

	/* "Later" is open-ended, not one more day: set it apart from the run of days. */
	.tt-day.later {
		flex: 2;
		margin-left: 0.25rem;
	}

	.tt-day.active {
		box-shadow: 0 0 0 1.5px var(--color-accent);
	}

	.tt-summary,
	.tt-shift {
		font-size: 0.62rem;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: #46555c;
	}

	.tt-shift {
		padding-top: 0.2rem;
		border-top: 1px solid rgba(31, 43, 52, 0.1);
		color: #18252b;
	}

	.tt-col.active .tt-val {
		color: #18252b;
	}

	.tt-col.active .tt-bar-track {
		box-shadow: inset 0 0 0 1.5px var(--color-accent);
	}

	.control-rail {
		flex: none;
		width: 15.5rem;
		z-index: 3;
		display: flex;
		flex-direction: column;
		gap: 1rem;
		padding: 0.9rem;
		background: var(--color-surface);
		border-right: 1px solid var(--color-border);
		overflow-x: hidden;
		overflow-y: auto;
		transition:
			width 0.22s ease,
			padding 0.22s ease;
	}

	.control-rail.collapsed {
		width: 0;
		padding-left: 0;
		padding-right: 0;
		border-right-width: 0;
	}

	.rail-top {
		min-width: 13.7rem;
	}

	.rail-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
	}

	.rail-def {
		margin: 0.45rem 0 0;
		font-size: 0.64rem;
		line-height: 1.4;
		color: var(--color-text-muted);
	}

	.rail-def-region {
		display: block;
		font-size: 0.72rem;
		font-weight: 800;
		color: var(--color-text);
		margin-bottom: 0.15rem;
	}

	.rail-title {
		font-size: 0.62rem;
		font-weight: 800;
		letter-spacing: 0.09em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}

	.rail-collapse,
	.rail-reopen {
		display: flex;
		align-items: center;
		justify-content: center;
		width: 1.6rem;
		height: 1.6rem;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: #fff;
		color: #444;
		font-size: 0.85rem;
		line-height: 1;
		cursor: pointer;
		transition:
			background 0.12s,
			border-color 0.12s,
			color 0.12s;
	}

	.rail-collapse:hover,
	.rail-reopen:hover {
		background: var(--color-surface-muted);
		border-color: var(--color-text-dim);
		color: #111;
	}

	.rail-reopen {
		position: absolute;
		top: 0.8rem;
		left: 0.8rem;
		z-index: 3;
		width: 2rem;
		height: 2rem;
		background: rgba(255, 255, 255, 0.9);
		box-shadow: 0 1px 4px rgba(0, 0, 0, 0.18);
		backdrop-filter: blur(8px);
	}

	.rail-group {
		display: flex;
		flex-direction: column;
		gap: 0.45rem;
		min-width: 13.7rem;
	}

	/* One setting inside a layer's panel. */
	.setting {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
	}

	.layer-legend summary {
		cursor: pointer;
	}

	.layer-legend[open] {
		gap: 0.45rem;
	}

	.opacity-row {
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}

	.opacity-value {
		flex: none;
		min-width: 2.2rem;
		font-size: 0.66rem;
		font-weight: 600;
		text-align: right;
		color: var(--color-text-muted);
	}

	.rail-label {
		font-size: 0.58rem;
		font-weight: 700;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}

	.mode-toggle {
		display: flex;
		gap: 0.3rem;
	}

	.mode-toggle button {
		flex: 1;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: #fff;
		color: var(--color-text-muted);
		font-size: 0.7rem;
		font-weight: 700;
		padding: 0.4rem 0.2rem;
		cursor: pointer;
		transition:
			background 0.12s,
			color 0.12s,
			border-color 0.12s;
	}

	.mode-toggle button:hover:not(:disabled) {
		color: var(--color-text);
		border-color: var(--color-text-dim);
	}

	.mode-toggle button:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.mode-toggle button.active {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: #fff;
	}

	.map-export-actions {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		gap: 0.4rem;
	}

	.csv-export-btn {
		padding: 0.25rem 0.7rem;
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		font-size: var(--text-size-label);
		font-weight: 600;
		cursor: pointer;
	}

	.csv-export-btn:hover:not(:disabled) {
		border-color: var(--color-text-dim);
	}

	.csv-export-btn:disabled {
		cursor: default;
		opacity: 0.6;
	}

	.briefing-error {
		margin: 0;
		font-size: 0.62rem;
		line-height: 1.4;
		color: var(--color-danger);
	}

	.week-buttons {
		display: flex;
		flex-wrap: wrap;
		gap: 0.3rem;
	}

	.week-btn {
		flex: 1 1 3.2rem;
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: #fff;
		color: var(--color-text-muted);
		font-size: 0.72rem;
		font-weight: 700;
		padding: 0.3rem 0.2rem;
		cursor: pointer;
		white-space: nowrap;
		transition:
			background 0.12s,
			color 0.12s,
			border-color 0.12s;
	}

	.week-btn:hover {
		color: var(--color-text);
		border-color: var(--color-text-dim);
	}

	.week-btn.active {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: #fff;
	}

	.day-readout {
		font-size: 0.78rem;
		font-weight: 800;
		font-variant-numeric: tabular-nums;
		color: var(--color-text);
	}

	.day-slider {
		width: 100%;
		margin: 0;
		accent-color: var(--color-accent);
		cursor: pointer;
	}

	.day-slider-ends {
		display: flex;
		justify-content: space-between;
		font-size: 0.62rem;
		font-weight: 600;
		color: var(--color-text-muted);
	}

	.rail-select {
		width: 100%;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: #fff;
		color: var(--color-text);
		font-size: 0.72rem;
		font-weight: 600;
		padding: 0.35rem 0.4rem;
		cursor: pointer;
	}

	.rail-select:hover {
		border-color: var(--color-text-dim);
	}

	.rail-select option {
		color: #111;
	}

	.legend-caption {
		font-size: 0.67rem;
		font-weight: 600;
		line-height: 1.4;
		color: var(--color-text-muted);
		margin: 0 0 0.5rem;
	}

	.window-swatches {
		display: flex;
		flex-wrap: wrap;
		gap: 0.3rem 0.6rem;
	}

	.passed-note {
		margin-top: 0.55rem;
	}

	.legend-note {
		margin: 0.35rem 0 0;
		font-size: 0.62rem;
		line-height: 1.4;
		color: var(--color-text-muted);
	}

	.boundary-error {
		margin: 0.35rem 0 0;
		font-size: 0.62rem;
		line-height: 1.4;
		color: var(--color-danger);
	}

	.swatch-item {
		display: flex;
		align-items: center;
		gap: 0.3rem;
		font-size: 0.66rem;
		font-weight: 700;
		color: var(--color-text);
		white-space: nowrap;
	}

	.swatch {
		width: 0.8rem;
		height: 0.8rem;
		border-radius: 0.2rem;
		box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.15);
		flex: none;
	}

	.legend-bar {
		height: 0.4rem;
		border-radius: 999px;
		box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.15);
	}

	.legend-ticks {
		display: flex;
		justify-content: space-between;
		margin-top: 0.2rem;
	}

	.legend-ticks span {
		width: 1px;
		height: 0.28rem;
		background: var(--color-text-dim);
	}

	.legend-labels {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		margin-top: 0.12rem;
		font-size: 0.72rem;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: var(--color-text);
	}
</style>
