// @vitest-environment jsdom
/**
 * The raw forecast rainfall map: which map store and frames it reads for the
 * model, span, week and issue date chosen, and what it says about them.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SeasonRainfallMap from '../src/lib/components/rainfall-map/SeasonRainfallMap.svelte';
import {
	formatRainfall,
	leadDayDate,
	rainfallReading,
	weekDates
} from '../src/lib/components/rainfall-map/season-rainfall';
import type { FieldFrames, FieldStore } from '../src/lib/map-fields/fieldStore';
import { parseDescriptor } from '../src/lib/map-fields/fieldStore';

// MapLibre needs a real WebGL context, which jsdom does not provide.
const maplibre = vi.hoisted(() => {
	const instances: { emit: (event: string) => void; addLayer: ReturnType<typeof vi.fn> }[] = [];
	class FakeMap {
		handlers = new Map<string, ((...args: unknown[]) => void)[]>();
		addLayer = vi.fn();
		removeLayer = vi.fn();
		fitBounds = vi.fn();
		remove = vi.fn();
		addControl = vi.fn();
		resize = vi.fn();
		setStyle = vi.fn();
		triggerRepaint = vi.fn();
		getStyle = vi.fn(() => ({ layers: [{ id: 'labels', type: 'symbol' }] }));
		getSource = vi.fn(() => undefined);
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
	MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
	setWorkerUrl: () => {}
}));
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}));
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: '' }));

const api = vi.hoisted(() => ({ getRainfallMapSources: vi.fn() }));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return {
		...actual,
		getRainfallMapSources: api.getRainfallMapSources,
		mapStoreUrl: (source: { url: string }) => `http://api${source.url}`
	};
});

const stores = vi.hoisted(() => ({ openFieldStore: vi.fn() }));
vi.mock('../src/lib/map-fields/fieldStore', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/map-fields/fieldStore')>(
		'../src/lib/map-fields/fieldStore'
	);
	return { ...actual, openFieldStore: stores.openFieldStore };
});

const ISSUE_DAYS = [20605, 20612]; // 2026-06-01, 2026-06-08

function descriptor(name: 'tp' | 'tp_week') {
	const weekly = name === 'tp_week';
	return parseDescriptor(name, {
		label: weekly ? 'Weekly rainfall' : 'Daily rainfall',
		units: 'mm',
		encoding: { dtype: 'uint8', transform: 'sqrt', min: 0, max: weekly ? 1000 : 250 },
		display: { colormap: 'rainfall', smooth: true },
		step: { unit: weekly ? 'week' : 'day', values: weekly ? [1, 2, 3, 4] : [1, 2, 3] }
	});
}

/** Every step has rain except the last weekly one, which the rollout does not reach. */
function frames(name: 'tp' | 'tp_week'): FieldFrames {
	const steps = name === 'tp_week' ? 4 : 3;
	const codes = new Uint8Array(steps * 4).fill(100);
	if (name === 'tp_week') codes.fill(0, 12);
	return {
		descriptor: descriptor(name),
		grid: { lon0: 38, lat0: 8.5, dlon: 0.5, dlat: 0.5, nx: 2, ny: 2 },
		codes,
		steps
	};
}

function fakeStore(): FieldStore & { frames: ReturnType<typeof vi.fn> } {
	return {
		issueDays: ISSUE_DAYS,
		grid: frames('tp').grid,
		descriptors: new Map([
			['tp', descriptor('tp')],
			['tp_week', descriptor('tp_week')]
		]),
		frames: vi.fn(async (name: 'tp' | 'tp_week') => frames(name))
	};
}

function source(model_id: string) {
	return {
		model_id,
		url: `/jobs/fc-1/maps/v1/raw/${model_id}`,
		variables: ['tp', 'tp_week']
	};
}

let store: ReturnType<typeof fakeStore>;

beforeEach(() => {
	maplibre.instances.length = 0;
	store = fakeStore();
	api.getRainfallMapSources.mockReset();
	stores.openFieldStore.mockReset();
	stores.openFieldStore.mockResolvedValue(store);
});

async function shown() {
	render(SeasonRainfallMap, { jobId: 'fc-1' });
	await waitFor(() => expect(maplibre.instances.length).toBe(1));
	maplibre.instances[0].emit('style.load');
}

describe('lead dates', () => {
	it('names the calendar days of a lead week, starting the day after issue', () => {
		expect(weekDates('2026-06-01', 1)).toBe('Jun 2–Jun 8');
		expect(weekDates('2026-06-01', 4)).toBe('Jun 23–Jun 29');
	});

	it('names the day a lead day falls on', () => {
		expect(leadDayDate('2026-06-01', 3)).toBe('Jun 4');
	});
});

describe('rainfall readings', () => {
	it('shows tenths of a millimetre only where the map stores them', () => {
		expect(formatRainfall(7.84)).toBe('7.8 mm');
		expect(formatRainfall(42.6)).toBe('43 mm');
	});

	it('reads rainfall at the stored cap as at least the cap', () => {
		expect(rainfallReading(250, 250)).toBe('≥ 250 mm');
		expect(rainfallReading(249.4, 250)).toBe('249 mm');
	});
});

describe('SeasonRainfallMap', () => {
	it('opens on week 1 of the latest issue date, beneath the basemap labels', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();

		expect(stores.openFieldStore).toHaveBeenCalledWith(
			'http://api/jobs/fc-1/maps/v1/raw/fuxi',
			['tp', 'tp_week'],
			expect.anything()
		);
		await waitFor(() => expect(store.frames).toHaveBeenCalledWith('tp_week', 1));
		await screen.findByText(/\(week 1\), from its forecast issued/);
		await waitFor(() =>
			expect(maplibre.instances[0].addLayer).toHaveBeenCalledWith(expect.anything(), 'labels')
		);
	});

	it('plays the lead days once daily rainfall is chosen', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();

		await fireEvent.click(await screen.findByRole('tab', { name: /Daily/ }));

		await waitFor(() => expect(store.frames).toHaveBeenCalledWith('tp', 1));
		expect(await screen.findByRole('button', { name: 'Play the lead days' })).toBeTruthy();
		expect(screen.getByText(/Day 1 · Jun 9/)).toBeTruthy();
	});

	it('says when the forecast does not reach a week', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();

		await fireEvent.click(await screen.findByRole('tab', { name: /Week 4/ }));

		await screen.findByText(/does not reach week\s+4/);
	});

	it('reads another issue date when one is picked', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();

		const picker = await screen.findByLabelText('Forecast issue date');
		await fireEvent.change(picker, { target: { value: '0' } });

		await waitFor(() => expect(store.frames).toHaveBeenCalledWith('tp_week', 0));
	});

	it('offers each model the forecast ran', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi'), source('aifs')]);
		await shown();

		await fireEvent.click(await screen.findByRole('tab', { name: /AIFS/i }));

		await waitFor(() =>
			expect(stores.openFieldStore).toHaveBeenCalledWith(
				'http://api/jobs/fc-1/maps/v1/raw/aifs',
				['tp', 'tp_week'],
				expect.anything()
			)
		);
	});

	it("shows another model's map after one model's map could not be read", async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi'), source('aifs')]);
		stores.openFieldStore.mockImplementation(async (url: string) => {
			if (url.endsWith('/fuxi')) throw new Error('This map could not be read.');
			return store;
		});
		render(SeasonRainfallMap, { jobId: 'fc-1' });

		await screen.findByText('This map could not be read.');
		await fireEvent.click(await screen.findByRole('tab', { name: /AIFS/i }));

		await waitFor(() => expect(screen.queryByText('This map could not be read.')).toBeNull());
	});

	it('says so when the forecast has no rainfall to map', async () => {
		api.getRainfallMapSources.mockResolvedValue([]);
		render(SeasonRainfallMap, { jobId: 'fc-1' });

		await screen.findByText('This forecast has no rainfall to map.');
	});
});
