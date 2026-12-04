/**
 * The raw forecast rainfall map: how weekly totals become cells, and how the
 * week, model and issue date choices redraw it.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SeasonRainfallMap from '../src/lib/components/rainfall-map/SeasonRainfallMap.svelte';
import {
	RAINFALL_STOPS,
	hasWeek,
	rainfallCells,
	rainfallScale,
	weekDates
} from '../src/lib/components/rainfall-map/season-rainfall';
import type { ModelRainfall, SeasonRainfall } from '../src/lib/api';

// MapLibre needs a real WebGL context, which jsdom does not provide.
const maplibre = vi.hoisted(() => {
	type Source = { setData: ReturnType<typeof vi.fn> };
	const instances: {
		emit: (event: string) => void;
		sources: Map<string, Source>;
		addSource: ReturnType<typeof vi.fn>;
		fitBounds: ReturnType<typeof vi.fn>;
	}[] = [];
	class FakeMap {
		handlers = new Map<string, ((...args: unknown[]) => void)[]>();
		sources = new Map<string, Source>();
		addSource = vi.fn((id: string) => {
			this.sources.set(id, { setData: vi.fn() });
		});
		addLayer = vi.fn();
		fitBounds = vi.fn();
		remove = vi.fn();
		addControl = vi.fn();
		resize = vi.fn();
		setStyle = vi.fn();
		getSource = vi.fn((id: string) => this.sources.get(id));
		getLayer = vi.fn(() => undefined);
		constructor() {
			instances.push(this as never);
		}
		on(event: string, second: unknown, third?: unknown) {
			const handler = (typeof second === 'function' ? second : third) as (
				...args: unknown[]
			) => void;
			this.handlers.set(event, [...(this.handlers.get(event) ?? []), handler]);
			return this;
		}
		once(event: string, handler: (...args: unknown[]) => void) {
			return this.on(event, handler);
		}
		emit(event: string) {
			for (const handler of this.handlers.get(event) ?? []) handler();
		}
	}
	return { instances, FakeMap };
});

vi.mock('maplibre-gl', () => ({
	Map: maplibre.FakeMap,
	NavigationControl: class {},
	AttributionControl: class {},
	setWorkerUrl: () => {}
}));
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}));
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: '' }));

const api = vi.hoisted(() => ({ getSeasonRainfall: vi.fn() }));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, getSeasonRainfall: api.getSeasonRainfall };
});

const LEAD_WEEKS = [
	{ week: 1, first_day: 1, last_day: 7 },
	{ week: 2, first_day: 8, last_day: 14 },
	{ week: 3, first_day: 15, last_day: 21 },
	{ week: 4, first_day: 22, last_day: 28 }
];

/** Two by two cells; week w rains w * 10 mm, and week 4 is beyond the rollout. */
function model(model_id = 'fuxi'): ModelRainfall {
	const week = (mm: number | null) => [
		[mm, mm],
		[mm, null]
	];
	return {
		model_id,
		lats: [9, 8.5],
		lons: [38, 38.5],
		weeks: [week(10), week(20), week(30), week(null)]
	};
}

function rainfall(overrides: Partial<SeasonRainfall> = {}): SeasonRainfall {
	return {
		issue_dates: ['2026-06-01', '2026-06-08'],
		issue_date: '2026-06-08',
		lead_weeks: LEAD_WEEKS,
		models: [model()],
		...overrides
	};
}

describe('weekly rainfall cells', () => {
	it('names the calendar days of a lead week, starting the day after issue', () => {
		expect(weekDates('2026-06-08', LEAD_WEEKS[0])).toBe('Jun 9–Jun 15');
		expect(weekDates('2026-06-08', LEAD_WEEKS[3])).toBe('Jun 30–Jul 6');
	});

	it('shares one scale from no rain across every week', () => {
		expect(rainfallScale(model())).toMatchObject({ min: 0, max: 30 });
	});

	it('draws a cell per grid point with rain, darker where wetter', () => {
		const scale = rainfallScale(model())!;
		const week1 = rainfallCells(model(), 0, scale).features;
		const week3 = rainfallCells(model(), 2, scale).features;

		expect(week1).toHaveLength(3);
		expect(week3[0].properties).toMatchObject({ rainfall: 30, lat: 9, lon: 38 });
		expect(week3[0].properties?.color).toBe(RAINFALL_STOPS.at(-1));
	});

	it('knows a week the rollout does not reach', () => {
		expect(hasWeek(model(), 2)).toBe(true);
		expect(hasWeek(model(), 3)).toBe(false);
	});
});

beforeEach(() => {
	maplibre.instances.length = 0;
	api.getSeasonRainfall.mockReset();
});

async function drawnMap() {
	await waitFor(() => expect(maplibre.instances).toHaveLength(1));
	const instance = maplibre.instances[0];
	instance.emit('style.load');
	await waitFor(() => expect(instance.addSource).toHaveBeenCalledTimes(1));
	return instance;
}

function rainfallOf(data: unknown): number[] {
	const { features } = data as GeoJSON.FeatureCollection;
	return features.map((f) => Number(f.properties?.rainfall));
}

describe('SeasonRainfallMap', () => {
	it('opens on week 1 of the latest issue date', async () => {
		api.getSeasonRainfall.mockResolvedValue(rainfall());
		render(SeasonRainfallMap, { jobId: 'fc-1' });

		const instance = await drawnMap();

		expect(api.getSeasonRainfall).toHaveBeenCalledWith('fc-1', undefined);
		expect(rainfallOf(instance.addSource.mock.calls[0][1].data)).toEqual([10, 10, 10]);
		expect(instance.fitBounds).toHaveBeenCalledTimes(1);
		expect(screen.getByText(/Jun 9–Jun 15/)).toBeTruthy();
	});

	it('redraws the chosen week in place, without moving the camera', async () => {
		api.getSeasonRainfall.mockResolvedValue(rainfall());
		render(SeasonRainfallMap, { jobId: 'fc-1' });
		const instance = await drawnMap();

		await fireEvent.click(screen.getByRole('tab', { name: /Week 3/ }));

		const source = instance.sources.get('season-rainfall')!;
		await waitFor(() => expect(source.setData).toHaveBeenCalled());
		expect(rainfallOf(source.setData.mock.lastCall![0])).toEqual([30, 30, 30]);
		expect(instance.fitBounds).toHaveBeenCalledTimes(1);
	});

	it('says when the forecast does not reach a week', async () => {
		api.getSeasonRainfall.mockResolvedValue(rainfall());
		render(SeasonRainfallMap, { jobId: 'fc-1' });
		await drawnMap();

		await fireEvent.click(screen.getByRole('tab', { name: /Week 4/ }));

		expect(await screen.findByText(/does not reach week 4/)).toBeTruthy();
	});

	it('reads another issue date when one is picked', async () => {
		api.getSeasonRainfall.mockResolvedValue(rainfall());
		render(SeasonRainfallMap, { jobId: 'fc-1' });
		await drawnMap();

		await fireEvent.change(screen.getByLabelText('Forecast issue date'), {
			target: { value: '2026-06-01' }
		});

		await waitFor(() => expect(api.getSeasonRainfall).toHaveBeenCalledWith('fc-1', '2026-06-01'));
	});

	it('offers each model the forecast ran', async () => {
		api.getSeasonRainfall.mockResolvedValue(rainfall({ models: [model('fuxi'), model('aifs')] }));
		render(SeasonRainfallMap, { jobId: 'fc-1' });
		await drawnMap();

		expect(screen.getByRole('tablist', { name: 'Model shown on the map' })).toBeTruthy();
	});

	it('says so when the forecast has no rainfall to map', async () => {
		api.getSeasonRainfall.mockResolvedValue(
			rainfall({ issue_dates: [], issue_date: null, lead_weeks: [], models: [] })
		);
		render(SeasonRainfallMap, { jobId: 'fc-1' });

		expect(await screen.findByText('This forecast has no rainfall to map.')).toBeTruthy();
		expect(maplibre.instances).toHaveLength(0);
	});
});
