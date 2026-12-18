// @vitest-environment jsdom
/**
 * A forecast without a blend on the forecast map: it opens on the models'
 * rainfall, reads the frames for the model, window and issue date chosen, and
 * is drawn flat or as a globe.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ForecastMap from '../src/lib/components/ForecastMap.svelte';
import RunDetail from '../src/lib/components/workspace/RunDetail.svelte';
import ProductsList from '../src/lib/components/workspace/ProductsList.svelte';
import { groupByRun } from '../src/lib/workspace/runs';
import { productGroups } from '../src/lib/workspace/products';
import { workspaceJob } from './fixtures/workspace';
import {
	cameraFor,
	defaultShape,
	pointerOffTheEarth
} from '../src/lib/components/map-layers/mapShape';
import {
	formatRainfall,
	rainfallReading
} from '../src/lib/components/rainfall-map/season-rainfall';
import { formatLatLon } from '../src/lib/geo/coordinates';
import type { FieldFrames, FieldStore, RegularGrid } from '../src/lib/map-fields/fieldStore';
import { parseDescriptor } from '../src/lib/map-fields/fieldStore';

// MapLibre needs a real WebGL context, which jsdom does not provide.
const maplibre = vi.hoisted(() => {
	const instances: FakeMapShape[] = [];
	type FakeMapShape = {
		emit: (event: string, ...args: unknown[]) => void;
		addLayer: ReturnType<typeof vi.fn>;
		removeLayer: ReturnType<typeof vi.fn>;
		setProjection: ReturnType<typeof vi.fn>;
		jumpTo: ReturnType<typeof vi.fn>;
		fitBounds: ReturnType<typeof vi.fn>;
	};
	class FakeMap {
		touchZoomRotate = { disableRotation: vi.fn() };
		setVerticalFieldOfView = vi.fn();
		canvas = document.createElement('canvas');
		getCanvas = () => this.canvas;
		handlers = new Map<string, ((...args: unknown[]) => void)[]>();
		layers = new Set(['labels']);
		addLayer = vi.fn((layer: { id: string }) => this.layers.add(layer.id));
		removeLayer = vi.fn((id: string) => this.layers.delete(id));
		fitBounds = vi.fn();
		jumpTo = vi.fn();
		setProjection = vi.fn();
		getCenter = () => ({ toArray: () => [78, 22] });
		remove = vi.fn();
		addControl = vi.fn();
		resize = vi.fn();
		setStyle = vi.fn();
		triggerRepaint = vi.fn();
		getStyle = vi.fn(() => ({ layers: [{ id: 'labels', type: 'symbol' }] }));
		getSource = vi.fn(() => undefined);
		getLayer = vi.fn((id: string) => (this.layers.has(id) ? { id } : undefined));
		project = vi.fn((place: { lng: number; lat: number }) => ({ x: place.lng, y: place.lat }));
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
		emit(event: string, ...args: unknown[]) {
			for (const handler of this.handlers.get(event) ?? []) handler(...args);
		}
	}
	return { instances, FakeMap };
});

vi.mock('maplibre-gl', () => ({
	Map: maplibre.FakeMap,
	NavigationControl: class {},
	AttributionControl: class {},
	LngLatBounds: class {},
	MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
	setWorkerUrl: () => {}
}));
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}));
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: '' }));

const api = vi.hoisted(() => ({
	getRainfallMapSources: vi.fn(),
	getBlendForecast: vi.fn(),
	getRegionBoundary: vi.fn()
}));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return {
		...actual,
		...api,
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
const REGIONAL: RegularGrid = { lon0: 38, lat0: 8.5, dlon: 0.5, dlat: 0.5, nx: 2, ny: 2 };
const WORLD: RegularGrid = { lon0: -180, lat0: -90, dlon: 1, dlat: 1, nx: 360, ny: 181 };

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

function frames(name: 'tp' | 'tp_week', grid: RegularGrid): FieldFrames {
	const steps = name === 'tp_week' ? 4 : 3;
	return {
		descriptor: descriptor(name),
		grid,
		codes: new Uint8Array(steps * grid.nx * grid.ny).fill(100),
		steps
	};
}

function fakeStore(grid = REGIONAL): FieldStore & { frames: ReturnType<typeof vi.fn> } {
	return {
		issueDays: ISSUE_DAYS,
		grid,
		descriptors: new Map([
			['tp', descriptor('tp')],
			['tp_week', descriptor('tp_week')]
		]),
		frames: vi.fn(async (name: 'tp' | 'tp_week') => frames(name, grid))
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
	api.getBlendForecast.mockReset();
	api.getRegionBoundary.mockReset();
	api.getRegionBoundary.mockImplementation(() => new Promise(() => {}));
	stores.openFieldStore.mockReset();
	stores.openFieldStore.mockImplementation(async () => store);
});

async function shown(props: { regionId?: string; initialView?: object } = {}) {
	render(ForecastMap, { jobId: 'fc-1', blended: false, initialView: {}, ...props });
	await waitFor(() => expect(maplibre.instances.length).toBe(1));
	maplibre.instances[0].emit('style.load');
}

function tooltipRows() {
	return within(screen.getByRole('tooltip'))
		.getAllByRole('term')
		.map((term) => [term.textContent, term.nextElementSibling?.textContent]);
}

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

describe('map shape', () => {
	it('opens a grid round the world on the globe and a region flat', () => {
		expect(defaultShape(WORLD)).toBe('globe');
		expect(defaultShape(REGIONAL)).toBe('flat');
	});

	it('turns the globe to the forecast area rather than fitting the whole world', () => {
		expect(cameraFor('globe', WORLD, [78, 22])).toEqual({ center: [78, 22], zoom: 1.5 });
		expect(cameraFor('flat', WORLD)).toHaveProperty('fit');
		expect(cameraFor('globe', REGIONAL)).toHaveProperty('fit');
	});

	it('takes a pointer whose place draws back elsewhere to be beside the globe', () => {
		expect(pointerOffTheEarth({ x: 25, y: 25 }, { x: 180, y: 140 })).toBe(true);
		expect(pointerOffTheEarth({ x: 400, y: 260 }, { x: 400.3, y: 259.8 })).toBe(false);
	});
});

describe('a forecast without a blend', () => {
	it('appends the next scheduled issue to one product and keeps the layer and camera while switching issues', async () => {
		function rollout(
			id: string,
			day: number,
			status = 'complete',
			scheduleId: string | null = 'idaho'
		) {
			const date = `2026-12-${day}`;
			const created = date + 'T06:00:00Z';
			return workspaceJob({
				id,
				job_type: 'forecast',
				schedule_id: scheduleId,
				area_of_interest: [day === 14 ? 'Boise' : 'Idaho'],
				created_at: created,
				status,
				headline: {
					kind: 'forecast',
					job_id: id,
					status,
					blended: false,
					blend_name: null,
					first_issue_date: date,
					last_issue_date: date,
					issue_dates: 1,
					created_at: created
				}
			});
		}
		const older = rollout('older', 14);
		const latest = rollout('latest', 15);
		const products = (...jobs: ReturnType<typeof rollout>[]) =>
			productGroups(groupByRun(jobs, []), vi.fn())[0].products;
		const [original] = products(older);
		const combined = products(older, latest);
		expect(combined.map((product) => product.key)).toEqual([original.key]);
		expect(
			products(
				older,
				latest,
				rollout('other', 11, 'complete', 'other'),
				rollout('once', 11, 'complete', null)
			)
		).toHaveLength(3);

		store = fakeStore(WORLD);
		const previous = fakeStore({ ...WORLD });
		const pending = Promise.withResolvers<FieldFrames>();
		previous.frames.mockReturnValue(pending.promise);
		previous.issueDays = [Date.parse('2026-12-14') / 86400000];
		store.issueDays = [Date.parse('2026-12-15') / 86400000];
		api.getRainfallMapSources.mockImplementation(async (id: string) =>
			['fuxi', 'aifs2'].map((model) => ({
				...source(model),
				url: `/jobs/${id}/maps/v1/raw/${model}`
			}))
		);
		stores.openFieldStore.mockImplementation(async (url: string) =>
			url.includes('/older/') ? previous : store
		);
		const groups = (...jobs: ReturnType<typeof rollout>[]) =>
			productGroups(groupByRun(jobs, []), vi.fn());
		const onOpen = vi.fn();
		const list = render(ProductsList, { groups: groups(older), onOpen, onCollapse: vi.fn() });
		const row = screen.getByRole('listitem');
		await list.rerender({ groups: groups(older, latest) });
		expect(screen.getByRole('listitem')).toBe(row);
		await fireEvent.click(row.querySelector('button')!);
		const detail = render(RunDetail, {
			run: onOpen.mock.calls[0][0].run,
			onOpenFile: vi.fn(),
			onDownload: vi.fn()
		});
		const map = maplibre.instances[0];
		map.emit('style.load');
		await waitFor(() => expect(store.frames).toHaveBeenCalledWith('tp', 0));
		const issued = screen.getByLabelText('Forecast issued') as HTMLSelectElement;
		expect(issued.value).toBe('2026-12-15');
		const [product] = products(
			{ ...older, id: 'superseded', created_at: '2026-12-14T03:00:00Z' },
			older,
			latest,
			rollout('failed', 16, 'failed'),
			rollout('pending', 17, 'queued')
		);
		if (product.kind !== 'forecast') throw new Error('Expected a forecast');
		await detail.rerender({ run: product.run });
		const model = await screen.findByLabelText('Model');
		const nextDay = screen.getByRole('button', { name: 'Next forecast day' });
		vi.useFakeTimers();
		try {
			await fireEvent.change(model, { target: { value: 'aifs2' } });
			await vi.advanceTimersByTimeAsync(200);
			expect(nextDay.hasAttribute('disabled')).toBe(false);
			await fireEvent.click(nextDay);
			await vi.advanceTimersByTimeAsync(200);
			expect(previous.frames).not.toHaveBeenCalled();
		} finally {
			vi.useRealTimers();
		}
		map.setProjection.mockClear();
		map.jumpTo.mockClear();
		map.addLayer.mockClear();
		await fireEvent.click(screen.getByRole('button', { name: 'Previous issue date' }));
		await waitFor(() => expect(previous.frames).toHaveBeenCalledWith('tp', 0));
		expect(issued.value).toBe('2026-12-14');
		expect(screen.getByRole('status').textContent).toContain('Showing forecast issued Dec 15');
		expect(screen.getByLabelText('Model')).toBeTruthy();
		expect((screen.getByLabelText('Forecast day') as HTMLInputElement).value).toBe('1');
		expect(screen.getByRole('button', { name: 'Next forecast day' })).toBe(nextDay);
		map.emit('mousemove', { point: { x: 38, y: 9 }, lngLat: { lng: 38, lat: 9 } });
		expect(screen.queryByText(formatLatLon(9, 38))).toBeNull();
		pending.resolve(frames('tp', WORLD));
		await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
		expect(screen.getByLabelText('Forecast day').getAttribute('aria-valuetext')).toBe(
			'Dec 16 · Init +2 days'
		);
		expect(map.removeLayer).not.toHaveBeenCalled();
		expect(map.addLayer).not.toHaveBeenCalled();
		expect(map.setProjection).not.toHaveBeenCalled();
		expect(map.jumpTo).not.toHaveBeenCalled();
		expect(screen.getByText('Boise')).toBeTruthy();
		await waitFor(() =>
			expect(tooltipRows()).toEqual([
				['AIFS2', '38 mm'],
				['FuXi', '38 mm']
			])
		);
		expect(issued.options).toHaveLength(2);
		await fireEvent.click(screen.getByRole('button', { name: 'Next issue date' }));
		await waitFor(() => expect(screen.queryByRole('status')).toBeNull());
		expect(api.getRainfallMapSources).toHaveBeenCalledTimes(2);
		expect(
			stores.openFieldStore.mock.calls.filter(([url]) => url.includes('/latest/maps/v1/raw/aifs2'))
		).toHaveLength(1);
	});

	async function scheduledComparison(earlierModel?: Promise<FieldFrames>) {
		const issues = new Map([
			['2026-12-14', workspaceJob({ id: 'earlier', job_type: 'forecast' })],
			['2026-12-15', workspaceJob({ id: 'latest', job_type: 'forecast' })]
		]);
		api.getRainfallMapSources.mockImplementation(async (id: string) =>
			['fuxi', 'aifs'].map((model) => ({
				...source(model),
				url: '/jobs/' + id + '/maps/v1/raw/' + model
			}))
		);
		stores.openFieldStore.mockImplementation(async (url: string) => {
			const earlier = url.includes('/earlier/');
			const store = fakeStore();
			store.issueDays = [Date.parse(earlier ? '2026-12-14' : '2026-12-15') / 86400000];
			const daily = frames('tp', REGIONAL);
			if (url.endsWith('/fuxi')) {
				const missing = earlier && earlierModel ? 1 : 2;
				daily.codes.fill(0, missing * 4, (missing + 1) * 4);
			}
			store.frames.mockReturnValue(
				earlier && earlierModel && url.endsWith('/aifs') ? earlierModel : Promise.resolve(daily)
			);
			return store;
		});
		render(ForecastMap, { jobId: 'latest', blended: false, initialView: {}, issueJobs: issues });
		maplibre.instances[0].emit('style.load');
		await fireEvent.click(await screen.findByRole('button', { name: 'Compare' }));
		const day = screen.getByLabelText('Forecast day') as HTMLInputElement;
		await waitFor(() => expect(day.max).toBe('2'));
		const issued = screen.getByLabelText('Forecast issued') as HTMLSelectElement;
		return { day, issued };
	}

	it('plays scheduled issues when only the second model reaches the selected day', async () => {
		const { day, issued } = await scheduledComparison();
		await fireEvent.click(screen.getByRole('button', { name: 'Next forecast day' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Next forecast day' }));
		expect(day.value).toBe('2');
		vi.useFakeTimers();
		try {
			await fireEvent.click(screen.getByRole('button', { name: 'Play issue dates' }));
			await vi.advanceTimersByTimeAsync(1550);
			expect(issued.value).toBe('2026-12-14');
			expect(day.value).toBe('2');
			await vi.advanceTimersByTimeAsync(1550);
			expect(issued.value).toBe('2026-12-15');
			expect(day.value).toBe('2');
		} finally {
			vi.useRealTimers();
		}
	});

	it('uses one axis for the point chart and day slider while the next issue loads', async () => {
		const pending = Promise.withResolvers<FieldFrames>();
		const { day, issued } = await scheduledComparison(pending.promise);
		await fireEvent.change(issued, { target: { value: '2026-12-14' } });
		const chart = await screen.findByRole('slider', { name: 'Choose forecast period' });
		expect(day.disabled).toBe(true);
		expect(chart.getAttribute('aria-valuemax')).toBe('3');
		await fireEvent.keyDown(chart, { key: 'End' });
		pending.resolve(frames('tp', REGIONAL));
		await waitFor(() => expect(day.disabled).toBe(false));
		expect(day.value).toBe('2');
		expect(chart.getAttribute('aria-valuenow')).toBe('3');
	});

	it('opens on day 1 of rainfall for the latest issue date, with no onset chances', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();

		await waitFor(() =>
			expect(maplibre.instances[0].addLayer).toHaveBeenCalledWith(expect.anything(), 'labels')
		);
		expect(store.frames).toHaveBeenCalledWith('tp', 1);
		const day = screen.getByLabelText('Forecast day') as HTMLInputElement;
		await waitFor(() => expect(day.max).toBe('2'));
		expect(day.getAttribute('aria-valuetext')).toBe('Jun 9 · Init +1 day');
		expect(screen.getByText('Init +1 day')).toBeTruthy();
		expect(store.frames).not.toHaveBeenCalledWith('tp_week', 1);
		expect(screen.getByText('24-hour accumulated rainfall')).toBeTruthy();
		expect(screen.queryByText(/final day may cover/)).toBeNull();
		expect(screen.queryByText(/Chance of/)).toBeNull();
		expect(screen.queryByText('Export CSV')).toBeNull();
		expect(api.getBlendForecast).not.toHaveBeenCalled();
	});

	it('holds each day for reading and changes pace without restarting playback', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();
		await screen.findByRole('region', { name: 'Map legend' });
		const day = screen.getByLabelText('Forecast day') as HTMLInputElement;
		const interval = screen.getByLabelText('Playback interval') as HTMLSelectElement;
		expect(interval.value).toBe('1.5');

		vi.useFakeTimers();
		try {
			await fireEvent.click(screen.getByRole('button', { name: 'Play forecast days' }));
			await vi.advanceTimersByTimeAsync(1200);
			expect(day.value).toBe('0');
			await vi.advanceTimersByTimeAsync(350);
			expect(day.value).toBe('1');
			await fireEvent.change(interval, { target: { value: '0.5' } });
			await vi.advanceTimersByTimeAsync(500);
			expect(day.value).toBe('2');
			await vi.advanceTimersByTimeAsync(300);
			expect(day.value).toBe('2');
			await vi.advanceTimersByTimeAsync(200);
			expect(day.value).toBe('0');
			await fireEvent.click(screen.getByRole('button', { name: 'Pause forecast days' }));
		} finally {
			vi.useRealTimers();
		}
	});

	it('loops over the selected available days, including the last one, and allows scrubbing outside', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		const days = frames('tp', REGIONAL);
		days.descriptor.step.values = [1, 2, 3, 4, 5, 6, 7];
		days.steps = 7;
		days.codes = new Uint8Array(28).fill(100);
		days.codes.fill(0, 8, 12);
		store.frames.mockResolvedValue(days);
		await shown();
		const day = (await screen.findByLabelText('Forecast day')) as HTMLInputElement;
		const start = await screen.findByLabelText('Forecast day loop start');
		const end = screen.getByLabelText('Forecast day loop end');
		expect(start.getAttribute('aria-valuetext')).toBe('Jun 9');
		expect(end.getAttribute('aria-valuetext')).toBe('Jun 15');
		await fireEvent.keyDown(start, { key: 'ArrowRight' });
		await fireEvent.keyDown(end, { key: 'Home' });
		expect(start.getAttribute('aria-valuetext')).toBe('Jun 10');
		expect(end.getAttribute('aria-valuetext')).toBe('Jun 12');
		await fireEvent.input(day, { target: { value: '5' } });
		expect(day.getAttribute('aria-valuetext')).toContain('Jun 15');
		vi.useFakeTimers();
		try {
			await fireEvent.click(screen.getByRole('button', { name: 'Play forecast days' }));
			expect(day.getAttribute('aria-valuetext')).toContain('Jun 10');
			await vi.advanceTimersByTimeAsync(1600);
			expect(day.getAttribute('aria-valuetext')).toContain('Jun 12');
			await vi.advanceTimersByTimeAsync(1500);
			expect(day.getAttribute('aria-valuetext')).toContain('Jun 10');
			await fireEvent.click(screen.getByRole('button', { name: 'Reset to full rollout' }));
			expect(screen.getByRole('button', { name: 'Play forecast days' })).toBeTruthy();
			expect(start.getAttribute('aria-valuetext')).toBe('Jun 9');
			expect(end.getAttribute('aria-valuetext')).toBe('Jun 15');
			expect(day.getAttribute('aria-valuetext')).toContain('Jun 9');
		} finally {
			vi.useRealTimers();
		}
	});

	it('limits weekly playback to complete weeks and remembers the selected day', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();

		await screen.findByRole('region', { name: 'Map legend' });
		const weeks = frames('tp_week', REGIONAL);
		weeks.codes.fill(0, 8);
		store.frames.mockResolvedValue(weeks);
		await fireEvent.click(screen.getByRole('button', { name: 'Next forecast day' }));
		await fireEvent.click(screen.getByText('By week'));
		const slider = screen.getByLabelText('Forecast week') as HTMLInputElement;
		await waitFor(() => expect(slider.max).toBe('1'));
		await fireEvent.input(slider, { target: { value: '1' } });
		expect(slider.getAttribute('aria-valuetext')).toBe('Jun 16–22 · Week 2');
		expect(screen.getByRole('region', { name: 'Map legend' }).textContent).toContain(
			'FuXi · 7-day accumulated rainfall · Jun 16–22 · Week 2'
		);
		expect(
			screen.getByRole('button', { name: 'Next forecast week' }).hasAttribute('disabled')
		).toBe(true);
		store.frames.mockResolvedValue(frames('tp', REGIONAL));
		await fireEvent.click(screen.getByText('By day'));
		expect(screen.getByLabelText('Forecast day').getAttribute('aria-valuetext')).toBe(
			'Jun 10 · Init +2 days'
		);
	});

	it('updates the weekly range across New Year when the issue changes', async () => {
		store.issueDays = ['2026-12-22', '2026-12-29'].map((iso) => Date.parse(iso) / 86400000);
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();
		await screen.findByRole('region', { name: 'Map legend' });
		await fireEvent.click(screen.getByText('By week'));
		const week = screen.getByLabelText('Forecast week');
		expect(week.getAttribute('aria-valuetext')).toBe('Dec 30–Jan 5 · Week 1');
		await fireEvent.click(screen.getByRole('button', { name: 'Previous issue date' }));
		await waitFor(() => expect(week.getAttribute('aria-valuetext')).toBe('Dec 23–29 · Week 1'));
	});

	it('skips empty days and reaches day 45 across the new year', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		store.issueDays = [Date.parse('2026-12-15') / 86400000];
		const days = frames('tp', REGIONAL);
		days.descriptor.step.values = [1, 2, 45];
		days.codes.fill(0, 4, 8);
		store.frames.mockResolvedValue(days);
		await shown();
		const day = (await screen.findByLabelText('Forecast day')) as HTMLInputElement;
		await waitFor(() => expect(day.max).toBe('1'));
		await fireEvent.click(screen.getByRole('button', { name: 'Next forecast day' }));
		expect(day.getAttribute('aria-valuetext')).toBe('Jan 29 · Init +45 days');
		expect(screen.queryByText('Play issue dates')).toBeNull();
		expect(screen.getByRole('region', { name: 'Map legend' }).textContent).toContain(
			'FuXi · 24-hour accumulated rainfall · Jan 29 · Init +45 days'
		);
		expect(screen.getByText('The final day may cover less than 24 hours.')).toBeTruthy();
	});

	it('reads another issue date when one is picked', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();

		const issues = await screen.findByLabelText('Forecast issued');
		await fireEvent.change(issues, { target: { value: '2026-06-01' } });
		await waitFor(() =>
			expect(screen.getByLabelText('Forecast day').getAttribute('aria-valuetext')).toBe(
				'Jun 2 · Init +1 day'
			)
		);
	});

	it('compares the same place and lead on each grid, with the selected model first', async () => {
		const other = fakeStore({ ...REGIONAL, lon0: 38.5, lat0: 9 });
		other.issueDays = [ISSUE_DAYS[1]];
		const days = frames('tp', other.grid);
		days.codes[0] = 255;
		days.codes[4] = 1;
		other.frames.mockResolvedValue(days);
		stores.openFieldStore.mockImplementation(async (url: string) =>
			url.endsWith('/aifs') ? other : store
		);
		api.getRainfallMapSources.mockResolvedValue([source('fuxi'), source('aifs')]);
		await shown();

		await screen.findByRole('region', { name: 'Map legend' });
		expect(other.frames).not.toHaveBeenCalled();
		const hover = (lng: number) =>
			maplibre.instances[0].emit('mousemove', { point: { x: lng, y: 9 }, lngLat: { lng, lat: 9 } });
		hover(38.5);
		await waitFor(() =>
			expect(tooltipRows()).toEqual([
				['FuXi', '38 mm'],
				['AIFS', '≥ 250 mm']
			])
		);
		expect(other.frames).toHaveBeenCalledWith('tp', 0);
		expect(
			within(screen.getByRole('tooltip')).getByText('24-hour accumulated rainfall')
		).toBeTruthy();
		expect(within(screen.getByRole('tooltip')).getByText('Jun 9 · Init +1 day')).toBeTruthy();
		hover(38);
		await waitFor(() =>
			expect(tooltipRows()).toEqual([
				['FuXi', '38 mm'],
				['AIFS', 'No data']
			])
		);
		hover(38.5);
		await fireEvent.click(screen.getByRole('button', { name: 'Next forecast day' }));
		await waitFor(() =>
			expect(tooltipRows()).toEqual([
				['FuXi', '38 mm'],
				['AIFS', '0.0 mm']
			])
		);
		expect(other.frames).toHaveBeenCalledTimes(1);
		expect(within(screen.getByRole('tooltip')).getByText('Jun 10 · Init +2 days')).toBeTruthy();

		const picker = await screen.findByLabelText('Model');
		await fireEvent.change(picker, { target: { value: 'aifs' } });
		await waitFor(() =>
			expect(tooltipRows()).toEqual([
				['AIFS', '0.0 mm'],
				['FuXi', '38 mm']
			])
		);
	});

	async function hoverGlobal(lng: number, wait = 200) {
		maplibre.instances[0].emit('mousemove', { point: { x: lng, y: 9 }, lngLat: { lng, lat: 9 } });
		await vi.advanceTimersByTimeAsync(wait);
	}

	it('reports no coverage outside a regional model on the globe, then loads it inside', async () => {
		store = fakeStore(WORLD);
		const regional = fakeStore(REGIONAL);
		api.getRainfallMapSources.mockResolvedValue([source('fuxi'), source('aifs')]);
		stores.openFieldStore.mockImplementation(async (url: string) =>
			url.endsWith('/aifs') ? regional : store
		);
		await shown();
		await screen.findByRole('region', { name: 'Map legend' });
		vi.useFakeTimers();
		try {
			await hoverGlobal(10);
			expect(tooltipRows()[1]).toEqual(['AIFS', 'No data']);
			expect(regional.frames).not.toHaveBeenCalled();
			await hoverGlobal(38);
			expect(tooltipRows()[1]).toEqual(['AIFS', '38 mm']);
		} finally {
			vi.useRealTimers();
		}
	});

	it('waits for the tile under the pointer and distinguishes a missing cell from a pending tile', async () => {
		store = fakeStore(WORLD);
		const other = fakeStore(WORLD);
		const west = frames('tp', REGIONAL);
		west.codes[3] = 0;
		const east = frames('tp', { ...REGIONAL, lon0: 39 });
		east.codes.fill(255);
		const pending = Promise.withResolvers<FieldFrames>();
		other.frames.mockResolvedValueOnce(west).mockReturnValueOnce(pending.promise);
		api.getRainfallMapSources.mockResolvedValue([source('fuxi'), source('aifs')]);
		stores.openFieldStore.mockImplementation(async (url: string) =>
			url.endsWith('/aifs') ? other : store
		);
		await shown();
		await screen.findByRole('region', { name: 'Map legend' });
		vi.useFakeTimers();
		try {
			await hoverGlobal(38);
			expect(tooltipRows()[1]).toEqual(['AIFS', '38 mm']);
			await hoverGlobal(38.5);
			expect(tooltipRows()[1]).toEqual(['AIFS', 'No data']);
			await hoverGlobal(39, 50);
			expect(tooltipRows()[1]).toEqual(['AIFS', 'Loading…']);
			await vi.advanceTimersByTimeAsync(200);
			expect(tooltipRows()[1]).toEqual(['AIFS', 'Loading…']);
			pending.resolve(east);
			await vi.advanceTimersByTimeAsync(0);
			expect(tooltipRows()[1]).toEqual(['AIFS', '≥ 250 mm']);
			expect(other.frames).toHaveBeenCalledTimes(2);
		} finally {
			vi.useRealTimers();
		}
	});

	it('reuses every model’s current tile when there are more models than cached stores', async () => {
		store = fakeStore(WORLD);
		const models = ['fuxi', 'aifs', 'graphcast', 'pangu', 'ifs'];
		api.getRainfallMapSources.mockResolvedValue(models.map(source));
		const other = fakeStore(WORLD);
		other.frames.mockResolvedValue(frames('tp', REGIONAL));
		stores.openFieldStore.mockImplementation(async (url: string) =>
			url.endsWith('/fuxi') ? store : other
		);
		await shown();
		await screen.findByRole('region', { name: 'Map legend' });
		vi.useFakeTimers();
		try {
			for (const lng of [38, 38.5, 38]) {
				await hoverGlobal(lng);
				expect(tooltipRows().map(([, reading]) => reading)).toEqual(models.map(() => '38 mm'));
			}
			expect(stores.openFieldStore).toHaveBeenCalledTimes(5);
			expect(other.frames).toHaveBeenCalledTimes(4);
		} finally {
			vi.useRealTimers();
		}
	});

	it('keeps weekly totals when a model fails or its daily totals arrive late', async () => {
		const pending = Promise.withResolvers<FieldFrames>();
		const other = fakeStore();
		const weeks = frames('tp_week', REGIONAL);
		weeks.codes.fill(255);
		other.frames.mockImplementation(async (name: string) =>
			name === 'tp' ? pending.promise : weeks
		);
		stores.openFieldStore.mockImplementation(async (url: string) => {
			if (url.endsWith('/graphcast')) throw new Error('Unavailable');
			return url.endsWith('/aifs') ? other : store;
		});
		api.getRainfallMapSources.mockResolvedValue([
			source('fuxi'),
			source('aifs'),
			source('graphcast')
		]);
		await shown();
		await screen.findByRole('region', { name: 'Map legend' });
		maplibre.instances[0].emit('mousemove', {
			point: { x: 38, y: 9 },
			lngLat: { lng: 38, lat: 9 }
		});
		await screen.findByText('38 mm');
		await screen.findByText('Loading…');
		await fireEvent.click(screen.getByText('By week'));
		await screen.findByText('≥ 1000 mm');
		expect(within(screen.getByRole('tooltip')).getByText('Jun 9–15 · Week 1')).toBeTruthy();
		expect(
			within(screen.getByRole('tooltip')).getByText('7-day accumulated rainfall')
		).toBeTruthy();
		pending.resolve(frames('tp', REGIONAL));
		await screen.findByText('152 mm');
		expect(screen.getByText('≥ 1000 mm')).toBeTruthy();
		expect(screen.getByText('No data')).toBeTruthy();
	});

	it('says so when the forecast has no rainfall to map', async () => {
		api.getRainfallMapSources.mockResolvedValue([]);
		await shown();

		await screen.findByText('This forecast has no rainfall to map.');
	});

	it('draws a whole-world forecast on the globe until the flat map is chosen', async () => {
		store = fakeStore(WORLD);
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();
		const map = maplibre.instances[0];

		await waitFor(() => expect(map.setProjection).toHaveBeenLastCalledWith({ type: 'globe' }));
		await fireEvent.click(screen.getByRole('button', { name: 'Flat map' }));

		expect(map.setProjection).toHaveBeenLastCalledWith({ type: 'mercator' });
	});
	it('says why when the forecast map could not be fetched', async () => {
		api.getRainfallMapSources.mockRejectedValue(new Error('The map service is down.'));
		await shown();

		await screen.findByText('The map service is down.');
		expect(screen.queryByText('This forecast has no rainfall to map.')).toBeNull();
	});

	it('draws the borders it opens with', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown({ regionId: 'ethiopia', initialView: { boundaries: ['adm1'] } });

		await waitFor(() => expect(api.getRegionBoundary).toHaveBeenCalledWith('ethiopia', 'adm1'));
	});

	it('reads nothing where the pointer is beside the globe', async () => {
		api.getRainfallMapSources.mockResolvedValue([source('fuxi')]);
		await shown();
		const map = maplibre.instances[0];
		await waitFor(() => expect(store.frames).toHaveBeenCalled());
		const place = { lng: 38.5, lat: 9 };

		map.emit('mousemove', { point: { x: 38.5, y: 9 }, lngLat: place });
		await screen.findByText(formatLatLon(9, 38.5));
		map.emit('mousemove', { point: { x: 300, y: 300 }, lngLat: place });

		await waitFor(() => expect(screen.queryByText(formatLatLon(9, 38.5))).toBeNull());
	});

	it('keeps the globe where the reader left it when a basemap or model is changed', async () => {
		stores.openFieldStore.mockImplementation(async () => (store = fakeStore({ ...WORLD })));
		api.getRainfallMapSources.mockResolvedValue([source('fuxi'), source('aifs')]);
		await shown();
		const map = maplibre.instances[0];
		await waitFor(() => expect(map.setProjection).toHaveBeenLastCalledWith({ type: 'globe' }));
		const framings = map.jumpTo.mock.calls.length + map.fitBounds.mock.calls.length;

		const basemap = screen.getByLabelText('Base map') as HTMLSelectElement;
		await fireEvent.change(basemap, { target: { value: basemap.options[1].value } });
		map.setProjection.mockClear();
		map.emit('style.load');
		expect(map.setProjection).toHaveBeenLastCalledWith({ type: 'globe' });

		await fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'aifs' } });
		await waitFor(() => expect(stores.openFieldStore).toHaveBeenCalledTimes(2));

		expect(map.setProjection).not.toHaveBeenCalledWith({ type: 'mercator' });
		expect(map.jumpTo.mock.calls.length + map.fitBounds.mock.calls.length).toBe(framings);
		expect(screen.getByLabelText('Forecast issued')).toBeTruthy();
	});
});
