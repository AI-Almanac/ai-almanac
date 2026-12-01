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

const api = vi.hoisted(() => ({ getBlendForecast: vi.fn() }));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, getBlendForecast: api.getBlendForecast };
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

function requestedViews(): BlendForecastView[] {
	return api.getBlendForecast.mock.calls.map(([, view]) => view);
}

beforeEach(() => {
	api.getBlendForecast.mockReset();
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

		await fireEvent.click(screen.getByRole('button', { name: 'May 1' }));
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
});
