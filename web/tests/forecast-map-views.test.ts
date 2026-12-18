// @vitest-environment jsdom
/**
 * ForecastMap's view choices: which toggles a forecast offers, and that
 * each (model, resolution) payload is fetched once, only when first chosen.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ForecastMap from '../src/lib/components/ForecastMap.svelte';
import * as fieldStore from '../src/lib/map-fields/fieldStore';
import { BoundaryLayers } from '../src/lib/components/metric-map/boundaries.svelte';
import type { Map as MapLibreMap } from 'maplibre-gl';
import type { BlendForecastData, BlendForecastView } from '../src/lib/api';

// The single map stays unloaded in jsdom. Comparison maps expose one rendered cell.
const comparisonMaps = vi.hoisted(() => [] as { click: () => void; remove: () => void }[]);
vi.mock('maplibre-gl', () => ({
	Map: class {
		addControl = vi.fn();
		off = vi.fn();
		canvas = document.createElement('canvas');
		touchZoomRotate = { disableRotation: vi.fn() };
		getCanvas = () => this.canvas;
		getContainer = () => this.container;
		getCenter = () => ({ lng: 39, lat: 9 });
		getLayer = (id: string) => id === 'onset';
		getSource = () => undefined;
		project = () => ({ x: 0, y: 0 });
		queryRenderedFeatures = () => [{ properties: { idx: 0 } }];
		addLayer = vi.fn();
		addSource = vi.fn();
		removeLayer = vi.fn();
		removeSource = vi.fn();
		setFeatureState = vi.fn();
		setMinZoom = vi.fn();
		setVerticalFieldOfView = vi.fn();
		cameraForBounds = vi.fn();
		jumpTo = vi.fn();
		click = () => {};
		container: HTMLElement;
		constructor({ container }: { container: HTMLElement }) {
			this.container = container;
			if (container.classList.contains('map')) comparisonMaps.push(this);
		}
		on = (type: string, handler: (e: unknown) => void) => {
			if (type === 'click') this.click = () => handler({ lngLat: { lng: 39, lat: 9 } });
		};
		once = (type: string, handler: () => void) => {
			if (type === 'load' && this.container.classList.contains('map')) handler();
		};
		remove = vi.fn();
		resize = vi.fn();
	},
	NavigationControl: class {},
	AttributionControl: class {},
	LngLatBounds: class {},
	setWorkerUrl: () => {}
}));
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}));
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: '' }));

const api = vi.hoisted(() => ({
	getBlendForecast: vi.fn(),
	getRegionBoundary: vi.fn(),
	getRainfallMapSources: vi.fn(async (): Promise<unknown[]> => [])
}));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, ...api };
});

const ALL_VIEWS: BlendForecastView[] = [
	{ model: 'weekly_model', resolution: 'weekly' },
	{ model: 'daily_model', resolution: 'weekly' },
	{ model: 'daily_model', resolution: 'daily' }
];

function payload(view: BlendForecastView, availableViews: BlendForecastView[]): BlendForecastData {
	const bins = view.resolution === 'daily' ? 29 : 5;
	return {
		issue_dates: ['2025-06-01'],
		points: [{ id: '9.0_39.0', lat: 9, lon: 39, probs: [Array(bins).fill(1 / bins)] }],
		onset_threshold: 20,
		region_id: null,
		region_name: null,
		onset_definition: null,
		available_views: availableViews
	};
}

function serve(availableViews: BlendForecastView[]) {
	api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) =>
		payload(view, availableViews)
	);
}

async function pickIssue(date: string) {
	const picker = screen.getByRole('combobox', { name: 'Forecast issued' });
	await fireEvent.change(picker, { target: { value: date } });
}

function requestedViews(): BlendForecastView[] {
	return api.getBlendForecast.mock.calls.map(([, view]) => view);
}

beforeEach(() => {
	api.getBlendForecast.mockReset();
	api.getRainfallMapSources.mockReset();
	api.getRainfallMapSources.mockResolvedValue([]);
});

it('shares one boundary request between the map and comparison and keeps districts separate', async () => {
	const shape = { type: 'FeatureCollection', features: [] };
	api.getRegionBoundary.mockResolvedValue({ metadata: { boundaryName: 'India' }, geojson: shape });
	const map = {
		addSource: vi.fn(),
		addLayer: vi.fn(),
		getLayer: () => null,
		getSource: () => null
	};
	const layers = new BoundaryLayers(
		() => map as unknown as MapLibreMap,
		() => 'india'
	);
	layers.toggle('adm1');
	const area = await layers.boundary('india', 'adm1');
	expect(area.geojson).toBe(shape);
	await waitFor(() => {
		expect(layers.errors.adm1).toBe('');
		expect(map.addSource).toHaveBeenCalledWith(expect.any(String), {
			type: 'geojson',
			data: shape
		});
	});
	await layers.boundary('india', 'adm2');
	await layers.boundary('india', 'adm1');
	expect(api.getRegionBoundary.mock.calls).toEqual([
		['india', 'adm1'],
		['india', 'adm2']
	]);
});

describe('ForecastMap views', () => {
	it('loads the daily view only when chosen, and only once', async () => {
		serve(ALL_VIEWS);
		render(ForecastMap, { jobId: 'job-1' });
		await screen.findByText('By day');
		expect(requestedViews()).toEqual([ALL_VIEWS[0]]);

		await fireEvent.click(screen.getByText('By day'));
		// Day 1 is the day after the forecast was issued.
		expect((await screen.findByLabelText('Forecast day')).getAttribute('aria-valuetext')).toBe(
			'Jun 2 · Init +1 day'
		);
		await fireEvent.click(screen.getByText('By week'));
		await fireEvent.click(screen.getByText('By day'));

		expect(requestedViews()).toEqual([ALL_VIEWS[0], ALL_VIEWS[2]]);
		// The blend choice belongs to the weekly view; days come from one blend only.
		expect(screen.queryByText('Day-level blend')).toBeNull();
	});

	it('retries a view that failed once it is chosen again', async () => {
		let failDaily = true;
		api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) => {
			if (view.resolution === 'daily' && failDaily) throw new Error('Daily forecast unavailable');
			return payload(view, ALL_VIEWS);
		});
		render(ForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByText('By day'));
		await screen.findByText('Daily forecast unavailable');
		// A failure is not retried on its own.
		expect(requestedViews()).toEqual([ALL_VIEWS[0], ALL_VIEWS[2]]);

		failDaily = false;
		await fireEvent.click(screen.getByText('By week'));
		await fireEvent.click(screen.getByText('By day'));

		expect((await screen.findByLabelText('Forecast day')).getAttribute('aria-valuetext')).toBe(
			'Jun 2 · Init +1 day'
		);
		expect(screen.queryByText('Daily forecast unavailable')).toBeNull();
		expect(requestedViews()).toEqual([ALL_VIEWS[0], ALL_VIEWS[2], ALL_VIEWS[2]]);
	});

	it('switches the weekly view to the day-level blend', async () => {
		serve(ALL_VIEWS);
		render(ForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByText('Day-level blend'));

		await waitFor(() => expect(requestedViews()).toEqual([ALL_VIEWS[0], ALL_VIEWS[1]]));
	});
});

describe('ForecastMap control rail header', () => {
	function serveRegion(dailyView: () => Promise<BlendForecastData>) {
		api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) =>
			view.resolution === 'daily'
				? dailyView()
				: { ...payload(view, ALL_VIEWS), region_name: 'Southern Ethiopia' }
		);
	}

	it('names the region and how recent its data is', async () => {
		serveRegion(async () => payload(ALL_VIEWS[2], ALL_VIEWS));
		render(ForecastMap, { jobId: 'job-1' });

		expect(await screen.findByText('Southern Ethiopia')).toBeTruthy();
		expect(screen.getByText(/^Data through /)).toBeTruthy();
	});

	it('keeps the region and single issue date in place while another view loads', async () => {
		serveRegion(() => new Promise(() => {}));
		render(ForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByText('By day'));

		expect(screen.getByText('Southern Ethiopia')).toBeTruthy();
		expect(screen.getByText('Jun 1, 2025')).toBeTruthy();
		expect(screen.queryByRole('combobox', { name: 'Forecast issued' })).toBeNull();
	});

	it('steps between issue dates while another view loads', async () => {
		api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) =>
			view.resolution === 'daily'
				? new Promise(() => {})
				: { ...payload(view, ALL_VIEWS), issue_dates: ['2025-05-01', '2025-06-01'] }
		);
		render(ForecastMap, { jobId: 'job-1' });
		await fireEvent.click(await screen.findByText('By day'));

		await fireEvent.click(screen.getByRole('button', { name: 'Previous issue date' }));

		const issued = screen.getByRole('combobox', { name: 'Forecast issued' }) as HTMLSelectElement;
		expect(issued.value).toBe('2025-05-01');
	});
});

describe('ForecastMap shift view', () => {
	it('enables Shift vs prev when multiple issue dates exist, disables it on the first date, and shows diverging legend', async () => {
		api.getBlendForecast.mockResolvedValue({
			issue_dates: ['2025-06-08', '2025-06-01'],
			points: [
				{
					id: '9.0_39.0',
					lat: 9,
					lon: 39,
					// Jun 1 Week 2 (Jun 9–15) = 0.20; Jun 8 Week 1 (Jun 9–15) = 0.45 -> delta = +0.25.
					probs: [
						[0.45, 0.2, 0.15, 0.1, 0.1],
						[0.1, 0.2, 0.2, 0.2, 0.3]
					]
				}
			],
			onset_threshold: 20,
			region_id: null,
			region_name: null,
			onset_definition: null,
			available_views: [ALL_VIEWS[0]]
		});
		render(ForecastMap, { jobId: 'job-1' });

		const legend = await screen.findByRole('region', { name: 'Map legend' });
		const shiftBtn = screen.getByRole('button', {
			name: 'Shift vs prev'
		}) as HTMLButtonElement;
		expect(shiftBtn.disabled).toBe(false);

		await fireEvent.click(shiftBtn);
		expect(within(legend).getByText('Shift in Jun 9–15 · Week 1 vs Jun 1')).toBeTruthy();
		expect(within(legend).getByText('-25%')).toBeTruthy();
		expect(within(legend).getByText('0%')).toBeTruthy();
		expect(within(legend).getByText('+25%')).toBeTruthy();

		// Onset window picker remains visible in change mode; Week 4 is new to the 4-week horizon.
		await fireEvent.click(screen.getByRole('button', { name: 'Jun 30–Jul 6 · Week 4' }));
		expect(within(legend).getByText('New to 4-week horizon')).toBeTruthy();

		// Selecting the earliest issue date disables Shift vs prev and falls back to window legend.
		await pickIssue('2025-06-01');
		expect(shiftBtn.disabled).toBe(true);
		expect(within(legend).getByText('Probability · Jun 23–29 · Week 4')).toBeTruthy();
	});
});

describe('ForecastMap layers', () => {
	const ONSET_SWITCH = /Show Chance of/;
	const fuxi = {
		model_id: 'FuXi',
		url: '/jobs/job-1/maps/v1/raw/FuXi',
		variables: ['tp', 'tp_week']
	};

	function layerSwitches() {
		const list = screen.getByRole('list', { name: 'Map layers' });
		return within(list).getAllByRole('switch') as HTMLInputElement[];
	}

	it('lists only the onset chances for a forecast that kept no fields to draw', async () => {
		serve([ALL_VIEWS[0]]);
		render(ForecastMap, { jobId: 'job-1' });

		await screen.findByRole('button', { name: 'Jun 2–8 · Week 1' });
		await waitFor(() => expect(api.getRainfallMapSources).toHaveBeenCalledWith('job-1'));
		const names = layerSwitches().map((s) => s.getAttribute('aria-label'));
		expect(names).toEqual(['Show Chance of rainy season onset']);
	});

	it('lists the forecast rainfall, off until switched on', async () => {
		api.getRainfallMapSources.mockResolvedValue([fuxi]);
		serve([ALL_VIEWS[0]]);
		render(ForecastMap, { jobId: 'job-1' });

		const rainfall = await screen.findByRole('switch', { name: 'Show 7-day accumulated rainfall' });
		expect((rainfall as HTMLInputElement).checked).toBe(false);
		expect(screen.getByRole('switch', { name: ONSET_SWITCH })).toHaveProperty('checked', true);
	});

	it('can return to onset windows when the only rainfall model fails to load', async () => {
		serve([ALL_VIEWS[0]]);
		api.getRainfallMapSources.mockResolvedValue([fuxi]);
		const open = vi.spyOn(fieldStore, 'openFieldStore').mockRejectedValue(new Error('offline'));
		try {
			render(ForecastMap, { jobId: 'job-1' });
			await fireEvent.click(await screen.findByRole('button', { name: 'Compare' }));
			const panel = within(screen.getByRole('region', { name: 'Forecast comparison' }));
			await fireEvent.click(await panel.findByRole('button', { name: 'Rainfall' }));
			await panel.findByText('The 7-day accumulated rainfall could not be loaded.');
			await fireEvent.click(screen.getByRole('button', { name: 'By day' }));
			await panel.findByText('The 24-hour accumulated rainfall could not be loaded.');
			await fireEvent.click(panel.getByRole('button', { name: 'Onset windows' }));
			expect(panel.getByRole('group', { name: 'Comparison maps' })).toBeTruthy();
			expect(requestedViews()).toEqual([ALL_VIEWS[0]]);
			await fireEvent.click(panel.getByRole('button', { name: 'Back to single map' }));
			expect(layerSwitches().map((layer) => layer.checked)).toEqual([true, false]);
		} finally {
			open.mockRestore();
		}
	});

	it('keeps the window picker for the rainfall when the onset chances are hidden', async () => {
		api.getRainfallMapSources.mockResolvedValue([fuxi]);
		serve([ALL_VIEWS[0]]);
		render(ForecastMap, { jobId: 'job-1' });

		await fireEvent.click(
			await screen.findByRole('switch', { name: 'Show 7-day accumulated rainfall' })
		);
		await fireEvent.click(screen.getByRole('switch', { name: ONSET_SWITCH }));

		expect(screen.getByRole('button', { name: 'Jun 9–15 · Week 2' })).toBeTruthy();
		const legend = screen.queryByRole('region', { name: 'Map legend' });
		expect(legend && within(legend).queryByText('Probability · Jun 2–8 · Week 1')).toBeFalsy();
	});

	it('drops the window picker when nothing shown draws a window', async () => {
		serve([ALL_VIEWS[0]]);
		render(ForecastMap, { jobId: 'job-1' });

		await screen.findByRole('button', { name: 'Jun 9–15 · Week 2' });
		await fireEvent.click(screen.getByRole('button', { name: 'Play the onset windows' }));
		await fireEvent.click(screen.getByText('Expected onset'));
		expect(screen.queryByRole('button', { name: 'Jun 9–15 · Week 2' })).toBeNull();
		await fireEvent.click(screen.getByText('By window'));
		expect(screen.getByRole('button', { name: 'Play the onset windows' })).toBeTruthy();
	});
});

it('returns the live forecast to the workspace when the fullscreen dialog closes', async () => {
	serve(ALL_VIEWS);
	const { container } = render(ForecastMap, { jobId: 'job-1' });
	const expand = await screen.findByRole('button', { name: 'View full screen' });
	const dialog = container.querySelector('dialog')!;
	// jsdom does not implement the native dialog methods.
	dialog.showModal = () => dialog.setAttribute('open', '');
	dialog.close = () => {
		dialog.removeAttribute('open');
		dialog.dispatchEvent(new Event('close'));
	};
	await fireEvent.click(expand);
	expect(screen.getByRole('dialog', { name: 'Forecast map' }).contains(expand)).toBe(true);
	await fireEvent.click(screen.getByRole('button', { name: 'Exit full screen' }));
	expect(screen.queryByRole('dialog')).toBeNull();
	expect(screen.getByRole('button', { name: 'View full screen' })).toBe(expand);
	expect(document.activeElement).toBe(expand);
});

it('lists recent issues first and remembers day and week ranges across issues and views', async () => {
	api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) => {
		const result = payload(view, ALL_VIEWS);
		result.issue_dates = ['2025-05-29', '2025-06-01', '2025-05-31', '2025-05-30'];
		for (const point of result.points) point.probs = result.issue_dates.map(() => point.probs[0]);
		return result;
	});
	render(ForecastMap, { jobId: 'job-1' });
	const click = async (name: string) =>
		fireEvent.click(await screen.findByRole('button', { name }));
	const issued = (await screen.findByRole('combobox', {
		name: 'Forecast issued'
	})) as HTMLSelectElement;
	expect(issued.value).toBe('2025-06-01');
	expect(Array.from(issued.options, (option) => option.value)).toEqual([
		'2025-06-01',
		'2025-05-31',
		'2025-05-30',
		'2025-05-29'
	]);
	vi.useFakeTimers();
	try {
		await fireEvent.click(screen.getByRole('button', { name: 'Play issue dates' }));
		for (const date of ['2025-05-29', '2025-05-30', '2025-05-31', '2025-06-01']) {
			await vi.advanceTimersByTimeAsync(1520);
			expect(issued.value).toBe(date);
		}
	} finally {
		vi.useRealTimers();
	}
	expect(screen.queryByRole('slider', { name: /issued/i })).toBeNull();
	expect(screen.queryByRole('button', { name: /^Loop/ })).toBeNull();
	await click('Previous issue date');
	expect(issued.value).toBe('2025-05-31');
	await click('Next issue date');
	expect(issued.value).toBe('2025-06-01');
	const end = screen.getByLabelText('Forecast week loop end');
	expect(end.getAttribute('aria-valuetext')).toBe('Later');
	await fireEvent.keyDown(end, { key: 'Home' });
	await click('By day');
	expect(screen.getByLabelText('Forecast day loop end').getAttribute('aria-valuetext')).toBe(
		'Later'
	);
	await fireEvent.keyDown(screen.getByLabelText('Forecast day loop end'), { key: 'Home' });
	await click('Compare');
	await pickIssue('2025-05-30');
	expect(screen.getByLabelText('Forecast day loop end').getAttribute('aria-valuetext')).toBe(
		'Jun 1'
	);
	await click('By week');
	expect(screen.getByLabelText('Forecast week loop end').getAttribute('aria-valuetext')).toBe(
		'Jun 7–13'
	);
	await click('Back to single map');
	expect(issued.value).toBe('2025-05-30');
	expect(screen.getByText('May 31 – Jun 13')).toBeTruthy();
	await click('Reset to full rollout');
	expect(document.activeElement).toBe(screen.getByLabelText('Forecast week'));
	expect(screen.getByLabelText('Forecast week loop end').getAttribute('aria-valuetext')).toBe(
		'Later'
	);
});

it('includes the final onset window before repeating the full rollout by default', async () => {
	serve(ALL_VIEWS);
	render(ForecastMap, { jobId: 'job-1' });
	const week = (await screen.findByLabelText('Forecast week')) as HTMLInputElement;
	expect(week.value).toBe('0');
	vi.useFakeTimers();
	try {
		await fireEvent.click(screen.getByRole('button', { name: 'Play the onset windows' }));
		await vi.advanceTimersByTimeAsync(6100);
		expect(week.getAttribute('aria-valuetext')).toContain('After 4 weeks');
		await vi.advanceTimersByTimeAsync(1350);
		expect(week.getAttribute('aria-valuetext')).toContain('After 4 weeks');
		await vi.advanceTimersByTimeAsync(100);
		expect(week.value).toBe('0');
		await fireEvent.click(screen.getByRole('button', { name: 'Pause the onset windows' }));
	} finally {
		vi.useRealTimers();
	}
});

it('uses the same pace for daily comparisons and issue dates, including live speed changes', async () => {
	api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) => {
		const result = payload(view, ALL_VIEWS);
		result.issue_dates = ['2025-05-31', '2025-06-01'];
		for (const point of result.points) point.probs.push(point.probs[0]);
		return result;
	});
	render(ForecastMap, { jobId: 'job-1' });
	const speed = (await screen.findByLabelText('Playback interval')) as HTMLSelectElement;
	expect(speed.value).toBe('1.5');
	await fireEvent.click(await screen.findByRole('button', { name: 'Compare' }));
	await fireEvent.click(screen.getByRole('button', { name: 'By day' }));
	const day = (await screen.findByLabelText('Forecast day')) as HTMLInputElement;
	const issued = screen.getByLabelText('Forecast issued') as HTMLSelectElement;
	vi.useFakeTimers();
	try {
		await fireEvent.click(screen.getByRole('button', { name: 'Play the onset windows' }));
		await vi.advanceTimersByTimeAsync(1450);
		expect(day.value).toBe('0');
		await vi.advanceTimersByTimeAsync(100);
		expect(day.value).toBe('1');
		await fireEvent.change(speed, { target: { value: '0.5' } });
		await vi.advanceTimersByTimeAsync(500);
		expect(day.value).toBe('2');
		await fireEvent.click(screen.getByRole('button', { name: 'Play issue dates' }));
		await vi.advanceTimersByTimeAsync(550);
		expect(issued.value).toBe('2025-05-31');
		expect(day.value).toBe('2');
		await vi.advanceTimersByTimeAsync(500);
		expect(issued.value).toBe('2025-06-01');
		await fireEvent.click(screen.getByRole('button', { name: 'Back to single map' }));
		expect(speed.value).toBe('0.5');
	} finally {
		vi.useRealTimers();
	}
});

it('pauses a comparison kept behind another product and leaves Escape to the active product', async () => {
	serve(ALL_VIEWS);
	const { rerender } = render(ForecastMap, { jobId: 'job-1', onStage: true });
	await fireEvent.click(await screen.findByRole('button', { name: 'Compare' }));
	const panel = within(screen.getByRole('region', { name: 'Forecast comparison' }));
	await fireEvent.click(await panel.findByRole('button', { name: 'Enlarge comparison map' }));
	await fireEvent.click(screen.getByRole('button', { name: 'Play the onset windows' }));
	expect(screen.getByRole('button', { name: 'Pause the onset windows' })).toBeTruthy();
	await rerender({ jobId: 'job-1', onStage: false });
	await fireEvent.keyDown(window, { key: 'Escape' });
	await rerender({ jobId: 'job-1', onStage: true });
	expect(screen.getByRole('button', { name: 'Play the onset windows' })).toBeTruthy();
	expect(panel.getByRole('button', { name: 'Restore grid' })).toBeTruthy();
	await fireEvent.keyDown(window, { key: 'Escape' });
	expect(panel.getByRole('button', { name: 'Enlarge comparison map' })).toBeTruthy();
});

it('compares both blends and historical chances on one scale, then returns to the original map', async () => {
	api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) => {
		const result = payload(view, ALL_VIEWS);
		if (view.model === 'weekly_model')
			result.points[0].climatology = [[0.12, 0.13, 0.18, 0.24, 0.04]];
		else result.points[0].probs = [[0.32, 0.18, 0.2, 0.2, 0.1]];
		return result;
	});
	// Give the linked cameras a real viewport in jsdom.
	vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(800);
	vi.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(450);
	comparisonMaps.length = 0;
	render(ForecastMap, { jobId: 'job-1' });
	await fireEvent.click(await screen.findByRole('button', { name: 'Compare' }));
	const panel = within(screen.getByRole('region', { name: 'Forecast comparison' }));
	const maps = within(panel.getByRole('group', { name: 'Comparison maps' }));
	expect(panel.queryByRole('button', { name: 'Rainfall' })).toBeNull();
	await maps.findByText('32%');
	expect(maps.getByText('20%')).toBeTruthy();
	expect(maps.getByText('Traditional Climatology')).toBeTruthy();
	expect(maps.getByText('12%')).toBeTruthy();
	expect(maps.getByText('12 pp')).toBeTruthy();
	expect(comparisonMaps).toHaveLength(4);
	const stack = panel.getByRole('button', { name: 'Stack' });
	const grid = panel.getByRole('button', { name: 'Grid' });
	expect(grid.getAttribute('aria-pressed')).toBe('true');
	await fireEvent.click(stack);
	expect(stack.getAttribute('aria-pressed')).toBe('true');
	expect(panel.getByRole('button', { name: 'Reset stack orientation' })).toBeTruthy();
	expect(maps.getByText('12 pp')).toBeTruthy();
	await fireEvent.click(panel.getByRole('button', { name: 'Enlarge comparison map' }));
	await fireEvent.click(panel.getByRole('button', { name: 'Restore stack' }));
	await fireEvent.click(grid);
	expect(panel.queryByRole('button', { name: 'Reset stack orientation' })).toBeNull();
	expect(comparisonMaps).toHaveLength(4);
	expect(panel.queryByRole('slider', { name: 'Rainfall forecast day' })).toBeNull();
	const help = panel.getByRole('button', { name: 'How to read the range map' });
	await fireEvent.click(help);
	const explanation = panel.getByRole('dialog', { name: 'How to read the range map' });
	expect(explanation.textContent).toMatch(/15 percentage points/);
	expect(explanation.textContent).toContain('Climatology is excluded');
	await fireEvent.keyDown(explanation, { key: 'Escape' });
	expect(document.activeElement).toBe(help);
	const differences = panel.getByRole('button', { name: 'vs. climatology' });
	expect(differences.getAttribute('aria-pressed')).toBe('false');
	await fireEvent.click(differences);
	expect(differences.getAttribute('aria-pressed')).toBe('true');
	await fireEvent.click(differences);
	const chart = panel.getByRole('slider', { name: 'Choose forecast period' });
	await fireEvent.keyDown(chart, { key: 'ArrowRight' });
	expect(maps.getByText('18%')).toBeTruthy();
	expect(maps.getByText('2 pp')).toBeTruthy();
	await fireEvent.click(panel.getByRole('button', { name: 'By date' }));
	expect(chart.getAttribute('aria-valuemax')).toBe('4');
	expect(maps.getByText('50%')).toBeTruthy();
	expect(maps.getByText('25%')).toBeTruthy();
	expect(maps.getByText('10 pp')).toBeTruthy();
	await fireEvent.click(maps.getByRole('button', { name: 'Agreement' }));
	expect(maps.getByText('1 of 2')).toBeTruthy();
	await fireEvent.click(panel.getByRole('button', { name: 'How to read the agreement map' }));
	expect(panel.getByRole('dialog').textContent).toMatch(/at least 50%/);
	await fireEvent.change(panel.getByRole('combobox', { name: 'Comparison threshold' }), {
		target: { value: '20' }
	});
	expect(maps.getByText('2 of 2')).toBeTruthy();
	await fireEvent.click(maps.getByRole('button', { name: 'Contours' }));
	await fireEvent.click(panel.getByRole('button', { name: 'How to read the contours map' }));
	expect(panel.getByRole('dialog').textContent).toMatch(/at least 20%/);
	expect(maps.getByText('2 of 2')).toBeTruthy();
	await fireEvent.click(panel.getByRole('button', { name: 'During week' }));
	await fireEvent.keyDown(chart, { key: 'End' });
	expect(chart.getAttribute('aria-valuenow')).toBe('5');
	await fireEvent.click(panel.getByRole('button', { name: 'By date' }));
	expect(chart.getAttribute('aria-valuenow')).toBe('4');
	comparisonMaps[0].click();
	await fireEvent.click(await panel.findByRole('button', { name: 'Unpin location' }));
	await fireEvent.click(panel.getByRole('button', { name: 'Pin location' }));
	expect(panel.getByRole('button', { name: 'Cancel pin' })).toBeTruthy();
	comparisonMaps[1].click();
	await panel.findByRole('button', { name: 'Unpin location' });
	await fireEvent.click(panel.getByText('Windows'));
	expect(maps.getByText('after Jun 29')).toBeTruthy();
	await fireEvent.click(panel.getByRole('button', { name: 'Back to single map' }));
	expect(screen.queryByRole('region', { name: 'Forecast comparison' })).toBeNull();
	expect(requestedViews()).toEqual(ALL_VIEWS.slice(0, 2));
	expect(comparisonMaps).toHaveLength(5);
	for (const map of comparisonMaps) expect(map.remove).toHaveBeenCalledOnce();
});
