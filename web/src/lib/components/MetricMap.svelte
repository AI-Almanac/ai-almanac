<script lang="ts">
	import { onMount, onDestroy, untrack } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import 'maplibre-gl/dist/maplibre-gl.css';
	import '#lib/maplibre-worker.js';
	import { type Job, type JobMetrics } from '#lib/api/index.js';
	import { coverageWords, mapCoverage, sameCoverage } from '#lib/benchmark-coverage.js';
	import { getCachedJobGrid, getCachedJobGridOptional } from '#lib/benchmarks.svelte.js';
	import { onsetComparison, type MapTarget } from '#lib/benchmark-comparison.js';
	import ComparisonWarning from './ComparisonWarning.svelte';
	import GridCellInspector from '#lib/components/GridCellInspector.svelte';
	import MetricMapControls from '#lib/components/metric-map/MetricMapControls.svelte';
	import MetricMapLegend from '#lib/components/metric-map/MetricMapLegend.svelte';
	import SwipeComparisonOverlay from '#lib/components/metric-map/SwipeComparisonOverlay.svelte';
	import { BASEMAP_STYLES, type BasemapStyleId } from '#lib/components/metric-map/constants.js';
	import { BoundaryLayers } from '#lib/components/metric-map/boundaries.svelte.js';
	import { CellInspector } from '#lib/components/metric-map/cellInspector.svelte.js';
	import { COMMON_BASEMAPS, mapCredit } from '#lib/basemaps.js';
	import { legendSpec, type MapImageText } from '#lib/components/metric-map/exportImage.js';
	import MapExportButton from '#lib/components/metric-map/MapExportButton.svelte';
	import { scoredBounds, type MapInitialView } from '#lib/components/metric-map/initialView.js';
	import {
		mapTitle,
		type MapExportContext,
		type MapTitle
	} from '#lib/components/metric-map/exportTitle.js';
	import {
		availableModelRuns as getAvailableModelRuns,
		CLIMATOLOGY_ONSET_METRIC,
		currentLensKey as getCurrentLensKey,
		currentLensKeys as getCurrentLensKeys,
		lensSelectionsEqual,
		normalizeLensSelection as getNormalizedLensSelection,
		selectedModelRun,
		selectedReferenceRun,
		swipeRuns as getSwipeRuns,
		type LensSelection
	} from '#lib/components/metric-map/lensSelection.js';
	import {
		allRawLayerKeys,
		buildClimatologyRun,
		buildDeltaLayerEntries,
		buildModelRuns,
		buildRawLayerEntries,
		computeRobustRanges,
		computeSharedRanges,
		fetchGridResults,
		indexGridResults
	} from '#lib/components/metric-map/layerPipeline.js';
	import { modelRunLabel } from '#lib/components/metric-map/mapUi.js';
	import { buildTooltipContent as formatTooltipContent } from '#lib/components/metric-map/tooltip.js';
	import type {
		LayerState,
		MetricDef,
		MetricWindowAvailability,
		MetricWindowAvailabilityByJob,
		RunDef,
		WindowDef
	} from '#lib/components/metric-map/types.js';

	type Props = {
		jobs: Job[]; // complete jobs in the selected run group
		jobMetrics?: JobMetrics[];
		forecastWindow: string;
		target?: MapTarget;
		onWindowChange?: (value: string) => void;
		metrics: MetricDef[];
		forecastWindows?: WindowDef[];
		metricWindowAvailability?: MetricWindowAvailability;
		metricWindowAvailabilityByJob?: MetricWindowAvailabilityByJob;
		/** Jobs that wrote climatology output; the baseline comes from the first of these. */
		climatologyJobIds?: string[];
		compact?: boolean;
		/** How the map opens; read once. Left out, the map opens as it always has. */
		initialView?: MapInitialView;
		/** Offers "Export map", and says what area and years the picture covers. */
		exportContext?: MapExportContext;
		/** Told the first time, and every time, the reader changes the view by hand. */
		onUserChange?: () => void;
		/** False while a host keeps the map out of sight; it re-measures itself on return. */
		shown?: boolean;
	};
	let {
		jobs,
		jobMetrics = [],
		target,
		onWindowChange,
		forecastWindow,
		metrics,
		forecastWindows,
		metricWindowAvailability,
		metricWindowAvailabilityByJob,
		climatologyJobIds,
		compact = false,
		initialView,
		exportContext,
		onUserChange,
		shown = true
	}: Props = $props();

	const opening: MapInitialView = untrack(() => initialView) ?? {};

	let mapRoot = $state<HTMLElement>();
	let mapContainer = $state<HTMLElement | null>(null);
	let map = $state<maplibregl.Map | null>(null);
	let mapReady = $state(false);
	let selectedBasemap = $state<BasemapStyleId>(opening.basemap ?? 'carto-dark');
	let appliedBasemap: BasemapStyleId = opening.basemap ?? 'carto-dark';

	let layers = $state<Record<string, LayerState>>({});
	let loading = $state<Set<string>>(new Set());
	let errors = $state<Record<string, string>>({});
	let selectionError = $state<string | null>(null);
	let visibleKeys = $state<Set<string>>(new Set());
	let opacities = $state<Record<string, number>>({});
	let activeRuns = $state<RunDef[]>([]);
	let hasClimatologyOnset = $state(false);
	let lens = $state<LensSelection>({
		viewMode: opening.viewMode ?? 'baseline',
		selectedMetric: opening.metric ?? '',
		selectedModelJobId: opening.modelJobId ?? '',
		selectedReferenceJobId: 'climatology',
		selectedWindow: '',
		selectedReferenceWindow: ''
	});
	let swipePosition = $state(50);
	let draggingSwipe = $state(false);
	let loadRequestId = 0;
	/** The reader has panned or zoomed, so the camera is theirs to keep. */
	let userMoved = false;

	function byHand<Args extends unknown[]>(action: (...args: Args) => void) {
		return (...args: Args) => {
			onUserChange?.();
			action(...args);
			if (lens.selectedWindow && lens.selectedWindow !== forecastWindow)
				onWindowChange?.(lens.selectedWindow);
		};
	}
	const boundaryRegion = $derived(jobs[0]?.region_id ?? jobs[0]?.params?.region);

	const boundaries = new BoundaryLayers(
		() => map,
		() => boundaryRegion
	);
	if (opening.boundaries) boundaries.visibleLevels = new Set(opening.boundaries);
	const cellInspector = new CellInspector();

	let panelCollapsed = $state(false);
	let fullscreen = $state(false);

	let tooltipVisible = $state(false);
	let tooltipX = $state(0);
	let tooltipY = $state(0);
	let tooltipContent = $state('');
	let gridCellHover = $state(false);

	// ---- Derived -----------------------------------------------------------------

	const jobIds = $derived(
		jobs
			.map((j) => j.id)
			.sort()
			.join(',')
	);

	const visibleLayers = $derived(
		[...visibleKeys].filter((k) => layers[k]).map((k) => ({ key: k, ...layers[k] }))
	);
	const anyLoading = $derived(loading.size > 0);
	const activeWindows = $derived(
		forecastWindows?.length ? forecastWindows : [{ value: forecastWindow, label: forecastWindow }]
	);
	const activeWindowKey = $derived(activeWindows.map((window) => window.value).join(','));
	const provenance = $derived(onsetComparison(jobs, jobMetrics));
	const effectiveMetrics = $derived(
		hasClimatologyOnset && !metrics.some((m) => m.value === CLIMATOLOGY_ONSET_METRIC)
			? [...metrics, { value: CLIMATOLOGY_ONSET_METRIC, label: 'Climatological Onset Day' }]
			: metrics
	);

	function metricLabel(metricValue: string) {
		return effectiveMetrics.find((m) => m.value === metricValue)?.label ?? metricValue;
	}

	function selectedBasemapStyle() {
		return BASEMAP_STYLES.find((style) => style.id === selectedBasemap) ?? BASEMAP_STYLES[0];
	}

	function windowLabelFor(value: string | undefined) {
		if (!value) return '';
		return activeWindows.find((window) => window.value === value)?.label ?? value;
	}

	function metricAvailabilityForJob(jobId: string): MetricWindowAvailability | undefined {
		return metricWindowAvailabilityByJob?.[jobId] ?? metricWindowAvailability;
	}

	function windowsForMetric(metric: string, jobId = lens.selectedModelJobId) {
		const availability = metricAvailabilityForJob(jobId);
		return activeWindows.filter(
			(window) => !availability || availability[metric]?.includes(window.value)
		);
	}

	function metricsForWindow(window: string, jobId = lens.selectedModelJobId) {
		const availability = metricAvailabilityForJob(jobId);
		return effectiveMetrics.filter(
			(metric) =>
				metric.value === CLIMATOLOGY_ONSET_METRIC ||
				!availability ||
				availability[metric.value]?.includes(window)
		);
	}

	function selectMetric(value: string) {
		lens.selectedMetric = value;
		if (value === CLIMATOLOGY_ONSET_METRIC) return;
		const availableWindows = windowsForMetric(value);
		if (
			availableWindows.length > 0 &&
			!availableWindows.some((window) => window.value === lens.selectedWindow)
		) {
			lens.selectedWindow = availableWindows[0].value;
		}
		if (
			availableWindows.length > 0 &&
			!availableWindows.some((window) => window.value === lens.selectedReferenceWindow)
		) {
			lens.selectedReferenceWindow = lens.selectedWindow;
		}
	}

	function selectWindow(value: string) {
		lens.selectedWindow = value;
		const availableMetrics = metricsForWindow(value);
		if (
			availableMetrics.length > 0 &&
			!availableMetrics.some((metric) => metric.value === lens.selectedMetric)
		) {
			lens.selectedMetric = availableMetrics[0].value;
		}
		const availableReferenceWindows = windowsForMetric(lens.selectedMetric);
		if (
			availableReferenceWindows.length > 0 &&
			!availableReferenceWindows.some((window) => window.value === lens.selectedReferenceWindow)
		) {
			lens.selectedReferenceWindow = lens.selectedWindow;
		}
	}

	$effect(() => {
		const focus = target;
		if (!focus) return;
		untrack(() => {
			lens.selectedModelJobId = focus.modelJobId;
			lens.viewMode = 'single';
			lens.selectedMetric = focus.metric;
			mapRoot?.scrollIntoView?.({ block: 'start' });
			onUserChange?.();
		});
	});
	$effect(() => {
		const requested = forecastWindow;
		if (requested)
			untrack(() => {
				if (lens.selectedWindow !== requested) selectWindow(requested);
			});
	});
	function selectReferenceWindow(value: string) {
		const availableWindows = windowsForMetric(lens.selectedMetric);
		lens.selectedReferenceWindow = availableWindows.some((window) => window.value === value)
			? value
			: (availableWindows[0]?.value ?? lens.selectedWindow);
	}

	function lensSelection(): LensSelection {
		return { ...lens };
	}

	function setLensSelection(selection: LensSelection) {
		lens = selection;
	}

	function normalizeLensSelection() {
		const current = lensSelection();
		const normalized = getNormalizedLensSelection(current, {
			activeRuns,
			activeWindows,
			forecastWindow,
			metrics: effectiveMetrics,
			metricWindowAvailability,
			metricWindowAvailabilityByJob
		});
		if (!lensSelectionsEqual(current, normalized)) setLensSelection(normalized);
		return normalized;
	}

	function availableModelRuns() {
		return getAvailableModelRuns(activeRuns);
	}

	function swipeRuns() {
		return getSwipeRuns(normalizeLensSelection(), activeRuns);
	}

	function hasLayer(key: string) {
		return key in layers;
	}

	function currentLensKey() {
		return getCurrentLensKey(normalizeLensSelection(), activeRuns, hasLayer);
	}

	function currentLensKeys() {
		return getCurrentLensKeys(normalizeLensSelection(), activeRuns, hasLayer);
	}

	function swipeLongitude() {
		if (!map || !mapContainer) return null;
		const x = (mapContainer.clientWidth * swipePosition) / 100;
		return map.unproject([x, mapContainer.clientHeight / 2]).lng;
	}

	function setSwipePositionFromClientX(clientX: number) {
		if (!mapContainer) return;
		const rect = mapContainer.getBoundingClientRect();
		const pct = ((clientX - rect.left) / rect.width) * 100;
		swipePosition = Math.min(95, Math.max(5, pct));
	}

	function startSwipeDrag(event: PointerEvent) {
		event.preventDefault();
		event.stopPropagation();
		draggingSwipe = true;
		setSwipePositionFromClientX(event.clientX);
	}

	function moveSwipeWithKeyboard(event: KeyboardEvent) {
		const step = event.shiftKey ? 10 : 2;
		if (event.key === 'ArrowLeft') {
			event.preventDefault();
			swipePosition = Math.max(5, swipePosition - step);
		} else if (event.key === 'ArrowRight') {
			event.preventDefault();
			swipePosition = Math.min(95, swipePosition + step);
		}
	}

	function updateSwipeFilters() {
		if (!map) return;
		const keys = currentLensKeys();
		for (const key of keys) {
			const state = layers[key];
			if (state && map.getLayer(state.layerId)) map.setFilter(state.layerId, ['all']);
		}
		if (lens.viewMode !== 'swipe' || keys.length !== 2) return;
		const splitLon = swipeLongitude();
		if (splitLon == null) return;
		const [leftKey, rightKey] = keys;
		const leftLayer = layers[leftKey]?.layerId;
		const rightLayer = layers[rightKey]?.layerId;
		if (leftLayer && map.getLayer(leftLayer))
			map.setFilter(leftLayer, ['<=', ['get', 'lon'], splitLon]);
		if (rightLayer && map.getLayer(rightLayer))
			map.setFilter(rightLayer, ['>', ['get', 'lon'], splitLon]);
	}

	function applyLensSelection(fit = false) {
		const keys = currentLensKeys();
		selectionError = keys.map((key) => errors[key]).find(Boolean) ?? null;
		const nextVisibleKeys = new Set(keys.filter((key) => layers[key]));
		for (const [layerKey, state] of Object.entries(layers)) {
			if (!map?.getLayer(state.layerId)) continue;
			map.setLayoutProperty(
				state.layerId,
				'visibility',
				nextVisibleKeys.has(layerKey) ? 'visible' : 'none'
			);
			if (nextVisibleKeys.has(layerKey)) {
				map.setPaintProperty(state.layerId, 'fill-opacity', opacities[layerKey] ?? 1);
			}
		}
		visibleKeys = nextVisibleKeys;
		updateSwipeFilters();
		const firstKey = keys.find((key) => layers[key]);
		if (fit && firstKey) fitToLayer(layers[firstKey]);
	}

	function buildTooltipContent(lat: number, lon: number): string {
		return formatTooltipContent({
			lat,
			lon,
			visibleKeys,
			layers,
			metricLabel,
			windowLabelFor
		});
	}

	// ---- Layer management --------------------------------------------------------

	function fitToLayer(state: LayerState) {
		if (opening.holdUserView && userMoved) return;
		const bounds = opening.fitToScoredCells
			? (scoredBounds(state.data) ?? state.bounds)
			: state.bounds;
		if (map && bounds) map.fitBounds(bounds, { padding: 28, duration: 300 });
	}

	// ---- Export ------------------------------------------------------------------

	/** The run the picture compares the model with; none when it shows plain values. */
	function comparedWith(selection: LensSelection) {
		if (selection.viewMode === 'swipe') return swipeRuns()?.right ?? null;
		if (!visibleLayers[0]?.isDelta) return null;
		return selection.viewMode === 'baseline'
			? activeRuns.find((run) => run.modelName === 'climatology')
			: selectedReferenceRun(selection, activeRuns);
	}

	function exportTitle(context: MapExportContext): MapTitle {
		const selection = normalizeLensSelection();
		const model = selectedModelRun(selection, activeRuns);
		const reference = comparedWith(selection);
		const coverageOf = (run: RunDef, window: string) =>
			mapCoverage(jobMetrics, run.jobId, run.modelName, window, selection.selectedMetric);
		const coverage = model && coverageOf(model, selection.selectedWindow);
		const different =
			reference &&
			!sameCoverage(
				coverage,
				coverageOf(
					reference,
					selection.viewMode === 'baseline'
						? selection.selectedWindow
						: selection.selectedReferenceWindow
				)
			);
		const delta = visibleLayers[0]?.isDelta ? visibleLayers[0].geojson.features.length : null;
		const area = different
			? delta == null
				? 'Coverage differs between layers'
				: `${context.area} · ${delta} shared ${delta === 1 ? 'cell' : 'cells'}`
			: coverage
				? coverageWords(coverage)
				: context.area;
		return mapTitle({
			metric: selection.selectedMetric,
			metricLabel: metricLabel(selection.selectedMetric),
			model: model ? modelRunLabel(model) : '',
			window: windowLabelFor(selection.selectedWindow),
			reference: reference ? modelRunLabel(reference) : null,
			area,
			years: context.years
		});
	}

	function exportText(context: MapExportContext): MapImageText {
		const shown = visibleLayers[0];
		return {
			...exportTitle(context),
			legend: shown ? legendSpec(shown, lens.selectedMetric) : null,
			credit: mapCredit(selectedBasemap, boundaries.visibleLayers.length > 0)
		};
	}

	function addLayerState(key: string, state: LayerState) {
		if (!map) return;
		removeMapLayer(state.layerId, state.sourceId);
		map.addSource(state.sourceId, {
			type: 'geojson',
			data: state.geojson as GeoJSON.GeoJSON
		});
		map.addLayer({
			id: state.layerId,
			type: 'fill',
			source: state.sourceId,
			layout: {
				visibility: visibleKeys.has(key) ? 'visible' : 'none'
			},
			paint: {
				'fill-color': ['get', 'color'],
				'fill-opacity': opacities[key] ?? 1,
				'fill-outline-color': 'rgba(255,255,255,0.3)'
			}
		});
		layers = { ...layers, [key]: state };
		if (visibleKeys.has(key)) {
			if (visibleKeys.size === 1) fitToLayer(state);
		}
	}

	function removeMapLayer(layerId: string, sourceId: string) {
		if (!map) return;
		if (map.getLayer(layerId)) map.removeLayer(layerId);
		if (map.getSource(sourceId)) map.removeSource(sourceId);
	}

	// ---- Full load (called when jobs or window changes) --------------------------

	async function loadAll() {
		if (!map || !mapReady) return;
		const requestId = ++loadRequestId;
		const previousVisibleKeys = new Set(visibleKeys);
		const previousOpacities = { ...opacities };

		for (const { layerId, sourceId } of Object.values(layers)) removeMapLayer(layerId, sourceId);
		boundaries.clearFromMap();
		layers = {};
		errors = {};
		selectionError = null;
		loading = new Set();

		if (jobs.length === 0 || metrics.length === 0) {
			activeRuns = [];
			hasClimatologyOnset = false;
			visibleKeys = new Set();
			opacities = {};
			return;
		}
		hasClimatologyOnset = false;

		const modelRuns = buildModelRuns(jobs);
		const climRun = buildClimatologyRun(
			jobs,
			(jobId) => !climatologyJobIds || climatologyJobIds.includes(jobId)
		);
		const fetchRuns = climRun ? [...modelRuns, climRun] : modelRuns;
		setLensSelection(
			getNormalizedLensSelection(lensSelection(), {
				activeRuns: fetchRuns,
				activeWindows,
				forecastWindow,
				metrics,
				metricWindowAvailability,
				metricWindowAvailabilityByJob
			})
		);

		const allKeys = allRawLayerKeys(
			fetchRuns,
			activeWindows,
			metrics,
			metricWindowAvailability,
			metricWindowAvailabilityByJob
		);
		visibleKeys = new Set([...previousVisibleKeys].filter((key) => allKeys.includes(key)));
		opacities = Object.fromEntries(allKeys.map((key) => [key, previousOpacities[key] ?? 1]));
		loading = new Set(allKeys);

		const results = await fetchGridResults(
			fetchRuns,
			activeWindows,
			metrics,
			metricWindowAvailability,
			metricWindowAvailabilityByJob,
			getCachedJobGrid
		);
		if (requestId !== loadRequestId) return;

		const { dataByRunMetric, hasClimatology } = indexGridResults(results);
		activeRuns = hasClimatology ? fetchRuns : modelRuns;

		const computeRanges = opening.robustColourRange ? computeRobustRanges : computeSharedRanges;
		const sharedRangeByMetric = computeRanges(
			activeRuns,
			activeWindows,
			metrics,
			dataByRunMetric,
			metricWindowAvailability,
			metricWindowAvailabilityByJob
		);
		const rawLayers = buildRawLayerEntries(results, sharedRangeByMetric);
		for (const { key, state } of rawLayers.entries) addLayerState(key, state);

		const deltaLayers = buildDeltaLayerEntries(
			modelRuns,
			activeRuns,
			activeWindows,
			metrics,
			dataByRunMetric,
			metricWindowAvailability,
			metricWindowAvailabilityByJob,
			opening.robustColourRange
		);
		for (const { key, state } of deltaLayers) {
			addLayerState(key, state);
			opacities = { ...opacities, [key]: previousOpacities[key] ?? 1 };
		}

		// Optional climatological onset DOY grid (emitted when climatology_onset_doy_*.nc exists).
		const climCandidateIds = climRun
			? [climRun.jobId, ...jobs.map((j) => j.id).filter((id) => id !== climRun.jobId)]
			: jobs.map((j) => j.id);
		for (const candidateId of climCandidateIds) {
			try {
				const doyGrid = await getCachedJobGridOptional(
					candidateId,
					'climatology',
					'climatology',
					CLIMATOLOGY_ONSET_METRIC
				);
				if (requestId !== loadRequestId) return;
				if (doyGrid) {
					hasClimatologyOnset = true;
					const doyEntries = buildRawLayerEntries(
						[
							{
								run: { jobId: candidateId, modelName: 'climatology', colorIndex: jobs.length },
								windowValue: 'climatology',
								metricValue: CLIMATOLOGY_ONSET_METRIC,
								data: doyGrid
							}
						],
						{}
					);
					for (const { key, state } of doyEntries.entries) {
						addLayerState(key, state);
						opacities = { ...opacities, [key]: previousOpacities[key] ?? 1 };
					}
					break;
				}
			} catch {
				// Optional grid; ignore missing/unreadable climatology onset files.
			}
		}

		errors = rawLayers.errors;
		loading = new Set();

		applyLensSelection(true);
		const firstVisibleKey = [...visibleKeys][0];
		if (firstVisibleKey) fitToLayer(layers[firstVisibleKey]);

		if (Object.values(layers).length > 0) {
			untrack(() => boundaries.reloadVisible());
		}
	}

	// ---- Map setup ---------------------------------------------------------------

	onMount(() => {
		if (!mapContainer) return;
		map = new maplibregl.Map({
			container: mapContainer,
			style: selectedBasemapStyle().url,
			center: [80, 20],
			zoom: 4,
			attributionControl: false
		});
		map.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
		map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');
		// Ready once the style is in, which is all the data layers need. `load` also
		// waits for every basemap tile in view and a settled frame, and in a workspace
		// run view it never fired, which left the map without data.
		map.once('style.load', () => {
			mapReady = true;
			const attrib = mapContainer?.querySelector<HTMLDetailsElement>('.maplibregl-ctrl-attrib');
			if (attrib) {
				attrib.classList.remove('maplibregl-compact-show');
				attrib.removeAttribute('open');
			}
		});
		map.on('move', () => {
			if (lens.viewMode === 'swipe') updateSwipeFilters();
		});
		// Only a gesture carries the event that caused it; fitting to data does not.
		map.on('movestart', (event) => {
			if (!('originalEvent' in event) || !event.originalEvent) return;
			userMoved = true;
			onUserChange?.();
		});

		const onPointerMove = (event: PointerEvent) => {
			if (!draggingSwipe) return;
			setSwipePositionFromClientX(event.clientX);
		};
		const onPointerUp = () => {
			draggingSwipe = false;
		};
		window.addEventListener('pointermove', onPointerMove);
		window.addEventListener('pointerup', onPointerUp);

		map.on('mousemove', (e) => {
			if (!map) {
				tooltipVisible = false;
				return;
			}
			const layerIds = [...visibleKeys]
				.map((key) => layers[key]?.layerId)
				.filter((id): id is string => Boolean(id && map?.getLayer(id)));
			const feature =
				layerIds.length > 0 ? map.queryRenderedFeatures(e.point, { layers: layerIds })[0] : null;
			const lat = feature?.properties?.lat;
			const lon = feature?.properties?.lon;
			if (typeof lat === 'number' && typeof lon === 'number') {
				tooltipContent = buildTooltipContent(lat, lon);
				tooltipX = e.point.x + 14;
				tooltipY = e.point.y - 10;
				tooltipVisible = true;
				gridCellHover = true;
			} else {
				tooltipVisible = false;
				gridCellHover = false;
			}
		});

		map.on('click', (e) => {
			if (!map) return;
			const layerIds = [...visibleKeys]
				.map((key) => layers[key]?.layerId)
				.filter((id): id is string => Boolean(id && map?.getLayer(id)));
			const feature =
				layerIds.length > 0 ? map.queryRenderedFeatures(e.point, { layers: layerIds })[0] : null;
			const lat = feature?.properties?.lat;
			const lon = feature?.properties?.lon;
			if (typeof lat !== 'number' || typeof lon !== 'number') return;
			cellInspector.open(lat, lon);
		});

		map.on('mouseout', () => {
			tooltipVisible = false;
			gridCellHover = false;
		});

		return () => {
			window.removeEventListener('pointermove', onPointerMove);
			window.removeEventListener('pointerup', onPointerUp);
		};
	});

	onDestroy(() => {
		if (map) {
			map.remove();
			map = null;
		}
		mapReady = false;
	});

	$effect(() => {
		// Only trigger on job set or window changes — do NOT read jobs/metrics directly
		// as that would re-run loadAll on every poll even when complete jobs are unchanged.
		if (jobIds && activeWindowKey && map && mapReady) untrack(loadAll);
	});

	$effect(() => {
		const style = selectedBasemapStyle();
		if (!map || !mapReady || style.id === appliedBasemap) return;
		appliedBasemap = style.id;
		map.once('style.load', () => {
			untrack(loadAll);
		});
		map.setStyle(style.url);
	});

	$effect(() => {
		lens.selectedMetric;
		lens.selectedModelJobId;
		lens.selectedReferenceJobId;
		lens.selectedWindow;
		lens.selectedReferenceWindow;
		lens.viewMode;
		swipePosition;
		if (map && mapReady && Object.keys(layers).length > 0) {
			untrack(() => applyLensSelection(false));
		}
	});

	$effect(() => {
		const cell = cellInspector.selected;
		const window = lens.selectedWindow;
		const activeJobIds = jobIds;
		if (cell && activeJobIds && window) {
			const jobsSnapshot = untrack(() => jobs);
			untrack(() => cellInspector.load(window, jobsSnapshot));
		}
	});

	$effect(() => {
		if (!shown) {
			fullscreen = false;
			return;
		}
		map?.resize();
		if (!fullscreen) return;
		function exitFullscreen(event: KeyboardEvent) {
			if (
				event.key !== 'Escape' ||
				event.defaultPrevented ||
				mapRoot?.classList.contains('obscured-by-lightbox')
			)
				return;
			if (cellInspector.selected) cellInspector.close();
			else fullscreen = false;
		}
		window.addEventListener('keydown', exitFullscreen);
		return () => window.removeEventListener('keydown', exitFullscreen);
	});
</script>

<div bind:this={mapRoot} class="map-root" class:fullscreen class:compact data-tour="metric-map">
	{#if provenance.mismatch}
		<ComparisonWarning comparison={provenance} />
	{:else if provenance.partialProvenance}
		<div class="map-provenance-warning" role="status">
			Some runs in this comparison predate onset definition tracking (known rule:
			{provenance.ruleLabel}) — verify that all runs used the same onset definition.
		</div>
	{:else if provenance.ruleLabel}
		<div class="map-provenance-bar">
			<span class="map-provenance-badge">Onset definition: {provenance.ruleLabel}</span>
		</div>
	{/if}
	<div class="map-stage" class:grid-cell-hover={gridCellHover}>
		{#if anyLoading}
			<div class="status-overlay">Loading…</div>
		{:else if selectionError}
			<div class="status-overlay" role="alert">Couldn't load this map: {selectionError}</div>
		{/if}

		<button
			class="fullscreen-btn"
			onclick={() => (fullscreen = !fullscreen)}
			aria-label={fullscreen ? 'Exit fullscreen' : 'Expand map'}
			title={fullscreen ? 'Exit fullscreen' : 'Expand map'}
		>
			<svg viewBox="0 0 16 16" aria-hidden="true">
				<path
					d={fullscreen
						? 'M2 6h4V2m4 0v4h4M2 10h4v4m4 0v-4h4'
						: 'M2 6V2h4m4 0h4v4M2 10v4h4m4 0h4v-4'}
				/>
			</svg>
		</button>

		{#if exportContext}
			{@const context = exportContext}
			<div class="export">
				<MapExportButton
					map={() => map}
					text={() => exportText(context)}
					disabled={anyLoading || visibleLayers.length === 0}
				/>
			</div>
		{/if}

		<div bind:this={mapContainer} class="map-instance"></div>

		{#if tooltipVisible}
			<div class="tooltip" style="left: {tooltipX}px; top: {tooltipY}px">
				{@html tooltipContent}
			</div>
		{/if}

		{#if lens.viewMode === 'swipe' && visibleLayers.length === 2}
			{@const currentSwipeRuns = swipeRuns()}
			<SwipeComparisonOverlay
				left={currentSwipeRuns?.left ?? null}
				right={currentSwipeRuns?.right ?? null}
				selectedWindow={lens.selectedWindow}
				selectedReferenceWindow={lens.selectedReferenceWindow}
				{swipePosition}
				{draggingSwipe}
				{windowLabelFor}
				onStartDrag={startSwipeDrag}
				onKeyboardMove={moveSwipeWithKeyboard}
			/>
		{/if}

		<div class="map-key">
			<MetricMapLegend {visibleLayers} viewMode={lens.viewMode} {metricLabel} {windowLabelFor} />

			{#if boundaries.visibleLayers.length > 0}
				<div class="boundary-attribution">
					Boundaries: geoBoundaries
					{#each boundaries.visibleLayers as boundaryLayer, i}
						{#if i === 0}({:else};
						{/if}{boundaryLayer.label}{#if i === boundaries.visibleLayers.length - 1}){/if}
					{/each}
				</div>
			{/if}
		</div>

		{#if cellInspector.selected}
			<GridCellInspector
				cell={cellInspector.selected}
				forecastWindow={lens.selectedWindow}
				{metrics}
				results={cellInspector.results}
				loading={cellInspector.loading}
				error={cellInspector.error}
				onclose={() => cellInspector.close()}
			/>
		{/if}
	</div>

	<MetricMapControls
		{panelCollapsed}
		metrics={effectiveMetrics}
		{activeWindows}
		{metricWindowAvailability}
		{metricWindowAvailabilityByJob}
		{activeRuns}
		availableModelRuns={availableModelRuns()}
		selectedMetric={lens.selectedMetric}
		selectedWindow={lens.selectedWindow}
		selectedModelJobId={lens.selectedModelJobId}
		selectedReferenceJobId={lens.selectedReferenceJobId}
		selectedReferenceWindow={lens.selectedReferenceWindow}
		{selectedBasemap}
		basemapChoices={opening.shortBasemapList ? COMMON_BASEMAPS : undefined}
		boundaryLabels={opening.boundaryLabels}
		viewMode={lens.viewMode}
		visibleBoundaryLevels={boundaries.visibleLevels}
		boundaryLoading={boundaries.loading}
		boundaryErrors={boundaries.errors}
		onTogglePanel={() => (panelCollapsed = !panelCollapsed)}
		onSelectMetric={byHand(selectMetric)}
		onSelectWindow={byHand(selectWindow)}
		onSelectModel={byHand((value) => (lens.selectedModelJobId = value))}
		onSelectViewMode={byHand((value) => {
			lens.viewMode = value;
			if (value === 'baseline') lens.selectedReferenceJobId = 'climatology';
		})}
		onSelectReferenceJob={byHand((value) => (lens.selectedReferenceJobId = value))}
		onSelectReferenceWindow={byHand(selectReferenceWindow)}
		onSelectBasemap={byHand((value) => (selectedBasemap = value))}
		onToggleBoundary={byHand((level) => boundaries.toggle(level))}
	/>
</div>

<style>
	/* ---- Map root ---- */
	.map-root {
		scroll-margin-top: calc(var(--nav-height, 0rem) + 1rem);
		position: relative;
		display: flex;
		flex-direction: column;
		width: 100%;
		border: 1px solid #d8d0c2;
		border-radius: 0.5rem;
		overflow: hidden;
		background: rgba(255, 253, 248, 0.98);
		box-shadow: 0 0.45rem 1.6rem rgba(43, 36, 24, 0.08);
		transition:
			height 0.3s ease,
			border-radius 0.3s ease;
	}

	.map-root.fullscreen {
		position: fixed;
		inset: 0;
		height: 100dvh;
		width: 100dvw;
		border-radius: 0;
		z-index: 900;
		border: none;
	}

	.map-root.fullscreen .map-instance {
		height: 100%;
	}

	.map-root.compact .map-stage {
		height: clamp(18rem, 45vh, 27rem);
	}

	.map-stage {
		container-type: inline-size;
		position: relative;
		order: 1;
		flex: none;
		height: clamp(22rem, 60vh, 37.5rem);
		overflow: hidden;
		background: #101418;
	}

	.map-root.fullscreen .map-stage {
		flex: 1;
		height: auto;
		min-height: 0;
	}

	:global(.map-root.fullscreen.obscured-by-lightbox) {
		z-index: 1;
	}

	.map-instance {
		width: 100%;
		height: 100%;
		background: #101418;
	}
	.map-instance :global(.maplibregl-canvas-container),
	.map-instance :global(.maplibregl-canvas) {
		width: 100% !important;
		height: 100% !important;
	}
	.map-instance :global(.maplibregl-canvas) {
		border-radius: 0;
	}
	.map-stage.grid-cell-hover :global(.maplibregl-canvas-container),
	.map-stage.grid-cell-hover :global(.maplibregl-canvas) {
		cursor: crosshair !important;
	}
	.map-instance :global(.maplibregl-ctrl button) {
		background-color: rgba(255, 255, 255, 0.85);
		color: #333;
		border-radius: 0.25rem;
	}
	.map-instance :global(.maplibregl-ctrl-bottom-right) {
		bottom: 0.5rem;
		right: 0.5rem;
	}

	/* ---- Status overlay ---- */
	.status-overlay {
		position: absolute;
		top: 1rem;
		left: 50%;
		transform: translateX(-50%);
		z-index: 20;
		padding: 0.4rem 1rem;
		border-radius: 2rem;
		font-size: 0.78rem;
		font-weight: 600;
		pointer-events: none;
		white-space: nowrap;
		background: var(--color-accent);
		color: var(--color-bg);
	}

	/* ---- Fullscreen button ---- */
	.fullscreen-btn {
		position: absolute;
		bottom: 1.5rem;
		left: 0.75rem;
		z-index: 20;
		width: 2rem;
		height: 2rem;
		background: rgba(255, 255, 255, 0.9);
		border: 1px solid #ccc;
		border-radius: 0.3rem;
		box-shadow: 0 1px 4px rgba(0, 0, 0, 0.15);
		cursor: pointer;
		font-size: 0.9rem;
		display: flex;
		align-items: center;
		justify-content: center;
		color: #444;
		transition: background-color 0.1s;
	}
	.fullscreen-btn svg {
		width: 1rem;
		height: 1rem;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.5;
		stroke-linejoin: round;
	}
	.fullscreen-btn:hover {
		background: white;
		color: #111;
	}

	/* ---- Export ---- */
	.export {
		position: absolute;
		top: 0.75rem;
		right: 0.75rem;
		z-index: 20;
		max-width: 60%;
	}
	/* Over the map tiles, so on a near-opaque light card whatever the basemap. */
	.export :global(button),
	.export :global([role='alert']) {
		background: rgba(255, 255, 255, 0.95);
		box-shadow: 0 1px 4px rgba(0, 0, 0, 0.15);
		color: #333;
	}
	.export :global([role='alert']) {
		padding: 0.3rem 0.5rem;
		border-radius: 0.3rem;
		color: var(--color-danger);
	}
	:global(body.figure-lightbox-open .map-root) .export,
	:global(.map-root.fullscreen.obscured-by-lightbox) .export {
		display: none;
	}

	/* ---- Tooltip ---- */
	.tooltip {
		position: absolute;
		z-index: 30;
		background: rgba(255, 255, 255, 0.95);
		backdrop-filter: blur(6px);
		border: 1px solid rgba(31, 43, 52, 0.14);
		border-radius: 0.4rem;
		padding: 0.4rem 0.6rem;
		font-size: 0.75rem;
		font-family: var(--font-body);
		color: #1f2b34;
		box-shadow: 0 2px 8px rgba(3, 14, 25, 0.18);
		pointer-events: none;
		line-height: 1.5;
		min-width: 10rem;
	}

	.tooltip :global(.tt-group) {
		margin-top: 0.35rem;
		display: flex;
		flex-direction: column;
		gap: 0.1rem;
	}

	.tooltip :global(.tt-model) {
		display: block;
		font-size: 0.65rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.07em;
		color: #627174;
		margin-bottom: 0.1rem;
	}

	.tooltip :global(.tt-metric) {
		display: block;
		font-size: 0.73rem;
		color: #1f2b34;
		font-family: var(--font-mono);
	}

	.tooltip :global(.tt-delta) {
		font-size: 0.68rem;
		color: #627174;
	}

	:global(body.figure-lightbox-open .map-root) .boundary-attribution,
	:global(body.figure-lightbox-open .map-root) .fullscreen-btn,
	:global(body.figure-lightbox-open .map-root) .status-overlay,
	:global(body.figure-lightbox-open .map-root) .tooltip,
	:global(.map-root.fullscreen.obscured-by-lightbox) .boundary-attribution,
	:global(.map-root.fullscreen.obscured-by-lightbox) .fullscreen-btn,
	:global(.map-root.fullscreen.obscured-by-lightbox) .status-overlay,
	:global(.map-root.fullscreen.obscured-by-lightbox) .tooltip {
		display: none;
	}

	.map-key {
		position: absolute;
		inset: auto 3rem 0.4rem;
		z-index: 20;
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: var(--space-1);
		pointer-events: none;
	}
	.map-stage:has(:global(.maplibregl-ctrl-attrib[open])) .map-key {
		bottom: 3.75rem;
	}
	.boundary-attribution {
		max-width: 100%;
		text-align: center;
		text-wrap: balance;
		padding: 0.18rem 0.4rem;
		border-radius: 0.25rem;
		background: rgba(255, 255, 255, 0.86);
		color: #555;
		font-size: 0.58rem;
		line-height: 1.25;
		box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08);
	}

	.map-provenance-bar {
		display: flex;
		align-items: center;
		padding: 0.35rem 0.7rem;
		border-bottom: 1px solid var(--color-border-subtle);
		background: var(--color-surface-muted);
	}

	.map-provenance-badge {
		display: inline-flex;
		align-items: center;
		padding: 0.14rem 0.5rem;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font-size: 0.7rem;
		font-weight: 600;
	}

	.map-provenance-warning {
		padding: 0.5rem 0.75rem;
		border-bottom: 1px solid rgba(180, 83, 9, 0.35);
		background: rgba(217, 119, 6, 0.12);
		color: #92400e;
		font-size: 0.78rem;
		font-weight: 600;
		line-height: 1.35;
	}
</style>
