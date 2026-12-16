<script lang="ts">
	import { failureMessage } from '#lib/api/core.js';
	import { onMount, onDestroy, untrack } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import '#lib/maplibre-worker.js';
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
	} from '#lib/api/index.js';
	import {
		openFieldStore,
		stepHasData,
		valueAt,
		wrapsLongitude,
		type FieldFrames,
		type FieldStore,
		type RegularGrid
	} from '#lib/map-fields/fieldStore.js';
	import { frameCache } from '#lib/map-fields/frameCache.js';
	import { insideArea } from '#lib/map-fields/areaMask.js';
	import { FieldLayer, firstLabelLayerId, type FieldView } from '#lib/map-fields/FieldLayer.js';
	import { RegionArea } from '#lib/map-fields/regionArea.svelte.js';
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
	import { modelDisplayName } from '#lib/components/metric-map/mapUi.js';
	import {
		binAcrossIssues,
		muteCells,
		storeIssueOrder,
		type FrameCell
	} from '#lib/map-fields/onsetFrames.js';
	import { Playback } from '#lib/map-fields/playback.svelte.js';
	import { getRegionBoundary } from '#lib/api/regions.js';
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
		dayToIso,
		isoToDay,
		binsFor,
		probScaleMax,
		fmtProb,
		fmtDelta,
		fmtDate,
		monthLabel,
		onsetEventName,
		windowDelta
	} from '#lib/onset.js';
	import { ONSET_ESTIMATE_CAVEAT } from '#lib/onset-outlook.js';
	import CellInspector from './CellInspector.svelte';
	import MapTooltip from './MapTooltip.svelte';
	import Comparison from './forecast-comparison/Comparison.svelte';
	import { gridView } from './forecast-comparison/viewport';
	import {
		baselineAt,
		onsetGeometry,
		onsetIssue,
		onsetPlane,
		rainfallPlane,
		windowIndices,
		type Plane
	} from './forecast-comparison/fields';
	import {
		BASEMAP_STYLES,
		COMMON_BASEMAPS,
		isDarkBasemap,
		mapCredit,
		type BasemapStyleId
	} from '#lib/basemaps.js';
	import { formatLatLon } from '#lib/geo/coordinates.js';
	import { latestIssueDate, formatIssueDate } from '#lib/forecast-freshness.js';
	import {
		buildAdm3ForecastGeoJson,
		usesNamedAreas,
		type ForecastFeatureCollection
	} from './blend-map/adm3';
	import { BoundaryLayers } from '#lib/components/metric-map/boundaries.svelte.js';
	import {
		BOUNDARY_LEVELS,
		LIGHT_TILE_BOUNDARY_STYLES
	} from '#lib/components/metric-map/constants.js';
	import type { BoundaryLevel, BoundaryStyleDef } from '#lib/components/metric-map/types.js';
	import { renderMapImageBlob, type MapImageText } from '#lib/components/metric-map/exportImage.js';
	import MapExportButton from '#lib/components/metric-map/MapExportButton.svelte';
	import type { AreaExportContext } from '#lib/components/metric-map/exportTitle.js';
	import { areaExport } from '#lib/components/metric-map/stage-map.js';
	import type { WorkspaceJob } from '#lib/api/workspaces.js';
	import { forecastLegend, forecastMapTitle } from '#lib/components/metric-map/forecastExport.js';
	import {
		buildForecastBriefingCsv,
		downloadForecastCsv,
		forecastBriefingFilename
	} from '#lib/components/metric-map/forecastBriefingCsv.js';
	import {
		buildBriefingPackZip,
		downloadBriefingPackZip,
		forecastBriefingPackFilename
	} from '#lib/components/metric-map/forecastBriefingPack.js';
	import type { MapInitialView } from '#lib/components/metric-map/initialView.js';
	import {
		MAP_SHAPE_LABELS,
		cameraFor,
		defaultShape,
		pointerOffTheEarth,
		projectionFor,
		type MapCamera,
		type MapShape
	} from './map-layers/mapShape';

	type Props = {
		jobId: string;
		issueJobs?: ReadonlyMap<string, WorkspaceJob>;
		/** Whether the forecast has onset chances from a blend; without one it maps the models' fields alone. */
		blended?: boolean;
		regionId?: string | null;
		/** How the map opens; read once. Left out, the map opens as it always has. */
		initialView?: MapInitialView;
		/** Offers "Export map", and names the areas the forecast was limited to. */
		exportContext?: AreaExportContext;
	};
	let {
		jobId,
		issueJobs,
		blended = true,
		initialView,
		regionId: defaultRegion = null,
		exportContext: defaultExport
	}: Props = $props();
	// Keeps control ids unique when several maps are mounted on one page.
	const uid = $props.id();

	const opening: MapInitialView = untrack(() => initialView) ?? {};
	// Read once: a host remounts the map for another forecast.
	const onsetOffered = untrack(() => blended);
	const basemapChoices = opening.shortBasemapList ? COMMON_BASEMAPS : BASEMAP_STYLES;

	let mapHost = $state<HTMLDivElement | null>(null);
	let map: maplibregl.Map | null = null;
	let mapReady = $state(false);

	let selectedBasemap = $state<BasemapStyleId>(opening.basemap ?? 'carto-dark');
	let appliedBasemap: BasemapStyleId = opening.basemap ?? 'carto-dark';
	let fullscreen = $state(false);
	let mapRoot: HTMLDivElement;
	let fullscreenDialog: HTMLDialogElement;
	let fullscreenButton: HTMLButtonElement;

	// The workspace stage is isolated. Move the live map into the browser's
	// top layer so it keeps its camera, playback, comparison and pin.
	function toggleFullscreen() {
		if (fullscreen) return fullscreenDialog.close();
		fullscreenDialog.append(mapRoot);
		fullscreenDialog.showModal();
		fullscreen = true;
		fullscreenButton.focus({ preventScroll: true });
	}

	function leaveFullscreen() {
		fullscreenDialog.after(mapRoot);
		fullscreen = false;
		fullscreenButton.focus({ preventScroll: true });
	}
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

	let resolution = $state<BlendForecastResolution>(onsetOffered ? 'weekly' : 'daily');
	// Only the day-level blend has daily probabilities; the weekly view offers both.
	let weeklyModel = $state<BlendForecastModel>('weekly_model');
	const view = $derived<BlendForecastView>(
		resolution === 'daily'
			? { model: 'daily_model', resolution: 'daily' }
			: { model: weeklyModel, resolution: 'weekly' }
	);
	const data = $derived(payloads[viewKey(view)] ?? null);
	const error = $derived(viewErrors[viewKey(view)] ?? null);
	const bins = $derived(binsFor(view.resolution));

	// Read from the default payload, which every forecast has and loads first.
	const availableViews = $derived(
		payloads[viewKey(DEFAULT_BLEND_FORECAST_VIEW)]?.available_views ?? []
	);
	// A model's own fields always come by day and by week.
	const offersDailyView = $derived(
		!onsetOffered || availableViews.some((v) => v.resolution === 'daily')
	);
	const offersModelChoice = $derived(
		availableViews.some((v) => v.resolution === 'weekly' && v.model === 'daily_model')
	);

	function viewKey(v: BlendForecastView): string {
		return `${v.model}.${v.resolution}`;
	}

	let adm3Boundaries = $state<GeoJSON.FeatureCollection | null>(null);
	let boundaryError = $state<string | null>(null);

	type ComparisonMode = 'rainfall' | 'windows' | 'blends';
	let comparing = $state<ComparisonMode | null>(null);
	let selectedDate = $state('');
	const selectedIssue = $derived(issueJobs?.get(selectedDate));
	const regionId = $derived(selectedIssue ? selectedIssue.region_id : defaultRegion);
	const exportContext = $derived(selectedIssue ? areaExport(selectedIssue) : defaultExport);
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

	// Rainfall pauses on each field. Onset probabilities blend continuously.
	let secondsPerStep = $state(1.5);
	const transitionMs = onsetOffered ? 0 : 250;
	const issuePlayback = new Playback(
		() => issueDates.length,
		() => (onsetOffered ? 1.1 : 1 / secondsPerStep),
		transitionMs
	);
	let playingSchedule = $state(false);
	const playing = $derived(issuePlayback.playing || playingSchedule);
	// Playing the onset windows within one issue date: the other animation axis.
	const windowPlayback = new Playback(
		() => (onsetOffered ? bins.count : forecastSteps.length),
		() => {
			if (!onsetOffered) return 1 / secondsPerStep;
			return view.resolution === 'daily' ? 4 : 1.2;
		},
		transitionMs
	);
	let collapsed = $state(false);
	let rail: HTMLElement;
	let resizeObserver: ResizeObserver | null = null;

	let tooltipVisible = $state(false);
	let mapWidth = $state(0);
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
	function gridStepFor(data: BlendForecastData | null) {
		const fallback = { dx: 0.25, dy: 0.25 };
		if (!data?.points.length) return fallback;
		return {
			dx: minPositiveDiff(data.points.map((p) => p.lon)) ?? fallback.dx,
			dy: minPositiveDiff(data.points.map((p) => p.lat)) ?? fallback.dy
		};
	}
	const gridStep = $derived(gridStepFor(data));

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

	// Frame the map on the region's grid points.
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
			padding: 48,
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
			applyShape();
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

	// How far along a timeline step i sits, from 0 to 1. The track's CSS
	// turns it into a position under the slider thumb's centre, which a range
	// input puts at the start when it has a single value.
	function timelineFraction(i: number, n: number): number {
		return n > 1 ? Math.max(0, i) / (n - 1) : 0;
	}

	interface TimelineTrack {
		width: number;
		thumb: number;
		current: number;
		count: number;
	}

	// The step under a tap at x on a slider track, or null when the tap
	// lands on the thumb itself. Touch Safari never jumps on a track tap.
	function tappedIndex(x: number, track: TimelineTrack): number | null {
		const travel = Math.max(1, track.width - track.thumb);
		const thumbCentre = track.thumb / 2 + timelineFraction(track.current, track.count) * travel;
		if (Math.abs(x - thumbCentre) <= track.thumb / 2) return null;
		const fraction = Math.min(1, Math.max(0, (x - track.thumb / 2) / travel));
		return Math.round(fraction * Math.max(0, track.count - 1));
	}

	// Issue dates and the region belong to the forecast, not to one view, so the
	// timeline and rail header keep showing them while another view loads.
	const forecastFacts = $derived(data ?? payloads[viewKey(DEFAULT_BLEND_FORECAST_VIEW)] ?? null);

	const dataThrough = $derived(forecastFacts ? latestIssueDate(forecastFacts.issue_dates) : null);
	function newestIssueDate(dates: string[]): string {
		return dates.reduce((newest, date) => (date > newest ? date : newest), dates[0] ?? '');
	}

	const primaryField = $derived.by(() => offeredFieldLayers[0] ?? null);
	const issueDates = $derived.by(() => {
		if (onsetOffered) return forecastFacts?.issue_dates ?? [];
		if (issueJobs?.size) return [...issueJobs.keys()].sort();
		return primaryField?.data.issueDates ?? [];
	});
	const dateIndex = $derived(issueDates.indexOf(selectedDate));
	const dateCount = $derived(issueDates.length);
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
			return `Shift in ${fieldPeriod} vs ${fmtDate(prevDate)}`;
		}
		if (selectedDate && selectedBin < bins.laterIndex) return `Probability · ${fieldPeriod}`;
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
		if (!onsetOffered) return;
		const v = view;
		// Track only the selected view; loadView reads and writes the error map.
		untrack(() => void loadView(v));
	});

	// A forecaster wants the newest issue first; views share issue dates, but the
	// selection is kept valid if one ever differs.
	$effect(() => {
		if (issueDates.length && !issueDates.includes(selectedDate))
			selectedDate = newestIssueDate(issueDates);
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
		const index = Math.round(windowPlayback.position);
		if (!onsetOffered && !forecastSteps[index]) return;
		const nearest = onsetOffered ? index % bins.count : forecastSteps[index] - 1;
		if (nearest !== untrack(() => selectedBin)) untrack(() => setBin(nearest));
	});

	function toggleWindowPlay() {
		if (windowPlayback.playing) return stopWindowPlay();
		stopPlay();
		windowPlayback.seek(onsetOffered ? selectedBin : forecastIndex);
		windowPlayback.toggle();
	}

	function stopWindowPlay() {
		if (!windowPlayback.playing) return;
		windowPlayback.stop();
		if (onsetOffered) setBin(windowPlayback.position);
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
	// forecast's fields open smoothed, once switched on, or from the start when
	// there are no onset chances.
	const ONSET_LAYER = 'onset';
	let layerDisplay = $state<Record<string, LayerDisplay>>({
		[ONSET_LAYER]: { visible: onsetOffered, opacity: 1, smooth: false },
		...Object.fromEntries(
			MAP_OVERLAYS.map((o) => [o.id, { visible: !onsetOffered, opacity: 1, smooth: true }])
		)
	});
	const onsetDisplay = $derived(layerDisplay[ONSET_LAYER]);
	const onsetLegendShown = $derived(onsetDisplay.visible && Boolean(data?.points.length));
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
		if (!onsetOffered || key in untrack(() => onsetStores)) return;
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
		// A forecast without a blend loads it up front: a whole-world globe turns to face it.
		if (!onsetOffered || onsetStore || fieldLayers.some((l) => l.data.grid)) regionArea.load();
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
	let fieldSources = $state.raw<RainfallMapSource[] | null>(null);
	let fieldSourcesError = $state<string | null>(null);

	const sourceCache = frameCache<RainfallMapSource[]>(8, () => 1);
	function sourcesFor(id: string) {
		return sourceCache.get(id, () => getRainfallMapSources(id));
	}

	let sourcesJobId = $state('');
	const fieldJobId = $derived(selectedIssue?.id ?? jobId);
	$effect(() => {
		const id = fieldJobId;
		let current = true;
		fieldSourcesError = null;
		sourcesFor(id).then(
			(sources) => {
				if (!current) return;
				sourcesJobId = id;
				fieldSources = sources;
			},
			(e) => {
				if (!current) return;
				sourcesJobId = id;
				fieldSources = [];
				fieldSourcesError = failureMessage(e);
			}
		);
		return () => (current = false);
	});

	// While playing dates, overlays draw the date playback last passed and blend it into
	// the next; the controls meanwhile follow the nearest date.
	const interpolateIssues = $derived(!comparing && issuePlayback.playing && !issueJobs?.size);
	const overlayIssueIndex = $derived(
		interpolateIssues ? Math.floor(issuePlayback.position) : dateIndex
	);
	const overlayIssueIso = $derived(issueDates[overlayIssueIndex] ?? (selectedDate || null));
	const overlayNextIssueIso = $derived(
		interpolateIssues ? (issueDates[overlayIssueIndex + 1] ?? null) : null
	);
	// Likewise while playing windows: the window last passed, blending into the next.
	const overlayBin = $derived(
		!comparing && onsetOffered && windowPlayback.playing
			? Math.floor(windowPlayback.position)
			: selectedBin
	);
	const anyPlaying = $derived(playing || windowPlayback.playing);

	const forecastUnit = $derived(resolution === 'daily' ? 'day' : 'week');
	const fieldLayers = MAP_OVERLAYS.map((overlay) => ({
		overlay,
		data: new ForecastOverlay(
			overlay,
			() => fieldSources ?? [],
			(): OverlayWanted => ({
				shown: layerDisplay[overlay.id].visible,
				issueIso: sourcesJobId === fieldJobId ? overlayIssueIso : null,
				nextIssueIso: overlayNextIssueIso,
				lead: onsetOffered
					? overlayLead(overlay, bins, overlayBin)
					: {
							variable: overlay.variables[forecastUnit],
							step: selectedBin + 1
						}
			})
		),
		onMap: new OverlayOnMap(`blend-layer-${overlay.id}`)
	}));
	type FieldMapLayer = (typeof fieldLayers)[number];

	// Raw fields can extend past the onset horizon and have empty trailing weeks.
	const forecastSteps = $derived.by(() => {
		if (onsetOffered) return [];
		const frames = primaryField?.data.frames;
		if (!frames) return [];
		return frames.descriptor.step.values.filter((step, i) => step > 0 && stepHasData(frames, i));
	});
	const forecastIndex = $derived(forecastSteps.indexOf(selectedBin + 1));
	const fieldPending = $derived(
		!onsetOffered &&
			(fieldJobId !== sourcesJobId ||
				primaryField?.data.gap === 'loading' ||
				(forecastSteps.length > 0 && forecastIndex < 0))
	);

	$effect(() => {
		if (onsetOffered || !forecastSteps.length || forecastIndex >= 0) return;
		const step =
			forecastSteps.find((s) => s > selectedBin) ?? forecastSteps[forecastSteps.length - 1];
		setBin(step - 1);
	});

	// A scheduled issue is a separate job. Warm one neighbour after the current
	// field arrives, sharing the open store and its in-flight reads with navigation.
	$effect(() => {
		if (onsetOffered || !issueJobs?.size || !primaryField?.data.drawn || fieldPending) return;
		const date = issueDates[playingSchedule ? (dateIndex + 1) % dateCount : dateIndex - 1];
		const job = issueJobs.get(date);
		const { data, overlay } = primaryField;
		const variable = overlay.variables[forecastUnit];
		void data.model;
		if (!job || job.id === fieldJobId) return;
		const timer = setTimeout(() => {
			sourcesFor(job.id)
				.then((sources) => data.prefetch(sources, date, variable))
				.catch(() => undefined);
		}, 100);
		return () => clearTimeout(timer);
	});

	// Let each scheduled issue finish drawing before starting its display interval.
	$effect(() => {
		if (!playingSchedule || fieldPending) return;
		const next = issueDates[(dateIndex + 1) % dateCount];
		if (!next || dateCount < 2 || !primaryField?.data.drawn) {
			playingSchedule = false;
			return;
		}
		const timer = setTimeout(() => (selectedDate = next), secondsPerStep * 1000);
		return () => clearTimeout(timer);
	});

	/** The frames a layer draws: the shown date's, or a nearby date's while those load. */
	function drawnFrames(
		field: FieldMapLayer['data']
	): { frames: FieldFrames; frame: number } | null {
		if (!onsetOffered && !field.drawn) return null;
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
		if (!onsetOffered) {
			const position = windowPlayback.position;
			const index = Math.floor(position);
			const steps = drawn.frames.descriptor.step.values;
			const from = steps.indexOf(forecastSteps[index]);
			if (from < 0 || steps[from + 1] !== forecastSteps[index + 1]) return drawn.frame;
			return from + position - index;
		}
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
		comparing !== null ||
			(onsetDisplay.visible && effectiveColorMode !== 'expected') ||
			offeredFieldLayers.some((l) => layerDisplay[l.overlay.id].visible)
	);
	const showWindowPicker = $derived((offersDailyView && onsetDisplay.visible) || windowInUse);

	function syncFieldLayers() {
		const shown = map;
		if (!shown) return;
		// Above the onset cells and beneath their outlines; without them, beneath the
		// basemap's labels, so place names stay readable over heavy rain.
		const beneath = () =>
			shown.getLayer('blend-outlines') ? 'blend-outlines' : firstLabelLayerId(shown);
		fieldLayers.forEach((layer, i) => {
			// Keep the GPU layer in place until the replacement can be uploaded.
			if (fieldPending && layerDisplay[layer.overlay.id].visible) return;
			layer.onMap.draw(shown, fieldDrawings[i], fieldMotions[i], beneath);
		});
	}

	$effect(() => {
		if (!mapReady) return;
		void fieldPending;
		void fieldDrawings;
		void fieldMotions;
		untrack(syncFieldLayers);
	});

	$effect(() => {
		if (comparing === 'rainfall') primaryField?.data.loadComparisons();
		if (!tooltipVisible || anyPlaying) return;
		for (const layer of fieldLayers) layer.data.loadComparisons();
	});

	// Read each model on its own grid. Interpolated and stand-in frames have no readings.
	const tooltipReadings = $derived(
		fieldDrawings.flatMap((drawing, i) => {
			if (!drawing || anyPlaying) return [];
			const { area, display, overlay } = drawing;
			if (display.smooth && area && !insideArea(area, tooltipLon, tooltipLat)) return [];
			const models = fieldLayers[i].data.readings.map(({ source, frames, frame }) => {
				const value = frames && valueAt(frames, tooltipLon, tooltipLat, frame);
				const reading =
					frames && value != null ? overlay.reading(value, frames.descriptor.encoding.max) : null;
				return { id: source.model_id, reading, loading: frames === undefined };
			});
			return models.some((model) => model.reading) ? [{ overlay, models }] : [];
		})
	);

	const fieldPeriod = $derived(windowLabel(selectedBin));
	const weekRanges = $derived(
		bins.labels.map((label, i) =>
			selectedDate && i < bins.laterIndex ? forecastPeriod(i + 1) : label
		)
	);

	function fieldLegend(layer: FieldMapLayer) {
		const { overlay, data } = layer;
		const model = modelDisplayName(data.source?.model_id ?? '');
		const period = data.standIn ? leadLabel(selectedBin + 1) : fieldPeriod;
		const frames = drawnFrames(data)?.frames;
		return {
			id: overlay.id,
			title: `${model} · ${overlay.labels[forecastUnit]} · ${period}`,
			finalDay: forecastUnit === 'day' && frames?.descriptor.step.values.at(-1) === selectedBin + 1,
			bands: frames ? fillBands(overlay.style, frames) : null,
			units: frames?.descriptor.units ?? ''
		};
	}

	const currentLegends = $derived(fieldLayers.filter((l) => drawnFrames(l.data)).map(fieldLegend));
	let previousField = $state.raw<{
		legends: ReturnType<typeof fieldLegend>[];
		issued: string;
		steps: number[];
		unit: string;
	}>();
	$effect(() => {
		if (!onsetOffered && !fieldPending)
			previousField = currentLegends.length
				? {
						legends: currentLegends,
						issued: selectedDate,
						steps: forecastSteps,
						unit: forecastUnit
					}
				: undefined;
	});
	const heldField = $derived(
		fieldPending && primaryField && layerDisplay[primaryField.overlay.id].visible
			? previousField
			: undefined
	);
	const playerSteps = $derived(heldField?.unit === forecastUnit ? heldField.steps : forecastSteps);
	const fieldLegends = $derived(heldField?.legends ?? currentLegends);

	function fieldGapNote(layer: FieldMapLayer): string | null {
		const quantity = layer.overlay.labels[forecastUnit];
		switch (layer.data.gap) {
			case 'no-lead':
				if (!onsetOffered) return `No ${quantity} is available for this issue.`;
				return selectedBin >= bins.laterIndex
					? `Shown for set windows, not for “${bins.labels[bins.laterIndex]}”.`
					: `This forecast’s ${quantity} does not reach this window.`;
			case 'no-issue':
				if (fieldPending) return null;
				return `This forecast has no ${quantity} for this issue date.`;
			case 'failed':
				return `The ${quantity} could not be loaded.`;
			case 'loading':
				return onsetOffered && layer.data.standIn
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
		const missing = !fieldPending && layer.data.gap && layer.data.gap !== 'loading';
		return missing ? `${model} · nothing here` : model;
	}

	const onsetName = $derived(onsetEventName(forecastFacts?.region_id ?? regionId));
	const onsetRow = $derived.by((): LayerRow => ({
		id: ONSET_LAYER,
		label: `Chance of ${onsetName.toLowerCase()}`,
		summary: onsetSummary,
		visible: onsetDisplay.visible
	}));
	const layerRows = $derived.by((): LayerRow[] => [
		...(onsetOffered ? [onsetRow] : []),
		...offeredFieldLayers.map((layer) => ({
			id: layer.overlay.id,
			label: layer.overlay.labels[forecastUnit],
			summary: fieldSummary(layer),
			visible: layerDisplay[layer.overlay.id].visible
		}))
	]);
	let openLayer = $state<string | null>(onsetOffered ? ONSET_LAYER : MAP_OVERLAYS[0].id);

	// What the map stage says in place of the map while there is nothing to draw.
	// A rainfall layer switched off before it loaded is not loading: it waits to be shown.
	const loading = $derived(
		onsetOffered
			? !data && !error
			: fieldSources === null ||
					(primaryField != null &&
						issueDates.length === 0 &&
						layerDisplay[primaryField.overlay.id].visible)
	);
	const stageNotice = $derived.by((): { tone: 'muted' | 'error'; text: string } | null => {
		if (onsetOffered) {
			if (loading) return { tone: 'muted', text: 'Loading blend forecast…' };
			if (error) return { tone: 'error', text: error };
			if (!data?.points.length)
				return { tone: 'muted', text: 'No blend forecast data for this job.' };
			return null;
		}
		if (fieldSourcesError) return { tone: 'error', text: fieldSourcesError };
		const failed = primaryField?.data.gap === 'failed' ? fieldGapNote(primaryField) : null;
		if (failed) return { tone: 'error', text: failed };
		if (loading) return { tone: 'muted', text: 'Loading forecast…' };
		if (!fieldPending && primaryField?.data.gap) {
			const text = fieldGapNote(primaryField);
			if (text) return { tone: 'muted', text };
		}
		if (!primaryField) return { tone: 'muted', text: 'This forecast has no rainfall to map.' };
		return null;
	});

	function setLayerVisible(id: string, visible: boolean) {
		if (!onsetOffered && !visible) stopAllPlayback();
		layerDisplay[id].visible = visible;
	}

	function fieldLayerById(id: string): FieldMapLayer | null {
		return fieldLayers.find((layer) => layer.overlay.id === id) ?? null;
	}

	// ---- Compare forecast fields ----
	const canCompareRain = $derived(
		!!primaryField &&
			primaryField.data.sources.length > 1 &&
			layerDisplay[primaryField.overlay.id].visible
	);
	const canCompareBlends = $derived(offersModelChoice && resolution === 'weekly');
	const weeklyData = $derived(
		resolution === 'weekly' ? payloads[viewKey(DEFAULT_BLEND_FORECAST_VIEW)] : undefined
	);
	const baseline = $derived(data && selectedDate ? baselineAt(data, selectedDate, weeklyData) : []);
	const hasBaseline = $derived(baseline.some(Boolean));
	const canCompareForecasts = $derived(canCompareBlends || hasBaseline);
	const tooltipBaseline = $derived(
		tooltipPointIdx != null && tooltipProbs && !tooltipPassed && tooltipProbs.some((p) => p > 0)
			? baseline[tooltipPointIdx]?.[
					effectiveColorMode === 'expected' ? argmax(tooltipProbs) : selectedBin
				]
			: null
	);
	const canCompare = $derived(canCompareRain || onsetLegendShown);
	const otherView = $derived<BlendForecastView>({
		model: weeklyModel === 'weekly_model' ? 'daily_model' : 'weekly_model',
		resolution: 'weekly'
	});
	const otherData = $derived(payloads[viewKey(otherView)]);

	function compare(mode: ComparisonMode | null) {
		stopAllPlayback();
		tooltipVisible = false;
		comparing = mode;
	}

	$effect(() => {
		if (comparing !== 'blends') return;
		if (canCompareBlends) {
			const v = otherView;
			untrack(() => void loadView(v));
		} else if (data && !hasBaseline) comparing = 'windows';
	});

	const comparingOnset = $derived(comparing === 'windows' || comparing === 'blends');
	const comparisonGeometry = $derived(
		comparingOnset && data?.points.length ? onsetGeometry(data, gridStep, adm3Boundaries) : null
	);
	const otherGeometry = $derived(
		comparing === 'blends' && canCompareBlends && otherData?.points.length
			? onsetGeometry(otherData, gridStepFor(otherData), adm3Boundaries)
			: null
	);
	const comparisonIssue = $derived(
		comparingOnset && data && selectedDate ? onsetIssue(data, selectedDate, cellConsensus) : null
	);
	const otherConsensus = $derived(
		otherGeometry && otherData
			? otherData.points.map((pt) => consensusOnsetDay(bins, otherData!.issue_dates, pt.probs))
			: []
	);
	const otherIssue = $derived(
		comparing === 'blends' && canCompareBlends && otherData && selectedDate
			? onsetIssue(otherData, selectedDate, otherConsensus)
			: null
	);
	const comparingBins = $derived(windowIndices(bins, selectedBin));
	const comparisonMax = $derived.by(() => {
		if (!data || resolution === 'weekly' || !comparingOnset) return 1;
		if (comparing === 'windows' && comparingBins.includes(bins.laterIndex)) return 1;
		const rows = data.points.map((pt) => pt.probs[dateIndex] ?? EMPTY_PROBS);
		if (comparing === 'blends') {
			for (const row of baseline) if (row) rows.push(row);
		}
		return probScaleMax(bins, rows, selectedBin);
	});
	const comparisonHome = $derived(
		comparingOnset
			? (comparisonGeometry?.home ?? null)
			: primaryField?.data.grid
				? gridView(primaryField.data.grid)
				: null
	);
	const blendName = (model: BlendForecastModel) =>
		model === 'weekly_model' ? 'Week-level blend' : 'Day-level blend';
	const comparisonTitle = $derived(
		comparing === 'rainfall'
			? `${primaryField?.overlay.labels[forecastUnit] ?? 'Rainfall'} · ${fieldPeriod}`
			: `${onsetName} probability · ${comparing === 'blends' ? fieldPeriod : blendName(view.model)}`
	);
	const comparisonPlanes = $derived.by((): Plane[] => {
		if (!comparing) return [];
		if (comparing === 'rainfall') {
			if (!primaryField || fieldJobId !== sourcesJobId || !primaryField.data.drawn) return [];
			const { overlay, data: field } = primaryField;
			return field.readings.map(({ source, frames, frame }, i) =>
				rainfallPlane(
					modelDisplayName(source.model_id),
					i === 0,
					frames,
					frame,
					overlay.style.bands[forecastUnit]
				)
			);
		}
		if (!comparisonGeometry || !comparisonIssue) return [];
		const plane = (label: string, bin: number) =>
			onsetPlane(
				label,
				bin === selectedBin,
				comparisonGeometry!,
				comparisonIssue!,
				bin,
				comparisonMax,
				reversed
			);
		if (comparing === 'windows')
			return comparingBins.map((i) =>
				plane(
					i === bins.laterIndex ? binDateLabel(bins, selectedDate, i) : forecastPeriod(i + 1),
					i
				)
			);
		const planes = [plane(blendName(view.model), selectedBin)];
		if (canCompareBlends) {
			const label = blendName(otherView.model);
			planes.push(
				otherGeometry && otherIssue
					? onsetPlane(
							label,
							false,
							otherGeometry,
							otherIssue,
							selectedBin,
							comparisonMax,
							reversed
						)
					: {
							label,
							selected: false,
							notice: viewErrors[viewKey(otherView)] || otherData ? 'Unavailable' : 'Loading…'
						}
			);
		}
		if (hasBaseline)
			planes.push(
				onsetPlane(
					modelDisplayName('climatology'),
					false,
					comparisonGeometry,
					baseline.map((probs) => ({ passed: false, probs })),
					selectedBin,
					comparisonMax,
					reversed
				)
			);
		return planes;
	});
	const comparisonMessage = $derived(
		stageNotice?.text ??
			(comparing === 'rainfall' && !primaryField
				? 'No rainfall available for this issue.'
				: comparing === 'rainfall' && primaryField && primaryField.data.gap !== 'loading'
					? fieldGapNote(primaryField)
					: null) ??
			'Loading forecast…'
	);

	// ---- Flat map or globe ---------------------------------------------------------
	//
	// Null follows the forecast: the globe for a grid round the world, else flat.
	let shapeChoice = $state<MapShape | null>(null);
	const shownGrid = $derived<RegularGrid | null>(
		onsetStore?.grid ?? primaryField?.data.grid ?? null
	);
	const mapShape = $derived(shapeChoice ?? defaultShape(shownGrid));
	const MAP_SHAPES = Object.keys(MAP_SHAPE_LABELS) as MapShape[];

	function moveCamera(camera: MapCamera) {
		if (!map) return;
		if ('fit' in camera) map.fitBounds(camera.fit, { padding: 24, duration: 0 });
		else map.jumpTo(camera);
	}

	/** The projection lives in the map's style, so it is set again after every style load. */
	function applyShape() {
		map?.setProjection(projectionFor(mapShape));
	}

	// The shape the camera was last framed for; null before the first framing.
	let framedShape: MapShape | null = null;
	// Until the globe has faced the forecast's area, or the reader has moved the map themself.
	let mayFaceArea = true;

	/**
	 * Without onset cells to frame, the first model's grid is framed once. A whole
	 * world is framed again for each shape, and turned to the forecast's area when
	 * that arrives late, unless the reader has moved the map; a region keeps the
	 * reader's view.
	 */
	function needsFraming(
		grid: RegularGrid,
		shape: MapShape,
		focus: [number, number] | null
	): boolean {
		const world = wrapsLongitude(grid);
		if (!framedShape) return !onsetOffered || world;
		if (!world) return false;
		return framedShape !== shape || (focus != null && mayFaceArea);
	}

	$effect(() => {
		if (mapReady) applyShape();
	});

	$effect(() => {
		const shape = mapShape;
		const grid = shownGrid;
		const focus = regionArea.centre;
		if (!mapReady) return;
		untrack(() => {
			if (!map || !grid || !needsFraming(grid, shape, focus)) return;
			moveCamera(cameraFor(shape, grid, focus ?? map.getCenter().toArray()));
			framedShape = shape;
			if (focus) mayFaceArea = false;
		});
	});

	// While playing, the controls and vector cells follow the nearest issue date.
	$effect(() => {
		if (!issuePlayback.playing) return;
		const nearest = issueDates[Math.round(issuePlayback.position)];
		if (nearest && nearest !== untrack(() => selectedDate)) selectedDate = nearest;
	});

	function stopAllPlayback() {
		stopPlay();
		stopWindowPlay();
	}

	function selectDate(d: string) {
		stopAllPlayback();
		selectedDate = d;
	}

	// Any press on the slider stops playback, even one that leaves its value as is.
	function pressTimeline(
		e: PointerEvent & { currentTarget: HTMLInputElement },
		select: (i: number) => void
	) {
		stopAllPlayback();
		const slider = e.currentTarget;
		const box = slider.getBoundingClientRect();
		const tapped = tappedIndex(e.clientX - box.left, {
			width: box.width,
			thumb: box.height,
			current: slider.valueAsNumber,
			count: Number(slider.max) + 1
		});
		if (tapped !== null) select(tapped);
	}

	function stepDate(dir: 1 | -1) {
		stopAllPlayback();
		const next = issueDates[dateIndex + dir];
		if (next) selectedDate = next;
	}

	function togglePlay() {
		if (playing) return stopPlay();
		if (!issueDates.length) return;
		stopWindowPlay();
		if (issueJobs?.size && !onsetOffered) {
			playingSchedule = true;
			return;
		}
		issuePlayback.seek(dateIndex);
		issuePlayback.toggle();
	}

	function stopPlay() {
		playingSchedule = false;
		if (!issuePlayback.playing) return;
		issuePlayback.stop();
		const settled = issueDates[issuePlayback.position];
		if (settled) selectedDate = settled;
	}

	function forecastPeriod(step: number) {
		if (!selectedDate || !step) return '—';
		const end = isoToDay(selectedDate) + bins.binDays * step;
		const last = dayToIso(end);
		if (forecastUnit === 'day') return fmtDate(last);
		const first = dayToIso(end - 6);
		const through = first.slice(0, 7) === last.slice(0, 7) ? Number(last.slice(8)) : fmtDate(last);
		return `${fmtDate(first)}–${through}`;
	}

	function selectStep(index: number) {
		stopAllPlayback();
		const step = forecastSteps[index];
		if (step) setBin(step - 1);
	}

	function selectResolution(next: BlendForecastResolution) {
		stopAllPlayback();
		resolution = next;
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

	// What the map shows: the onset it forecasts, or the models' own forecast.
	const railKind = $derived(onsetOffered ? onsetName : 'Model forecast');

	const railTitle = $derived(forecastFacts?.region_name ?? exportContext?.area ?? railKind);
	const railSubtitles = $derived(
		[
			railTitle !== railKind ? railKind : null,
			dataThrough ? `Data through ${formatIssueDate(dataThrough)}` : null
		].filter((line) => line !== null)
	);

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

	function leadLabel(step: number) {
		if (forecastUnit === 'week') return `Week ${step}`;
		return `Init +${step} ${step === 1 ? 'day' : 'days'}`;
	}

	function windowLabel(idx: number): string {
		if (onsetOffered && idx === bins.laterIndex) {
			return selectedDate
				? `${bins.labels[idx]} (${binDateLabel(bins, selectedDate, idx)})`
				: bins.labels[idx];
		}
		const offset = leadLabel(idx + 1);
		return selectedDate ? `${forecastPeriod(idx + 1)} · ${offset}` : offset;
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
		let overlayRail = false;
		function fitRail() {
			const overlay = getComputedStyle(rail).position === 'absolute';
			if (overlay && !overlayRail) collapsed = true;
			overlayRail = overlay;
		}
		fitRail();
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
			// Cells already drawn re-add the opening outlines above themselves; this covers a
			// map without them, so a forecast with no cells still shows its borders.
			boundaries.reloadVisible();
		});

		// Keep the GL canvas fitted as the rail collapses/expands (and on any
		// container resize); fires through the width transition for a smooth redraw.
		resizeObserver = new ResizeObserver(() => {
			fitRail();
			map?.resize();
		});
		resizeObserver.observe(mapHost);

		map.on('movestart', (e) => {
			if (e.originalEvent) mayFaceArea = false;
		});
		map.on('mousemove', (e) => {
			if (map && pointerOffTheEarth(e.point, map.project(e.lngLat))) {
				tooltipVisible = false;
				tooltipPointIdx = null;
				return;
			}
			tooltipX = e.point.x;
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
	<div class="setting inline">
		<span class="setting-label">Shading</span>
		<div class="segmented">
			<button
				aria-pressed={!layerDisplay[id].smooth}
				onclick={() => (layerDisplay[id].smooth = false)}
			>
				Cells
			</button>
			<button
				aria-pressed={layerDisplay[id].smooth}
				onclick={() => (layerDisplay[id].smooth = true)}
			>
				Smooth
			</button>
		</div>
	</div>
{/snippet}

{#snippet opacityControl(id: string)}
	{@const percent = Math.round(layerDisplay[id].opacity * 100)}
	<div class="setting inline">
		<label class="setting-label" for="opacity-{uid}-{id}">Opacity</label>
		<input
			id="opacity-{uid}-{id}"
			class="rail-range"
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
{/snippet}

{#snippet onsetSettings()}
	{#if offersModelChoice && resolution === 'weekly'}
		<div class="setting">
			<span class="setting-label">Blend</span>
			<div class="choice-list">
				<button
					aria-pressed={weeklyModel === 'weekly_model'}
					onclick={() => (weeklyModel = 'weekly_model')}
				>
					Week-level blend
				</button>
				<button
					aria-pressed={weeklyModel === 'daily_model'}
					onclick={() => (weeklyModel = 'daily_model')}
				>
					Day-level blend
				</button>
			</div>
		</div>
	{/if}

	<div class="setting">
		<span class="setting-label">Color by</span>
		<div class="choice-list">
			<button aria-pressed={effectiveColorMode === 'window'} onclick={() => (colorMode = 'window')}>
				By window
			</button>
			<button
				aria-pressed={effectiveColorMode === 'expected'}
				onclick={() => (colorMode = 'expected')}
			>
				Expected onset
			</button>
			<button
				aria-pressed={effectiveColorMode === 'change'}
				disabled={!prevDate}
				title="Select an issue date after the first to see probability shifts"
				onclick={() => (colorMode = 'change')}
			>
				Shift vs prev
			</button>
		</div>
	</div>

	{#if effectiveColorMode !== 'change'}
		<div class="setting inline">
			<span class="setting-label">Soonest</span>
			<div class="segmented">
				<button aria-pressed={soonestColor === 'yellow'} onclick={() => (soonestColor = 'yellow')}>
					<span class="colour-dot" style="background: {windowColor(bins, 0, false)}"></span>
					Yellow
				</button>
				<button aria-pressed={soonestColor === 'purple'} onclick={() => (soonestColor = 'purple')}>
					<span class="colour-dot" style="background: {windowColor(bins, 0, true)}"></span>
					Purple
				</button>
			</div>
		</div>
	{/if}

	{#if gridMode}
		{@render shadingControl(ONSET_LAYER)}
	{/if}
	{@render opacityControl(ONSET_LAYER)}

	<details class="layer-legend">
		<summary>Legend</summary>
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
						<span>{windowLabel(i)}</span>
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
		<div class="setting inline">
			<label class="setting-label" for="layer-model-{uid}-{id}">Model</label>
			<select
				id="layer-model-{uid}-{id}"
				class="rail-select"
				value={layer.data.source?.model_id}
				onchange={(e) => {
					stopAllPlayback();
					layer.data.model = e.currentTarget.value;
				}}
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
	{@const legend =
		heldField?.legends.find((item) => item.id === id) ??
		(layer.data.drawn ? fieldLegend(layer) : null)}
	{#if legend}
		<details class="layer-legend">
			<summary>Legend</summary>
			<p class="legend-caption">{legend.title}</p>
			{#if legend.bands}
				<BandLegend bands={legend.bands} units={legend.units} />
			{/if}
		</details>
	{/if}
{/snippet}

{#snippet timeline(
	count: number,
	index: number,
	label: string,
	valueText: string | undefined,
	markers: { i: number; label: string }[],
	select: (i: number) => void
)}
	<div class="timeline" style="--played: {timelineFraction(index, count)}">
		<div class="timeline-rail" aria-hidden="true">
			<div class="timeline-played"></div>
			{#each { length: count } as _, i (i)}
				<span
					class="timeline-tick"
					class:played={i <= index}
					style="--at: {timelineFraction(i, count)}"
				></span>
			{/each}
		</div>
		<input
			class="timeline-slider"
			type="range"
			min="0"
			max={Math.max(0, count - 1)}
			value={Math.max(0, index)}
			disabled={count < 2 || fieldPending}
			aria-label={label}
			aria-valuetext={valueText}
			onpointerdown={(e) => pressTimeline(e, select)}
			oninput={(e) => select(e.currentTarget.valueAsNumber)}
		/>
		<div class="timeline-months" aria-hidden="true">
			{#each markers as m (m.i)}
				<span style="--at: {timelineFraction(m.i, count)}">{m.label}</span>
			{/each}
		</div>
	</div>
{/snippet}

{#snippet rainfallPlayer()}
	{@const count = playerSteps.length}
	{@const index = Math.max(0, playerSteps.indexOf(selectedBin + 1))}
	{@const markers = playerSteps.flatMap((step, i) =>
		i === 0 || i === count - 1 ? [{ i, label: forecastPeriod(step) }] : []
	)}
	{@const period = forecastPeriod(selectedBin + 1)}
	{@const showWeekCount = forecastUnit === 'week' && count === playerSteps.at(-1)}
	<div class="time-dock rainfall-player">
		<div class="dock-row forecast-options">
			<div class="dock-row issued">
				<span class="dock-label">Issued</span>
				{#if dateCount > 1}
					<div class="issue-controls">
						<button
							class="dock-btn"
							aria-label="Previous issue date"
							title="Previous issue date"
							disabled={dateIndex <= 0}
							onclick={() => stepDate(-1)}
						>
							‹
						</button>
						<select
							class="rail-select"
							aria-label="Forecast issued"
							value={selectedDate}
							onchange={(e) => selectDate(e.currentTarget.value)}
						>
							{#each issueDates as date (date)}
								<option value={date}>{formatIssueDate(date)}</option>
							{/each}
						</select>
						<button
							class="dock-btn"
							aria-label="Next issue date"
							title="Next issue date"
							disabled={dateIndex >= dateCount - 1}
							onclick={() => stepDate(1)}
						>
							›
						</button>
					</div>
					<button
						class="issue-play"
						onclick={togglePlay}
						disabled={!playing && !forecastSteps.length}
					>
						{playing ? 'Pause' : 'Play'} issue dates
					</button>
				{:else if selectedDate}
					<strong>{formatIssueDate(selectedDate)}</strong>
				{/if}
			</div>
			<div class="dock-row playback-options">
				<label class="dock-row">
					<span class="dock-label">Per step</span>
					<select class="rail-select" bind:value={secondsPerStep} aria-label="Playback interval">
						{#each [0.5, 1, 1.5, 2, 3] as seconds (seconds)}
							<option value={seconds}>{seconds} s</option>
						{/each}
					</select>
				</label>
				<div class="segmented">
					<button aria-pressed={resolution === 'daily'} onclick={() => selectResolution('daily')}>
						By day
					</button>
					<button aria-pressed={resolution === 'weekly'} onclick={() => selectResolution('weekly')}>
						By week
					</button>
				</div>
			</div>
		</div>
		<div class="dock-row forecast-row" role="group" aria-label="Forecast for">
			<div class="issue-controls">
				<button
					class="dock-btn"
					disabled={fieldPending || index <= 0}
					aria-label={`Previous forecast ${forecastUnit}`}
					onclick={() => selectStep(index - 1)}
				>
					‹
				</button>
				<button
					class="dock-btn play"
					disabled={!windowPlayback.playing && forecastSteps.length < 2}
					aria-label={`${windowPlayback.playing ? 'Pause' : 'Play'} forecast ${forecastUnit}s`}
					title={`${windowPlayback.playing ? 'Pause' : 'Play'} forecast ${forecastUnit}s`}
					onclick={toggleWindowPlay}
				>
					{windowPlayback.playing ? '❙❙' : '▶'}
				</button>
				<button
					class="dock-btn"
					disabled={fieldPending || index >= count - 1}
					aria-label={`Next forecast ${forecastUnit}`}
					onclick={() => selectStep(index + 1)}
				>
					›
				</button>
			</div>
			<div class="issue-date" class:weekly={resolution === 'weekly'}>
				<span class="issue-date-value">{period}</span>
				<span class="dock-label">
					{leadLabel(selectedBin + 1)}{showWeekCount ? ' of ' + count : ''}
				</span>
			</div>
			{@render timeline(count, index, `Forecast ${forecastUnit}`, fieldPeriod, markers, selectStep)}
		</div>
	</div>
{/snippet}

{#snippet windowPicker()}
	<div class="dock-row window-row" role="group" aria-label="Forecast window">
		<span class="dock-label">Window</span>
		{#if offersDailyView}
			<div class="segmented">
				<button aria-pressed={resolution === 'weekly'} onclick={() => selectResolution('weekly')}>
					By week
				</button>
				<button aria-pressed={resolution === 'daily'} onclick={() => selectResolution('daily')}>
					By day
				</button>
			</div>
		{/if}
		{#if windowInUse && view.resolution === 'weekly'}
			<div class="segmented window-bins">
				{#each weekRanges as range, i (i)}
					<button
						aria-label={windowLabel(i)}
						aria-pressed={i === selectedBin}
						onclick={() => selectBin(i)}
					>
						{range}
					</button>
				{/each}
			</div>
		{:else if windowInUse}
			<div class="day-picker">
				<span class="day-readout">{fieldPeriod}</span>
				<span class="day-end">
					{selectedDate ? binDateLabel(bins, selectedDate, 0) : bins.labels[0]}
				</span>
				<input
					class="rail-range"
					type="range"
					min="0"
					max={bins.laterIndex}
					step="1"
					value={selectedBin}
					aria-label="Forecast day"
					aria-valuetext={fieldPeriod}
					oninput={(e) => selectBin(Number(e.currentTarget.value))}
				/>
				<span class="day-end">Later</span>
			</div>
		{/if}
		{#if windowInUse}
			<button
				class="dock-btn"
				class:active={windowPlayback.playing}
				aria-label={`${windowPlayback.playing ? 'Pause' : 'Play'} the onset windows`}
				title={windowPlayback.playing ? 'Pause' : 'Play through the windows'}
				onclick={toggleWindowPlay}
			>
				{windowPlayback.playing ? '❙❙' : '▶'}
			</button>
		{/if}
	</div>
{/snippet}

{#snippet issueTimeline()}
	<div class="dock-row issue-row" role="group" aria-label="Forecast issue date">
		<div class="issue-controls">
			<button
				class="dock-btn"
				aria-label="Previous forecast"
				disabled={dateIndex <= 0}
				onclick={() => stepDate(-1)}
			>
				‹
			</button>
			<button class="dock-btn play" aria-label={playing ? 'Pause' : 'Play'} onclick={togglePlay}>
				{playing ? '❙❙' : '▶'}
			</button>
			<button
				class="dock-btn"
				aria-label="Next forecast"
				disabled={dateIndex >= dateCount - 1}
				onclick={() => stepDate(1)}
			>
				›
			</button>
		</div>
		<div class="issue-date">
			<span class="dock-label">Issued</span>
			<span class="issue-date-value">{selectedDate ? fmtDate(selectedDate) : '—'}</span>
		</div>
		{@render timeline(
			dateCount,
			dateIndex,
			'Forecast issued',
			selectedDate ? fmtDate(selectedDate) : undefined,
			monthMarkers(issueDates),
			(i) => selectDate(issueDates[i])
		)}
	</div>
{/snippet}

<div class="map-frame">
	<dialog
		bind:this={fullscreenDialog}
		class="fullscreen-dialog"
		aria-label="Forecast map"
		onclose={leaveFullscreen}
	></dialog>
	<div bind:this={mapRoot} class="blend-map-wrap" class:fullscreen class:rainfall={!onsetOffered}>
		<aside
			bind:this={rail}
			class="control-rail"
			class:comparing={!!comparing}
			class:collapsed
			inert={collapsed || comparing !== null}
			data-tour="forecast-controls"
		>
			<header class="rail-header">
				<div class="rail-heading">
					<span class="rail-title">{railTitle}</span>
					{#each railSubtitles as line (line)}<span class="rail-subtitle">{line}</span>{/each}
				</div>
				<button
					class="icon-btn"
					aria-label="Hide controls"
					title="Hide controls"
					onclick={() => (collapsed = true)}
				>
					«
				</button>
			</header>
			{#if forecastFacts?.onset_definition}
				<details class="rail-about">
					<summary>How onset is defined</summary>
					<p>{forecastFacts.onset_definition}</p>
				</details>
			{/if}

			<section class="rail-section">
				<h3 class="section-title">Layers</h3>
				<MapLayerList
					layers={layerRows}
					open={openLayer}
					onToggle={setLayerVisible}
					onOpen={(id) => (openLayer = id)}
					settings={layerSettings}
				/>
			</section>

			<section class="rail-section">
				<h3 class="section-title">Map</h3>
				<div class="setting inline">
					<label class="setting-label" for="basemap-{uid}">Base map</label>
					<select id="basemap-{uid}" class="rail-select" bind:value={selectedBasemap}>
						{#each basemapChoices as style (style.id)}
							<option value={style.id}>{style.label}</option>
						{/each}
					</select>
				</div>
				<div class="setting inline">
					<span class="setting-label">View</span>
					<div class="segmented">
						{#each MAP_SHAPES as shape (shape)}
							<button aria-pressed={mapShape === shape} onclick={() => (shapeChoice = shape)}>
								{MAP_SHAPE_LABELS[shape]}
							</button>
						{/each}
					</div>
				</div>
				{#if regionId}
					<div class="setting inline">
						<span class="setting-label">Borders</span>
						<div class="segmented">
							{#each boundaryLevels as level (level)}
								<button
									aria-pressed={boundaries.visibleLevels.has(level)}
									disabled={boundaries.loading.has(level)}
									onclick={() => boundaries.toggle(level)}
								>
									{opening.boundaryLabels?.[level] ?? BOUNDARY_LEVELS[level].label}
								</button>
							{/each}
						</div>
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
				{/if}
			</section>

			{#if onsetOffered}
				<footer class="rail-footer">
					<h3 class="section-title">Download</h3>
					<div class="export-actions">
						{#if exportContext}
							<MapExportButton
								map={() => map}
								text={() => exportText(selectedDate ?? '')}
								disabled={!data || !selectedDate}
							/>
						{/if}
						<button
							type="button"
							class="export-btn"
							disabled={!data || !selectedDate}
							title="Download forecast briefing table as CSV"
							onclick={exportCsv}
						>
							Export CSV
						</button>
						<button
							type="button"
							class="export-btn"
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
				</footer>
			{/if}
		</aside>

		<div class="map-area" data-tour="forecast-map">
			<div class="map-stage" class:comparing={!!comparing}>
				{#if collapsed && !comparing}
					<button
						class="icon-btn rail-reopen"
						aria-label="Show controls"
						title="Show controls"
						onclick={() => (collapsed = false)}
					>
						»
					</button>
				{/if}
				<button
					bind:this={fullscreenButton}
					class="fullscreen-btn"
					aria-label={fullscreen ? 'Exit full screen' : 'View full screen'}
					title={fullscreen ? 'Exit full screen (Esc)' : 'View full screen'}
					onclick={toggleFullscreen}
				>
					<svg
						width="1em"
						height="1em"
						viewBox="0 0 24 24"
						fill="none"
						stroke="currentColor"
						stroke-width="2"
						aria-hidden="true"
					>
						<path
							d={fullscreen
								? 'M3 9h6V3 M15 3v6h6 M3 15h6v6 M15 21v-6h6'
								: 'M3 9V3h6 M15 3h6v6 M3 15v6h6 M15 21h6v-6'}
						/>
					</svg>
					{#if fullscreen}<span>Exit<span class="exit-label">{' full screen'}</span></span>{/if}
				</button>
				<div
					class="map-host"
					inert={!!comparing}
					bind:this={mapHost}
					bind:clientWidth={mapWidth}
				></div>
				{#if comparing}
					<Comparison
						home={comparisonHome}
						planes={comparisonPlanes}
						title={comparisonTitle}
						message={comparisonMessage}
						close={() => compare(null)}
					>
						{#snippet choices()}
							{#if onsetLegendShown && (canCompareForecasts || canCompareRain)}
								<div class="segmented">
									{#if canCompareForecasts}
										<button aria-pressed={comparing === 'blends'} onclick={() => compare('blends')}>
											Forecasts
										</button>
									{/if}
									<button aria-pressed={comparing === 'windows'} onclick={() => compare('windows')}>
										Windows
									</button>
									{#if canCompareRain}
										<button
											aria-pressed={comparing === 'rainfall'}
											onclick={() => compare('rainfall')}
										>
											Rainfall
										</button>
									{/if}
								</div>
							{/if}
						{/snippet}
						{#snippet legend()}
							{#if comparing === 'rainfall' && primaryField}
								<div class="comparison-bands">
									<BandLegend bands={primaryField.overlay.style.bands[forecastUnit]} units="mm" />
								</div>
								{#if forecastUnit === 'day' && primaryField.data.readings.some((r) => r.frames?.descriptor.step.values.at(-1) === selectedBin + 1)}
									<span>The final day may cover less than 24 hours.</span>
								{/if}
							{:else}
								<div class="map-legend-ramp">
									0% <div class="map-legend-bar" style:background={probGradient(reversed)}></div>
									{fmtProb(comparisonMax)}
								</div>
								{#if comparisonIssue?.some((c) => c.passed) || otherIssue?.some((c) => c.passed)}<span>
										Gray · Peak onset window passed
									</span>{/if}
								{#if boundaryError}<span>
										District borders unavailable · Showing centroids
									</span>{/if}
							{/if}
						{/snippet}
					</Comparison>
				{:else}
					{#if canCompare && !stageNotice}
						<button
							class="compare-toggle"
							onclick={() =>
								compare(
									onsetLegendShown ? (canCompareForecasts ? 'blends' : 'windows') : 'rainfall'
								)}
						>
							<span class="icon-[lucide--layers]" aria-hidden="true"></span>
							{onsetLegendShown ? 'Compare onset' : 'Compare models'}
						</button>
					{/if}
				{/if}
				{#if !comparing && selectedDate && (onsetLegendShown || fieldLegends.length > 0)}
					<div
						class="map-legend"
						class:dark={isDark}
						class:rail-collapsed={collapsed}
						role="region"
						aria-label="Map legend"
					>
						{#if onsetLegendShown}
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
										<div
											class="map-legend-bar"
											style="background: {windowGradient(reversed)}"
										></div>
										<span class="map-legend-end">Later</span>
									</div>
								{/if}
							</div>
							{#if effectiveColorMode === 'change' && hasNewToHorizon}
								<div class="map-legend-note">
									<span class="map-legend-swatch" style="background: {NO_DELTA_COLOR}"></span>
									<span>{noDeltaLabel}</span>
								</div>
							{/if}
							{#if passedLegendLabel}
								<div class="map-legend-note">
									<span class="map-legend-swatch" style="background: {ONSET_PASSED_COLOR}"></span>
									<span>{passedLegendLabel}</span>
								</div>
							{/if}
						{/if}
						{#if heldField}
							<span class="loading-issue" role="status">
								Loading… Showing forecast issued {fmtDate(heldField.issued)}
							</span>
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
							{#if legend.finalDay}
								<span class="map-legend-note">The final day may cover less than 24 hours.</span>
							{/if}
						{/each}
					</div>
				{/if}

				{#if !comparing && selectedCell && data}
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

				{#if !comparing && stageNotice}
					<div class="overlay {stageNotice.tone}">{stageNotice.text}</div>
				{/if}

				{#if !comparing && boundaryError && data && usesAdm3Polygons(data)}
					<div class="boundary-note">ADM3 boundaries unavailable; showing centroids.</div>
				{/if}

				{#if !comparing && tooltipVisible && !loading && (onsetDisplay.visible || tooltipReadings.length > 0)}
					<MapTooltip
						x={tooltipX}
						y={tooltipY}
						{mapWidth}
						coords={formatLatLon(tooltipLat, tooltipLon)}
					>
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
										title="{windowLabel(i)}: {fmtProb(probs[i] ?? 0)}"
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
							<span class="tt-summary">
								Most likely {windowLabel(peak)} · {fmtProb(probs[peak] ?? 0)}
							</span>
							{#if effectiveColorMode !== 'expected' && selectedBin !== peak}
								<span class="tt-summary">
									{fieldPeriod} · {fmtProb(probs[selectedBin] ?? 0)}
								</span>
							{/if}
						{:else if onsetDisplay.visible && tooltipProbs}
							<span class="tt-caption">{onsetName} timing</span>
							<div class="tt-spark">
								{#each weekRanges as range, i (i)}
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
										<span class="tt-lbl">{range}</span>
									</div>
								{/each}
							</div>
						{/if}
						{#if onsetDisplay.visible && tooltipBaseline != null && tooltipProbs}
							{@const bin = effectiveColorMode === 'expected' ? argmax(tooltipProbs) : selectedBin}
							{@const gap = Math.round(100 * (tooltipProbs[bin] - tooltipBaseline))}
							<span class="tt-summary">
								{modelDisplayName('climatology')} · {windowLabel(bin)} · {fmtProb(tooltipBaseline)}
							</span>
							<span class="tt-shift">
								Forecast vs baseline · {gap > 0 ? '+' : ''}{gap} percentage {Math.abs(gap) === 1
									? 'point'
									: 'points'}
							</span>
						{/if}
						{#each tooltipReadings as { overlay, models } (overlay.id)}
							<span class="tt-caption">{overlay.labels[forecastUnit]}</span>
							<span class="tt-period">{fieldPeriod}</span>
							<dl class="tt-models">
								{#each models as model (model.id)}
									<div>
										<dt>{modelDisplayName(model.id)}</dt>
										<dd>{model.reading ?? (model.loading ? 'Loading…' : 'No data')}</dd>
									</div>
								{/each}
							</dl>
						{/each}
						{#if onsetDisplay.visible && tooltipShift && prevDate}
							<span class="tt-shift">
								{#if tooltipShift.delta === null}
									{tooltipShift.isTail
										? 'Horizon shifted — not comparable'
										: 'New to 4-week horizon'}
								{:else}
									Shift vs {fmtDate(prevDate)}: {fmtDelta(tooltipShift.delta)}
								{/if}
							</span>
						{/if}
					</MapTooltip>
				{/if}
			</div>

			{#if !onsetOffered && (dateCount > 0 || showWindowPicker)}
				{@render rainfallPlayer()}
			{:else if dateCount > 0 || showWindowPicker}
				<div class="time-dock">
					{#if dateCount > 0}{@render issueTimeline()}{/if}
					{#if showWindowPicker}{@render windowPicker()}{/if}
				</div>
			{/if}
		</div>
	</div>
</div>

<style>
	.map-frame {
		display: contents;
	}

	.blend-map-wrap {
		container: forecast-map / inline-size;
		position: absolute;
		inset: 0;
		display: flex;
		background: var(--color-bg);
	}

	.fullscreen-dialog {
		position: fixed;
		inset: 0;
		width: 100%;
		height: 100%;
		max-width: none;
		max-height: none;
		margin: 0;
		padding: 0;
		border: 0;
		overflow: hidden;
		overscroll-behavior: contain;
	}

	.fullscreen {
		--exit-space: 6.8rem;
	}
	.fullscreen .fullscreen-btn {
		width: auto;
		padding-inline: 0.6rem;
		font-size: 0.8rem;
		font-weight: 600;
		gap: 0.35rem;
		white-space: nowrap;
		z-index: 4;
	}
	@container map-area (max-width: 36rem) {
		.fullscreen .map-stage {
			--exit-space: 2.5rem;
		}
		.exit-label {
			display: none;
		}
	}

	.map-area {
		container: map-area / inline-size;
		display: flex;
		flex-direction: column;
		flex: 1;
		min-width: 0;
	}

	/* On short hosts the map keeps a floor and the dock scrolls instead. */
	.map-stage {
		position: relative;
		flex: 1;
		min-height: min(12rem, 55%);
	}

	.control-rail.comparing {
		display: none;
	}
	.comparing .map-host {
		visibility: hidden;
		opacity: 0;
	}
	.comparing .fullscreen-btn {
		right: 0.7rem;
		top: 0.5rem;
	}
	.compare-toggle {
		position: absolute;
		bottom: 1rem;
		left: 1rem;
		z-index: 2;
		display: flex;
		align-items: center;
		gap: 0.4rem;
		padding: 0.55rem 0.8rem;
		border-radius: 0.5rem;
		color: var(--color-accent-hover);
		background: var(--color-surface);
		box-shadow: 0 0.12rem 0.55rem #081a3252;
		font-weight: 700;
		font-size: 0.8rem;
		cursor: pointer;
	}
	.compare-toggle:hover {
		background: var(--color-accent-soft);
	}
	.comparison-bands {
		display: flex;
		width: min(100%, 20rem);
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

	/* ---- Controls shared by the rail and the time dock ----------------------- */

	.segmented {
		display: flex;
		gap: 0.125rem;
		min-width: 0;
		padding: 0.125rem;
		border-radius: 0.45rem;
		background: var(--color-surface-muted);
	}

	.segmented button,
	.choice-list button {
		align-items: center;
		border: none;
		border-radius: 0.32rem;
		background: transparent;
		color: var(--color-text-muted);
		font: inherit;
		font-size: var(--text-size-caption);
		font-weight: 600;
		cursor: pointer;
		transition:
			background 0.12s,
			color 0.12s,
			box-shadow 0.12s;
	}

	.segmented button:hover:not(:disabled, [aria-pressed='true']),
	.choice-list button:hover:not(:disabled, [aria-pressed='true']) {
		color: var(--color-text);
	}

	.segmented button {
		display: inline-flex;
		flex: 1 0 auto;
		justify-content: center;
		gap: var(--space-1);
		padding: 0.25rem var(--space-2);
		white-space: nowrap;
	}

	.segmented button[aria-pressed='true'] {
		background: var(--color-surface-raised);
		color: var(--color-accent);
		box-shadow: 0 1px 2px rgba(31, 26, 18, 0.16);
	}

	.segmented button:disabled,
	.choice-list button:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}

	.segmented button:focus-visible,
	.choice-list button:focus-visible,
	.icon-btn:focus-visible,
	.dock-btn:focus-visible {
		outline: 2px solid var(--color-accent);
		outline-offset: 1px;
	}

	.colour-dot {
		flex: none;
		width: 0.55rem;
		height: 0.55rem;
		border-radius: 50%;
		box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.15);
	}

	.rail-range {
		width: 100%;
		margin: 0;
		accent-color: var(--color-accent);
		cursor: pointer;
	}

	.rail-select,
	.export-btn {
		padding: 0.25rem var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-surface-raised);
		color: var(--color-text);
		font: inherit;
		font-size: var(--text-size-caption);
		font-weight: 600;
		cursor: pointer;
	}

	.rail-select {
		width: 100%;
	}

	.rail-select:hover,
	.export-btn:hover:not(:disabled) {
		border-color: var(--color-text-dim);
	}

	.export-btn:disabled {
		cursor: default;
		opacity: 0.55;
	}

	.rail-select option {
		color: #111;
	}

	.icon-btn,
	.dock-btn {
		flex: none;
		display: flex;
		align-items: center;
		justify-content: center;
		width: 1.75rem;
		height: 1.75rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-surface-raised);
		color: var(--color-text-muted);
		font-size: 0.85rem;
		line-height: 1;
		cursor: pointer;
		transition:
			background 0.12s,
			border-color 0.12s,
			color 0.12s;
	}

	.icon-btn:hover,
	.dock-btn:hover:not(:disabled) {
		color: var(--color-text);
		border-color: var(--color-text-dim);
	}

	/* ---- Control rail -------------------------------------------------------- */

	.control-rail {
		--rail-width: 16rem;
		flex: none;
		width: var(--rail-width);
		z-index: 3;
		display: flex;
		flex-direction: column;
		gap: var(--space-4);
		padding: var(--space-3) var(--space-3) 0;
		background: var(--color-surface);
		border-right: 1px solid var(--color-border);
		overflow-x: hidden;
		overflow-y: auto;
		scrollbar-width: thin;
		transition:
			width 0.22s ease,
			padding 0.22s ease;
	}

	/* Fixed content width, so nothing reflows while the rail slides shut. */
	.control-rail > :global(*) {
		min-width: calc(var(--rail-width) - 2 * var(--space-3));
	}

	@container forecast-map (max-width: 40rem) {
		.control-rail {
			position: absolute;
			inset: 0 auto 0 0;
			z-index: 5;
		}
	}

	.control-rail.collapsed {
		width: 0;
		padding-left: 0;
		padding-right: 0;
		border-right-width: 0;
	}

	.rail-header {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: var(--space-2);
	}

	.rail-heading {
		display: flex;
		flex-direction: column;
		gap: 0.1rem;
		min-width: 0;
	}

	.rail-title {
		font-family: var(--font-display);
		font-size: var(--text-size-lead);
		font-weight: 700;
		line-height: 1.25;
		color: var(--color-text);
	}

	.rail-subtitle {
		font-size: var(--text-size-caption);
		line-height: 1.35;
		color: var(--color-text-muted);
	}

	.rail-about {
		margin-top: calc(-1 * var(--space-2));
		font-size: var(--text-size-caption);
		line-height: 1.45;
		color: var(--color-text-muted);
	}

	.rail-about summary,
	.layer-legend summary {
		width: fit-content;
		font-size: var(--text-size-caption);
		font-weight: 600;
		color: var(--color-accent);
		cursor: pointer;
	}

	.rail-about p {
		margin: var(--space-1) 0 0;
	}

	.rail-section {
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
	}

	.section-title {
		margin: 0;
		font-size: var(--text-size-caption);
		font-weight: 700;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--color-text-dim);
	}

	.setting {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
	}

	.setting.inline {
		flex-direction: row;
		align-items: center;
		gap: var(--space-2);
	}

	.setting.inline > :not(.setting-label, .opacity-value) {
		flex: 1;
		min-width: 0;
	}

	.setting-label {
		flex: none;
		font-size: var(--text-size-caption);
		font-weight: 600;
		color: var(--color-text-muted);
	}

	.setting.inline .setting-label {
		width: 4rem;
	}

	.opacity-value {
		flex: none;
		min-width: 2.4rem;
		font-size: var(--text-size-caption);
		font-weight: 600;
		font-variant-numeric: tabular-nums;
		text-align: right;
		color: var(--color-text-muted);
	}

	.choice-list {
		display: flex;
		flex-direction: column;
		gap: 0.0625rem;
	}

	.choice-list button {
		display: flex;
		gap: var(--space-2);
		padding: 0.3rem var(--space-2);
		text-align: left;
	}

	.choice-list button::before {
		content: '';
		flex: none;
		width: 0.5rem;
		height: 0.5rem;
		border-radius: 50%;
		box-shadow: inset 0 0 0 1.5px var(--color-text-dim);
	}

	.choice-list button:hover:not(:disabled, [aria-pressed='true']) {
		background: var(--color-surface-muted);
	}

	.choice-list button[aria-pressed='true'] {
		background: var(--color-accent-light);
		color: var(--color-accent);
	}

	.choice-list button[aria-pressed='true']::before {
		background: var(--color-accent);
		box-shadow: none;
	}

	.layer-legend[open] summary {
		margin-bottom: var(--space-2);
	}

	.rail-footer {
		position: sticky;
		bottom: 0;
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		margin-top: auto;
		padding: var(--space-3) 0;
		border-top: 1px solid var(--color-border-subtle);
		background: var(--color-surface);
	}

	.export-actions {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-1);
	}

	.briefing-error {
		margin: 0;
		font-size: var(--text-size-caption);
		line-height: 1.4;
		color: var(--color-danger);
	}

	.rail-reopen {
		position: absolute;
		top: 0.7rem;
		left: 0.75rem;
		z-index: 3;
		width: 1.9rem;
		height: 1.9rem;
		background: rgba(255, 255, 255, 0.92);
		box-shadow: 0 1px 4px rgba(0, 0, 0, 0.18);
	}

	/* ---- Time dock: when the forecast was issued, and which window it shows ---- */

	/* Narrow maps stack the issue timeline above the window picker; wide ones
	   set them side by side. */
	.time-dock {
		flex: 0 1 auto;
		min-height: 0;
		overflow-y: auto;
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		padding: var(--space-2) var(--space-3);
		border-top: 1px solid var(--color-border);
		background: var(--color-surface);
	}

	.dock-row {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		min-width: 0;
	}

	.dock-label {
		flex: none;
		font-size: var(--text-size-caption);
		font-weight: 600;
		color: var(--color-text-dim);
	}

	.dock-btn:disabled {
		opacity: 0.35;
		cursor: not-allowed;
	}

	.dock-btn.play,
	.dock-btn.active {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: #fff;
		font-size: 0.7rem;
	}

	.dock-btn.play:hover:not(:disabled),
	.dock-btn.active:hover {
		background: var(--color-accent-hover);
		border-color: var(--color-accent-hover);
		color: #fff;
	}

	.window-row {
		flex-wrap: wrap;
	}

	.window-row .segmented {
		flex: none;
	}

	.window-row .window-bins {
		flex: 1 1 12rem;
		flex-wrap: wrap;
	}

	.day-picker {
		display: flex;
		flex: 1 1 12rem;
		align-items: center;
		gap: var(--space-2);
		min-width: 0;
	}

	.day-readout {
		flex: none;
		min-width: 7.5rem;
		font-size: var(--text-size-caption);
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: var(--color-text);
	}

	.day-end {
		flex: none;
		font-size: var(--text-size-caption);
		color: var(--color-text-dim);
	}

	/* On a narrow map the timeline wraps onto a full line of its own. */
	.issue-row {
		flex-wrap: wrap;
		gap: var(--space-2) var(--space-3);
	}

	.issue-controls {
		display: flex;
		flex: none;
		gap: var(--space-1);
	}

	.issue-date {
		display: flex;
		flex: none;
		flex-direction: column;
		min-width: 3.75rem;
		line-height: 1.15;
	}

	.issue-date-value {
		font-size: var(--text-size-body);
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: var(--color-text);
		white-space: nowrap;
	}

	/* A native range input carries the scrubbing (drag, click, keys); the rail,
	   ticks, and month labels under it are drawn in step with its thumb. */
	.timeline {
		--thumb: 1rem;
		--rail-top: 0.6rem;
		--rail-height: 0.25rem;
		container: timeline / inline-size;
		position: relative;
		flex: 1 1 10rem;
		min-width: 6rem;
		height: 2.1rem;
	}

	.timeline-rail,
	.timeline-months {
		position: absolute;
		left: calc(var(--thumb) / 2);
		right: calc(var(--thumb) / 2);
		pointer-events: none;
	}

	.timeline-rail {
		top: var(--rail-top);
		height: var(--rail-height);
		border-radius: 999px;
		background: var(--color-surface-muted);
	}

	.timeline-played {
		position: absolute;
		inset: 0 auto 0 0;
		width: calc(var(--played) * 100%);
		border-radius: inherit;
		background: var(--color-accent);
	}

	.timeline-tick {
		position: absolute;
		top: 50%;
		left: calc(var(--at) * 100%);
		width: 0.125rem;
		height: 0.5rem;
		border-radius: 999px;
		background: var(--color-text-dim);
		opacity: 0.55;
		transform: translate(-50%, -50%);
	}

	.timeline-tick.played {
		background: var(--color-accent);
		opacity: 1;
	}

	.timeline-slider {
		position: absolute;
		left: 0;
		right: 0;
		top: calc(var(--rail-top) + var(--rail-height) / 2 - var(--thumb) / 2);
		height: var(--thumb);
		margin: 0;
		background: transparent;
		appearance: none;
		cursor: pointer;
	}

	.timeline-slider:focus-visible {
		--thumb-shadow: 0 0 0 3px var(--color-accent-border);
		outline: none;
	}

	.timeline-slider::-webkit-slider-runnable-track {
		height: var(--thumb);
		background: transparent;
	}

	.timeline-slider::-moz-range-track {
		background: transparent;
	}

	.timeline-slider::-webkit-slider-thumb {
		box-sizing: border-box;
		width: var(--thumb);
		height: var(--thumb);
		border: 2px solid var(--color-accent);
		border-radius: 50%;
		background: var(--color-surface-raised);
		box-shadow: var(--thumb-shadow, 0 1px 3px rgba(31, 26, 18, 0.3));
		appearance: none;
	}

	.timeline-slider::-moz-range-thumb {
		box-sizing: border-box;
		width: var(--thumb);
		height: var(--thumb);
		border: 2px solid var(--color-accent);
		border-radius: 50%;
		background: var(--color-surface-raised);
		box-shadow: var(--thumb-shadow, 0 1px 3px rgba(31, 26, 18, 0.3));
	}

	.timeline-months {
		top: calc(var(--rail-top) + var(--rail-height) + 0.3rem);
		height: 1rem;
		overflow: hidden;
	}

	/* Each label leans back by its own position along the track, so the first
	   starts at its tick and the last ends at its tick instead of clipping. */
	.timeline-months span {
		position: absolute;
		left: calc(var(--at) * 100%);
		transform: translateX(calc(var(--at) * -100%));
		font-size: var(--text-size-caption);
		font-weight: 600;
		line-height: 1;
		color: var(--color-text-dim);
		white-space: nowrap;
	}

	/* Forced colors drop box-shadows, which carry the thumb's focus ring. */
	@media (forced-colors: active) {
		.timeline-slider:focus-visible {
			outline: 2px solid Highlight;
			outline-offset: 2px;
		}
	}

	/* Too short for one tick per issue: the played rail alone shows progress. */
	@container timeline (max-width: 9rem) {
		.timeline-tick {
			display: none;
		}
	}

	.forecast-options,
	.issued,
	.forecast-row {
		flex-wrap: wrap;
		font-size: var(--text-size-caption);
	}

	.forecast-options,
	.playback-options {
		justify-content: space-between;
	}

	.playback-options {
		flex-wrap: wrap;
	}

	.forecast-options .rail-select {
		width: auto;
	}

	.issue-play {
		min-width: 6.75rem;
		text-align: left;
		color: var(--color-accent);
		font-weight: 600;
		cursor: pointer;
	}

	.issue-play:disabled {
		cursor: default;
		color: var(--color-text-muted);
	}

	.issue-play:hover:not(:disabled) {
		text-decoration: underline;
	}

	.forecast-row {
		gap: var(--space-3);
	}

	.forecast-row .issue-date {
		min-width: 6rem;
	}

	.forecast-row .weekly {
		min-width: 8rem;
	}

	@container map-area (max-width: 40rem) {
		.playback-options {
			flex: 1 1 16rem;
		}
	}

	.forecast-row .timeline {
		flex-basis: 15rem;
	}

	@container map-area (min-width: 72rem) {
		.time-dock:not(.rainfall-player) {
			flex-direction: row;
			align-items: center;
			gap: var(--space-4);
		}

		.issue-row {
			flex: 1 1 auto;
		}

		.window-row {
			flex: none;
			padding-left: var(--space-4);
			border-left: 1px solid var(--color-border-subtle);
		}
	}

	@container map-area (max-width: 30rem) {
		.day-picker {
			flex-basis: 16rem;
		}
		.window-row .dock-label {
			display: none;
		}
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
		max-width: calc(100% - 8rem - var(--exit-space, 0rem));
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
		max-width: calc(100% - 9.5rem - var(--exit-space, 0rem));
	}

	@container map-area (max-width: 23rem) {
		.rainfall .map-legend,
		.rainfall .map-legend.rail-collapsed {
			left: 0.5rem;
			top: 3.25rem;
			max-width: calc(100% - 3.5rem);
		}
	}

	.map-legend.dark {
		border-color: rgba(255, 255, 255, 0.14);
		background: rgba(15, 20, 28, 0.82);
		box-shadow: 0 0.15rem 0.65rem rgba(0, 0, 0, 0.35);
		color: #eef2f6;
	}

	.loading-issue {
		order: 1;
		font-size: var(--text-size-caption);
	}

	.map-legend-row {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.35rem 0.6rem;
	}

	.map-legend-title {
		font-size: var(--text-size-caption);
		font-weight: 700;
		text-wrap: balance;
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
		font-size: var(--text-size-caption);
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

	.map-legend-note {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		padding-top: 0.3rem;
		border-top: 1px solid rgba(31, 43, 52, 0.1);
		font-size: var(--text-size-caption);
		font-weight: 700;
		line-height: 1.25;
	}

	.map-legend.dark .map-legend-note {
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
		flex: 1 0 auto;
		min-width: 2.75rem;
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

	.tt-period {
		font-size: var(--text-size-caption);
		font-weight: 600;
	}

	.tt-models {
		font-size: var(--text-size-caption);
		font-variant-numeric: tabular-nums;
		color: #46555c;
	}

	.tt-models > div {
		display: flex;
		justify-content: space-between;
		gap: 1rem;
	}

	.tt-models > div:first-child {
		color: #18252b;
		font-weight: 700;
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

	.legend-caption {
		font-size: var(--text-size-caption);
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
		font-size: var(--text-size-caption);
		line-height: 1.4;
		color: var(--color-text-muted);
	}

	.boundary-error {
		margin: 0.35rem 0 0;
		font-size: var(--text-size-caption);
		line-height: 1.4;
		color: var(--color-danger);
	}

	.swatch-item {
		display: flex;
		align-items: center;
		gap: 0.3rem;
		font-size: var(--text-size-caption);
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
		font-size: var(--text-size-caption);
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: var(--color-text);
	}
</style>
