/**
 * BlendForecastMap's view choices: which toggles a forecast offers, and that
 * each (model, resolution) payload is fetched once, only when first chosen.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import BlendForecastMap from '../src/lib/components/BlendForecastMap.svelte';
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

describe('BlendForecastMap views', () => {
	it('offers no view choice for a forecast with only the week-level blend', async () => {
		serve([ALL_VIEWS[0]]);
		render(BlendForecastMap, { jobId: 'job-1' });

		await screen.findByText('Week 1');
		expect(screen.queryByText('By day')).toBeNull();
		expect(screen.queryByText('Day-level blend')).toBeNull();
	});

	it('loads the daily view only when chosen, and only once', async () => {
		serve(ALL_VIEWS);
		render(BlendForecastMap, { jobId: 'job-1' });
		await screen.findByText('By day');
		expect(requestedViews()).toEqual([ALL_VIEWS[0]]);

		await fireEvent.click(screen.getByText('By day'));
		// Day 1 is the day after the forecast was issued.
		await screen.findByText('Jun 2 · Day 1');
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
		render(BlendForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByText('By day'));
		await screen.findByText('Daily forecast unavailable');
		// A failure is not retried on its own.
		expect(requestedViews()).toEqual([ALL_VIEWS[0], ALL_VIEWS[2]]);

		failDaily = false;
		await fireEvent.click(screen.getByText('By week'));
		await fireEvent.click(screen.getByText('By day'));

		await screen.findByText('Jun 2 · Day 1');
		expect(screen.queryByText('Daily forecast unavailable')).toBeNull();
		expect(requestedViews()).toEqual([ALL_VIEWS[0], ALL_VIEWS[2], ALL_VIEWS[2]]);
	});

	it('switches the weekly view to the day-level blend', async () => {
		serve(ALL_VIEWS);
		render(BlendForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByText('Day-level blend'));

		await waitFor(() => expect(requestedViews()).toEqual([ALL_VIEWS[0], ALL_VIEWS[1]]));
	});
});

describe('BlendForecastMap control rail header', () => {
	function serveRegion(dailyView: () => Promise<BlendForecastData>) {
		api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) =>
			view.resolution === 'daily'
				? dailyView()
				: { ...payload(view, ALL_VIEWS), region_name: 'Southern Ethiopia' }
		);
	}

	it('names the region and how recent its data is', async () => {
		serveRegion(async () => payload(ALL_VIEWS[2], ALL_VIEWS));
		render(BlendForecastMap, { jobId: 'job-1' });

		expect(await screen.findByText('Southern Ethiopia')).toBeTruthy();
		expect(screen.getByText(/^Data through /)).toBeTruthy();
	});

	it('keeps the region and issue timeline in place while another view loads', async () => {
		serveRegion(() => new Promise(() => {}));
		render(BlendForecastMap, { jobId: 'job-1' });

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
		render(BlendForecastMap, { jobId: 'job-1' });
		await fireEvent.click(await screen.findByText('By day'));

		await fireEvent.click(screen.getByRole('button', { name: 'Previous forecast' }));

		const timeline = screen.getByRole('slider', { name: 'Forecast issued' });
		expect(timeline.getAttribute('aria-valuetext')).toBe('May 1');
	});
});

describe('BlendForecastMap inline map legend', () => {
	it('shows the active probability ramp in window mode and window ramp in expected mode', async () => {
		serve(ALL_VIEWS);
		render(BlendForecastMap, { jobId: 'job-1' });

		const legend = await screen.findByRole('region', { name: 'Map legend' });
		expect(within(legend).getByText('Week 1 probability')).toBeTruthy();
		expect(within(legend).getByText('0%')).toBeTruthy();
		expect(within(legend).getByText('100%')).toBeTruthy();
		expect(within(legend).queryByText(/Peak onset window passed/)).toBeNull();

		await fireEvent.click(screen.getByText('Week 2'));
		expect(within(legend).getByText('Week 2 probability')).toBeTruthy();

		await fireEvent.click(screen.getByText('Expected onset'));
		expect(within(legend).getByText('Most likely onset')).toBeTruthy();
		expect(within(legend).getByText('Soonest')).toBeTruthy();
		expect(within(legend).getByText('Later')).toBeTruthy();
	});

	it('updates the inline legend scale for daily probabilities', async () => {
		api.getBlendForecast.mockImplementation(async (_job: string, view: BlendForecastView) => {
			if (view.resolution === 'daily') {
				const probs = Array(29).fill(0);
				probs[0] = 0.12;
				probs[28] = 0.88;
				return {
					...payload(view, ALL_VIEWS),
					points: [{ id: '9.0_39.0', lat: 9, lon: 39, probs: [probs] }]
				};
			}
			return payload(view, ALL_VIEWS);
		});
		render(BlendForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByText('By day'));
		const legend = await screen.findByRole('region', { name: 'Map legend' });
		await within(legend).findByText('Jun 2 probability');
		expect(within(legend).getByText('0%')).toBeTruthy();
		expect(within(legend).getByText('12%')).toBeTruthy();
	});

	it('surfaces the onset-passed note when all cells are gray and clears it on earlier dates', async () => {
		api.getBlendForecast.mockResolvedValue({
			issue_dates: ['2025-05-01', '2025-06-15'],
			points: [
				{
					id: '9.0_39.0',
					lat: 9,
					lon: 39,
					// Consensus onset is ~May 5, so Jun 15 (selected by default) is past onset.
					probs: [
						[1, 0, 0, 0, 0],
						[0, 0, 0, 0, 1]
					]
				}
			],
			onset_threshold: 20,
			region_id: null,
			region_name: null,
			onset_definition: null,
			available_views: [ALL_VIEWS[0]]
		});
		render(BlendForecastMap, { jobId: 'job-1' });

		const legend = await screen.findByRole('region', { name: 'Map legend' });
		expect(within(legend).getByText('Peak onset window passed for all cells')).toBeTruthy();

		await scrubToIssue(0);
		expect(within(legend).queryByText(/Peak onset window passed/)).toBeNull();
	});

	it('shows the cell count when a majority of cells are past their onset window', async () => {
		api.getBlendForecast.mockResolvedValue({
			issue_dates: ['2025-05-01', '2025-06-15'],
			points: [
				{
					id: 'early-1',
					lat: 9,
					lon: 39,
					probs: [
						[1, 0, 0, 0, 0],
						[0, 0, 0, 0, 1]
					]
				},
				{
					id: 'early-2',
					lat: 10,
					lon: 39,
					probs: [
						[1, 0, 0, 0, 0],
						[0, 0, 0, 0, 1]
					]
				},
				{
					id: 'late-1',
					lat: 11,
					lon: 39,
					// Only puts mass in "After 4 weeks" on May 1, and Week 4 on Jun 15 (~Jul 10).
					probs: [
						[0, 0, 0, 0, 1],
						[0, 0, 0, 1, 0]
					]
				}
			],
			onset_threshold: 20,
			region_id: null,
			region_name: null,
			onset_definition: null,
			available_views: [ALL_VIEWS[0]]
		});
		render(BlendForecastMap, { jobId: 'job-1' });

		const legend = await screen.findByRole('region', { name: 'Map legend' });
		expect(within(legend).getByText('Peak onset window passed (2 of 3 cells)')).toBeTruthy();
	});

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
		render(BlendForecastMap, { jobId: 'job-1' });

		const legend = await screen.findByRole('region', { name: 'Map legend' });
		const shiftBtn = screen.getByRole('button', {
			name: 'Shift vs prev'
		}) as HTMLButtonElement;
		expect(shiftBtn.disabled).toBe(false);

		await fireEvent.click(shiftBtn);
		expect(within(legend).getByText('Shift in Week 1 (Jun 9–Jun 15) vs Jun 1')).toBeTruthy();
		expect(within(legend).getByText('-25%')).toBeTruthy();
		expect(within(legend).getByText('0%')).toBeTruthy();
		expect(within(legend).getByText('+25%')).toBeTruthy();

		// Onset window picker remains visible in change mode; Week 4 is new to the 4-week horizon.
		await fireEvent.click(screen.getByRole('button', { name: 'Week 4' }));
		expect(within(legend).getByText('New to 4-week horizon')).toBeTruthy();

		// Scrubbing back to the earliest issue date disables Shift vs prev and falls back to window legend.
		await scrubToIssue(0);
		expect(shiftBtn.disabled).toBe(true);
		expect(within(legend).getByText('Week 4 probability')).toBeTruthy();
	});

	it('renders Export CSV and Briefing pack alongside Export map when exportContext is present', async () => {
		serve([ALL_VIEWS[0]]);
		render(BlendForecastMap, {
			jobId: 'job-1',
			exportContext: { area: 'West Gojjam' }
		});

		const csvBtn = (await screen.findByRole('button', {
			name: 'Export CSV'
		})) as HTMLButtonElement;
		const mapBtn = screen.getByRole('button', { name: 'Export map' }) as HTMLButtonElement;
		const briefingBtn = screen.getByRole('button', { name: 'Briefing pack' }) as HTMLButtonElement;
		await waitFor(() => {
			expect(csvBtn.disabled).toBe(false);
			expect(mapBtn.disabled).toBe(false);
		});
		expect(briefingBtn).toBeTruthy();
		expect(briefingBtn.disabled).toBe(true);
	});
});

describe('BlendForecastMap layers', () => {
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
		render(BlendForecastMap, { jobId: 'job-1' });

		await screen.findByText('Week 1');
		await waitFor(() => expect(api.getRainfallMapSources).toHaveBeenCalledWith('job-1'));
		const names = layerSwitches().map((s) => s.getAttribute('aria-label'));
		expect(names).toEqual(['Show Chance of rainy season onset']);
	});

	it('lists the forecast rainfall, off until switched on', async () => {
		api.getRainfallMapSources.mockResolvedValue([fuxi]);
		serve([ALL_VIEWS[0]]);
		render(BlendForecastMap, { jobId: 'job-1' });

		const rainfall = await screen.findByRole('switch', { name: 'Show Forecast rainfall' });
		expect((rainfall as HTMLInputElement).checked).toBe(false);
		expect(screen.getByRole('switch', { name: ONSET_SWITCH })).toHaveProperty('checked', true);
	});

	it('keeps the window picker for the rainfall when the onset chances are hidden', async () => {
		api.getRainfallMapSources.mockResolvedValue([fuxi]);
		serve([ALL_VIEWS[0]]);
		render(BlendForecastMap, { jobId: 'job-1' });

		await fireEvent.click(await screen.findByRole('switch', { name: 'Show Forecast rainfall' }));
		await fireEvent.click(screen.getByRole('switch', { name: ONSET_SWITCH }));

		expect(screen.getByRole('button', { name: 'Week 2' })).toBeTruthy();
		const legend = screen.queryByRole('region', { name: 'Map legend' });
		expect(legend && within(legend).queryByText('Week 1 probability')).toBeFalsy();
	});

	it('drops the window picker when nothing shown draws a window', async () => {
		serve([ALL_VIEWS[0]]);
		render(BlendForecastMap, { jobId: 'job-1' });

		await screen.findByRole('button', { name: 'Week 2' });
		await fireEvent.click(screen.getByText('Expected onset'));
		expect(screen.queryByRole('button', { name: 'Week 2' })).toBeNull();
	});
});
