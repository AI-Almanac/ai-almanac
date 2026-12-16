// @vitest-environment jsdom
/**
 * ForecastMap's view choices: which toggles a forecast offers, and that
 * each (model, resolution) payload is fetched once, only when first chosen.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ForecastMap from '../src/lib/components/ForecastMap.svelte';
import type { BlendForecastData, BlendForecastView } from '../src/lib/api';

// MapLibre needs a real WebGL context, which jsdom does not provide. The map
// never reports "load" here, so no layers are drawn; only the rail is under test.
vi.mock('maplibre-gl', () => ({
	Map: class {
		addControl = vi.fn();
		on = vi.fn();
		once = vi.fn();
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

/** Drags the issue timeline to the forecast at `index` among its issue dates. */
async function scrubToIssue(index: number) {
	const timeline = screen.getByRole('slider', { name: 'Forecast issued' });
	await fireEvent.input(timeline, { target: { value: String(index) } });
}

function requestedViews(): BlendForecastView[] {
	return api.getBlendForecast.mock.calls.map(([, view]) => view);
}

beforeEach(() => {
	api.getBlendForecast.mockReset();
	api.getRainfallMapSources.mockReset();
	api.getRainfallMapSources.mockResolvedValue([]);
});

describe('ForecastMap views', () => {
	it('loads the daily view only when chosen, and only once', async () => {
		serve(ALL_VIEWS);
		render(ForecastMap, { jobId: 'job-1' });
		await screen.findByText('By day');
		expect(requestedViews()).toEqual([ALL_VIEWS[0]]);

		await fireEvent.click(screen.getByText('By day'));
		// Day 1 is the day after the forecast was issued.
		await screen.findByText('Jun 2 · Init +1 day');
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

		await screen.findByText('Jun 2 · Init +1 day');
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

	it('keeps the region and issue timeline in place while another view loads', async () => {
		serveRegion(() => new Promise(() => {}));
		render(ForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByText('By day'));

		expect(screen.getByText('Southern Ethiopia')).toBeTruthy();
		expect(screen.getByRole('slider', { name: 'Forecast issued' })).toBeTruthy();
	});

	it('steps between issue dates while another view loads', async () => {
		api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) =>
			view.resolution === 'daily'
				? new Promise(() => {})
				: { ...payload(view, ALL_VIEWS), issue_dates: ['2025-05-01', '2025-06-01'] }
		);
		render(ForecastMap, { jobId: 'job-1' });
		await fireEvent.click(await screen.findByText('By day'));

		await fireEvent.click(screen.getByRole('button', { name: 'Previous forecast' }));

		const timeline = screen.getByRole('slider', { name: 'Forecast issued' });
		expect(timeline.getAttribute('aria-valuetext')).toBe('May 1');
	});
});

describe('ForecastMap shift view', () => {
	it('enables Shift vs prev when multiple issue dates exist, disables it on the first date, and shows diverging legend', async () => {
		api.getBlendForecast.mockResolvedValue({
			issue_dates: ['2025-06-01', '2025-06-08'],
			points: [
				{
					id: '9.0_39.0',
					lat: 9,
					lon: 39,
					// Jun 1 Week 2 (Jun 9–15) = 0.20; Jun 8 Week 1 (Jun 9–15) = 0.45 -> delta = +0.25.
					probs: [
						[0.1, 0.2, 0.2, 0.2, 0.3],
						[0.45, 0.2, 0.15, 0.1, 0.1]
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

		// Scrubbing back to the earliest issue date disables Shift vs prev and falls back to window legend.
		await scrubToIssue(0);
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

		await screen.findByText('Jun 2–8');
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
		await fireEvent.click(screen.getByText('Expected onset'));
		expect(screen.queryByRole('button', { name: 'Jun 9–15 · Week 2' })).toBeNull();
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

it('compares both blends and historical chances on one scale, then returns to the original map', async () => {
	api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) => {
		const result = payload(view, ALL_VIEWS);
		if (view.model === 'weekly_model')
			result.points[0].climatology = [[0.12, 0.13, 0.18, 0.24, 0.04]];
		else result.points[0].probs = [[0.32, 0.18, 0.2, 0.2, 0.1]];
		return result;
	});
	vi.stubGlobal(
		'Path2D',
		class {
			rect() {}
			moveTo() {}
			lineTo() {}
		}
	);
	const canvas = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
		isPointInPath: () => true,
		save: vi.fn(),
		restore: vi.fn(),
		translate: vi.fn(),
		scale: vi.fn(),
		fill: vi.fn(),
		stroke: vi.fn(),
		fillRect: vi.fn()
	} as unknown as CanvasRenderingContext2D);
	try {
		render(ForecastMap, { jobId: 'job-1' });
		await fireEvent.click(await screen.findByRole('button', { name: 'Compare onset' }));
		const panel = within(screen.getByRole('region', { name: 'Forecast comparison' }));
		await panel.findByText('32%');
		expect(panel.getByText('20%')).toBeTruthy();
		expect(panel.getByText('Traditional Climatology')).toBeTruthy();
		expect(panel.getByText('12%')).toBeTruthy();
		const map = panel.getByRole('button', { name: /^Week-level blend map/ });
		vi.spyOn(map, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 400, 200));
		Object.defineProperty(map, 'setPointerCapture', { value: vi.fn() });
		const pointer = { button: 0, pointerId: 1, isPrimary: true, clientX: 200, clientY: 100 };
		const wheel = (clientX: number, clientY: number) =>
			new WheelEvent('wheel', { bubbles: true, cancelable: true, clientX, clientY, deltaY: -360 });
		const inside = wheel(200, 100);
		await fireEvent(map, inside);
		expect(inside.defaultPrevented).toBe(true);
		expect(panel.getByText('2×')).toBeTruthy();
		const corner = wheel(1, 1);
		await fireEvent(map, corner);
		expect(corner.defaultPrevented).toBe(false);
		const outside = wheel(200, 100);
		await fireEvent(panel.getByText('Grid'), outside);
		expect(outside.defaultPrevented).toBe(false);

		await fireEvent.pointerDown(map, pointer);
		await fireEvent.pointerUp(map, pointer);
		await fireEvent.click(panel.getByRole('button', { name: 'Pin location' }));
		await fireEvent.pointerDown(map, pointer);
		await fireEvent.pointerMove(map, { ...pointer, clientX: 250 });
		await fireEvent.pointerUp(map, { ...pointer, clientX: 250 });
		expect(panel.getByRole('button', { name: 'Cancel pin' })).toBeTruthy();
		await fireEvent.pointerDown(map, pointer);
		await fireEvent.pointerUp(map, pointer);
		await fireEvent.click(panel.getByText('Grid'));
		await fireEvent.click(panel.getByRole('button', { name: 'Unpin location' }));
		expect(panel.getByRole('button', { name: 'Pin location' })).toBeTruthy();
		await fireEvent.click(panel.getByText('Windows'));
		expect(panel.getByText('after Jun 29')).toBeTruthy();
		await fireEvent.click(panel.getByRole('button', { name: 'Back to single map' }));
		expect(screen.queryByRole('region', { name: 'Forecast comparison' })).toBeNull();
		expect(requestedViews()).toEqual(ALL_VIEWS.slice(0, 2));
	} finally {
		canvas.mockRestore();
		vi.unstubAllGlobals();
	}
});
