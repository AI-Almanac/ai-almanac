import { describe, expect, it, vi } from 'vitest';
import { rotate, stackProjection } from '../src/lib/components/forecast-comparison/stack';
import {
	gridLayout,
	stackLayout,
	initialStackPitch,
	stackPerspective,
	gridView,
	unwrapRing,
	markerPosition
} from '../src/lib/components/forecast-comparison/viewport';
import {
	chronologicalIssues,
	chance,
	onsetGeometry,
	onsetPlane,
	rainfallPlane,
	pointIndices,
	pointValue,
	pointSeries,
	dailyAxis,
	rainAtPoint,
	rainWindow,
	windowIndices,
	baselineAt,
	onsetIssue
} from '../src/lib/components/forecast-comparison/fields';
import {
	cellSummary,
	pointSummary,
	summaryPlane,
	summaryBands,
	summarize
} from '../src/lib/components/forecast-comparison/diagnostics';
import { RAINFALL_OVERLAY } from '../src/lib/components/map-layers/overlays';
import type { Timeline } from '../src/lib/components/forecast-comparison/fields';
import { DAILY_BINS, WEEKLY_BINS } from '../src/lib/onset';
import { placeNames } from '../src/lib/components/forecast-comparison/placeNames';
import { LinkedMaps, coordinates } from '../src/lib/components/forecast-comparison/linkedMaps';
import type { Map as MapLibreMap } from 'maplibre-gl';
import type { BlendForecastData } from '../src/lib/api';

describe('linked forecast maps', () => {
	it('labels an island group once, inside the part with the most room', () => {
		const island = (x: number, size: number) => [
			[
				[x, 0],
				[x + size, 0],
				[x + size, size],
				[x, size],
				[x, 0]
			]
		];
		const result = placeNames({
			type: 'FeatureCollection',
			features: [
				{
					type: 'Feature',
					properties: { shapeName: 'Islands' },
					geometry: { type: 'MultiPolygon', coordinates: [island(2, 1), island(10, 4)] }
				},
				{
					type: 'Feature',
					properties: { ADM2_EN: 'District' },
					geometry: { type: 'Polygon', coordinates: island(2, 0.5) }
				},
				{
					type: 'Feature',
					properties: {},
					geometry: { type: 'Polygon', coordinates: island(14, 1) }
				}
			]
		});
		expect(result.features.map((f) => f.properties?.name)).toEqual(['Islands', 'District']);
		expect(result.features[0].geometry.coordinates).toEqual([12, 2]);
		expect(result.features[0].properties?.minZoom).toBeLessThan(
			result.features[1].properties?.minZoom
		);
	});
	const world = gridView({ lon0: 0, lat0: -90, dlon: 1, dlat: 1, nx: 360, ny: 181 });
	it('keeps country boundaries crossing the date line on the nearest world copy', () => {
		expect(
			unwrapRing([
				[179, -16],
				[-180, -16],
				[-179, -16]
			])
		).toEqual([
			[179, -16],
			[180, -16],
			[181, -16]
		]);
	});
	it('fits larger maps in two rows when there is height to spare', () => {
		const layout = gridLayout(73, 37.75, 3, 2);
		expect(layout.columns).toBe(2);
		expect(layout.width).toBeGreaterThan(30);
		expect(gridLayout(90, 20, 3, 2).columns).toBe(3);
	});
	it.each([
		[20, 14, 4, 1.1],
		[20, 14, 5, 1.1],
		[24, 18, 3, 2],
		[31, 19, 5, 1.15],
		[70, 36, 4, 2],
		[50, 20, 1, 1.15],
		[80, 26, 7, 2]
	])('fits all maps and captions in %s × %s rem (%s panels)', (width, height, count, aspect) => {
		const stack = stackLayout(width, height, count, aspect);
		expect(stack.width).toBeGreaterThan(0);
		expect(stack.height).toBeGreaterThan(0);
		expect(stack.width + stack.caption).toBeLessThanOrEqual(width + 1e-6);
		expect(stack.height * count + (count - 1) * stack.gap).toBeLessThanOrEqual(height + 1e-6);
		const grid = gridLayout(width, height, count, aspect);
		const rows = Math.ceil(count / grid.columns);
		expect(grid.width).toBeGreaterThan(0);
		expect(grid.height).toBeGreaterThan(0);
		expect(grid.width * grid.columns + (grid.columns - 1) * grid.gap).toBeLessThanOrEqual(
			width + 1e-6
		);
		expect((grid.height + grid.caption) * rows + (rows - 1) * grid.gap).toBeLessThanOrEqual(
			height + 1e-6
		);
		if (count === 4) expect(grid.columns).toBe(2);
	});
	it('uses the space alongside a wide stack while leaving room for the readings', () => {
		const wide = stackLayout(59, 31, 4, 2);
		const narrow = stackLayout(22, 31, 4, 2);
		expect(wide.width).toBeGreaterThan(45);
		expect(wide.width + wide.caption).toBeLessThanOrEqual(59);
		expect(narrow.width + narrow.caption).toBeCloseTo(22);
		expect(initialStackPitch(wide.width, wide.height)).toBeGreaterThan(
			initialStackPitch(narrow.width, narrow.height)
		);
	});
	it('rotates through north and keeps the stack face up', () => {
		expect(rotate({ yaw: 175, pitch: 70 }, 10, 45)).toEqual({ yaw: -175, pitch: 82 });
		expect(rotate({ yaw: 0, pitch: 70 }, -20, -60)).toEqual({ yaw: -20, pitch: 38 });
	});
	it.each([
		[0, 74],
		[35, 58],
		[-65, 80],
		[180, 45],
		[90, 38]
	])('projects pins and picks the same point at yaw %s and pitch %s', (yaw, pitch) => {
		const layout = { width: 45, height: 7, gap: 0.5 };
		const projection = stackProjection(layout, 4, 74, { yaw, pitch });
		const pin = { x: 0.61, y: 0.47 };
		const p = projection.marker(pin);
		if (!yaw) {
			expect(p.x).toBeCloseTo(pin.x);
			expect(p.y).toBeCloseTo(pin.y);
		}
		const point = projection.hit({
			x: p.x * layout.width,
			y: p.y * layout.height + projection.offset(0)
		});
		expect(point?.x).toBeCloseTo(pin.x);
		expect(point?.y).toBeCloseTo(pin.y);
		expect(
			projection.onPin(
				{
					x: p.x * layout.width + 0.05,
					y: p.y * layout.height + projection.offset(0) + 3 * projection.step
				},
				p
			)
		).toBe(true);
		expect(projection.hit({ x: 0, y: 0 })).toBeNull();
	});
	it('clips the linked point at the sloping edges only in perspective', () => {
		const { inset } = stackPerspective(73);
		expect(markerPosition({ x: 30, y: 5 }, 400, 200, inset)).toBeNull();
		expect(markerPosition({ x: 30, y: 190 }, 400, 200, inset)).toEqual({ x: 0.075, y: 0.95 });
		expect(stackPerspective(0)).toEqual({ inset: 0, pitch: 0, compression: 1 });
	});
	it('uses one row in a short landscape viewport', () => {
		const grid = gridLayout(48, 8, 4, 1.05);
		expect(grid.columns).toBe(4);
		expect(grid.height + grid.caption).toBeLessThanOrEqual(8);
	});
	it('keeps pins near corners and hides pins outside the visible map', () => {
		expect(markerPosition({ x: 5, y: 5 }, 400, 200)).toEqual({ x: 0.0125, y: 0.025 });
		expect(markerPosition({ x: 200, y: 100 }, 400, 200)).toEqual({ x: 0.5, y: 0.5 });
		expect(markerPosition({ x: -1, y: 100 }, 400, 200)).toBeNull();
		expect(markerPosition({ x: 200, y: 201 }, 400, 200)).toBeNull();
	});
	it('projects a pin onto the nearest world across the date line', () => {
		const map = { getCenter: () => ({ lng: 179 }) } as MapLibreMap;
		expect(coordinates(map, { lon: -177, lat: -18 })).toEqual([183, -18]);
	});
	it('allows any map to lead, ignoring echoes and startup movements as more maps join', () => {
		let frame: FrameRequestCallback;
		vi.stubGlobal('requestAnimationFrame', (fn: FrameRequestCallback) => {
			frame = fn;
			return 1;
		});
		vi.stubGlobal('cancelAnimationFrame', vi.fn());
		try {
			const linked = new LinkedMaps(vi.fn());
			function join() {
				let move = () => {};
				const jumpTo = vi.fn(() => move());
				const map = {
					off: vi.fn(),
					on: (_: string, callback: () => void) => {
						move = callback;
					},
					getCenter: () => ({ lng: 174, lat: 25 }),
					getZoom: () => 2,
					getContainer: () => ({ clientWidth: 512 }),
					cameraForBounds: () => undefined,
					resize: vi.fn(),
					setMinZoom: vi.fn(),
					jumpTo
				};
				const disconnect = linked.connect(map as unknown as MapLibreMap);
				return { move, jumpTo, disconnect };
			}
			const first = join();
			const second = join();
			linked.layout(world);
			frame!(0);
			second.move();
			expect(first.jumpTo).toHaveBeenLastCalledWith({ center: [174, 25], zoom: 2, pitch: 0 });
			expect(second.jumpTo).toHaveBeenCalledTimes(1);
			const third = join();
			third.move();
			expect(first.jumpTo).toHaveBeenCalledTimes(2);
			frame!(0);
			expect(third.jumpTo).toHaveBeenCalledWith({ center: [174, 25], zoom: 2, pitch: 0 });
			third.disconnect();
			first.move();
			expect(third.jumpTo).toHaveBeenCalledTimes(1);
		} finally {
			vi.unstubAllGlobals();
		}
	});
	it('keeps the selected day in view, including both ends of the horizon', () => {
		expect(windowIndices(WEEKLY_BINS, 3)).toEqual([0, 1, 2, 3, 4]);
		expect(windowIndices(DAILY_BINS, 0)).toEqual([0, 1, 2, 3, 4]);
		expect(windowIndices(DAILY_BINS, 17)).toEqual([15, 16, 17, 18, 19]);
		expect(windowIndices(DAILY_BINS, 28)).toEqual([24, 25, 26, 27, 28]);
	});
});

describe('onset data alignment', () => {
	const date = '2026-12-10';
	it('keeps probabilities and climatology with their issues when ordering the calendar', () => {
		const point = {
			lat: 1,
			lon: 2,
			probs: [[0.6], [0.7], [0.1]],
			climatology: [null, [0.4], [0.2]]
		};
		const ordered = chronologicalIssues({
			...data,
			issue_dates: ['2025-06-02', '2025-06-03', '2025-06-01'],
			points: [point]
		});
		expect(ordered.issue_dates).toEqual(['2025-06-01', '2025-06-02', '2025-06-03']);
		expect(ordered.points[0].probs).toEqual([[0.1], [0.6], [0.7]]);
		expect(ordered.points[0].climatology).toEqual([[0.2], null, [0.4]]);
	});
	const data: BlendForecastData = {
		issue_dates: [date],
		points: [
			{ id: 'A', lon: 39, lat: 9, probs: [[0, 0.3, 0.4, 0.2, 0.1]] },
			{ id: 'B', lon: 40, lat: 9, probs: [[0, 0, 0, 0, 0]] }
		],
		region_id: null,
		onset_definition: null,
		onset_threshold: null,
		region_name: null,
		available_views: []
	};
	it('matches the same issue and location when weekly results differ in order and coverage', () => {
		const reference = {
			...data,
			issue_dates: ['2026-12-09', date],
			points: [
				{ ...data.points[1], climatology: [[0.9], null] },
				{ ...data.points[0], climatology: [[0.5], [0.2, 0.1, 0.1, 0.1, 0.1]] }
			]
		};
		expect(baselineAt(data, date, reference)).toEqual([[0.2, 0.1, 0.1, 0.1, 0.1], null]);
		expect(baselineAt(data, date)).toEqual([null, null]);
	});
	it('keeps an offscreen pin on the same place across reordered blends and new windows', () => {
		const plane = (points: BlendForecastData['points']) => {
			const source = { ...data, points };
			return onsetPlane(
				'Sample',
				false,
				onsetGeometry(source, { dx: 1, dy: 1 }, null),
				onsetIssue(source, date, [])!,
				1,
				1,
				false
			);
		};
		const main = plane(data.points);
		const blends = [main, plane([...data.points].reverse())];
		const pin = { lat: 9, lon: 39 };
		const hits = [
			{ ...pin, key: 'A' },
			{ ...pin, key: 'A' }
		];
		expect(pointIndices(blends, pin, hits, true)).toEqual([0, 1]);
		const windows = Array(5).fill(main);
		const indices = pointIndices(windows, pin, hits, true);
		expect(indices.map((i) => pointValue(main, pin, i))).toEqual(Array(5).fill(0.3));
		expect(pointIndices([plane([data.points[1]])], pin, hits, true)).toEqual([undefined]);
		expect(pointIndices(blends, { ...pin, lon: 40 }, hits, true)).toEqual([undefined, undefined]);
	});
	it('distinguishes a zero chance from a missing issue or a missing cell', () => {
		const issue = onsetIssue(data, date, [null, null])!;
		expect(issue[0].probs?.[0]).toBe(0);
		expect(issue[1].probs).toBeNull();
		expect(onsetIssue(data, '2026-12-09', [null, null])).toBeNull();
	});
});

describe('linked point series and comparison map', () => {
	const time: Timeline = {
		kind: 'rainfall',
		unit: 'day',
		steps: [1, 2, 3],
		labels: ['Jun 1', 'Jun 2', 'Jun 3'],
		index: 0,
		cumulative: false
	};
	function rain(lon0: number, codes: number[]) {
		return rainfallPlane(
			'Sample',
			false,
			{
				descriptor: {
					name: 'tp',
					label: 'Rainfall',
					units: 'mm',
					kind: 'scalar',
					display: { colormap: 'rain', smooth: false },
					encoding: { dtype: 'uint8', min: 0, max: 254, transform: 'linear' },
					step: { unit: 'day', values: [1, 3] }
				},
				grid: { nx: 3, ny: 1, lon0, lat0: 0, dlon: 1, dlat: 1 },
				steps: 2,
				codes: new Uint8Array([...codes, 8, 0, 5])
			},
			0,
			RAINFALL_OVERLAY,
			{ smooth: false, opacity: 1 }
		);
	}
	it('plots the same calendar days across a missing model, a partial forecast and different grids', () => {
		const models = [rain(1, [9, 2, 2]).series, rain(0, [2, 4, 12]).series, null].map(
			(frames, i) => ({
				frames,
				load: () => {},
				source: { model_id: String(i), url: '', variables: ['tp'] }
			})
		);
		const { steps, labels } = dailyAxis({ issue: '2026-05-29', models });
		expect(labels).toEqual(['May 30', 'May 31', 'Jun 1']);
		expect(models.map((m) => rainAtPoint(m.frames, { lon: 1, lat: 0 }, steps))).toEqual([
			[8, null, 7],
			[3, null, null],
			[null, null, null]
		]);
	});
	it('links daily rainfall to the onset week, cumulative dates and the forecast horizon', () => {
		const week: Timeline = { ...time, kind: 'blends', unit: 'week', index: 1 };
		const selection = rainWindow(week, 28);
		expect(selection).toMatchObject({ start: 7, end: 14, focus: 7 });
		expect([0, 6, 7, 13, 14, 27].map(selection.period)).toEqual([0, 0, 1, 1, 2, 3]);
		expect(rainWindow({ ...week, cumulative: true }, 28)).toMatchObject({
			start: 0,
			end: 14,
			focus: 13
		});
		expect(rainWindow({ ...week, index: 4 }, 28).focus).toBe(-1);
		expect(rainWindow({ ...week, index: 3 }, 15).focus).toBe(-1);
		expect(rainWindow({ ...week, unit: 'day', index: 6 }, 15)).toMatchObject({
			start: 6,
			end: 7,
			focus: 6
		});
	});
	it('keeps missing lead dates as gaps in the selected point chart', () => {
		expect(pointSeries(rain(0, [2, 3, 4]), { lon: 0, lat: 0 }, undefined, time)).toEqual([
			1,
			null,
			7
		]);
	});
	it('counts threshold ties, aligning rainfall by coordinates and excluding missing cells', () => {
		const planes = [rain(0, [11, 11, 13]), rain(1, [11, 4, 11])];
		const result = summaryPlane(planes, 'Agreement', 10, summaryBands(time, 'Agreement', 2), null);
		// Code 0 means missing. The first class (no votes) has code 1.
		expect(Array.from(result.rainfall!.frames.codes)).toEqual([0, 3, 2]);
		const range = summaryPlane(planes, 'Range', 10, summaryBands(time, 'Range', 2), null);
		expect(Array.from(range.rainfall!.frames.codes)).toEqual([0, 1, 4]);
		expect(summarize([10, null], 'Agreement', 10)).toBeNull();
	});
	it('maps mixed resolutions on the finest grid and distinguishes cell readings from the pin', () => {
		const coarse = rain(0, [11, 31, 11]);
		const fine = rain(0, [11, 21, 11]);
		const grid = fine.rainfall!.frames.grid;
		grid.dlon = grid.dlat = 0.25;
		for (const planes of [
			[coarse, fine],
			[fine, coarse]
		]) {
			for (const measure of ['Range', 'Agreement'] as const) {
				const bands = summaryBands(time, measure, 2);
				const map = summaryPlane(planes, measure, 15, bands, null).rainfall!.frames;
				expect(map.grid).toEqual(grid);
				const at = (lon: number) => cellSummary(planes, map.grid, { lon, lat: 0 }, measure, 15);
				expect(at(0.25)).toBe(measure === 'Range' ? 10 : 1);
				expect(map.codes[1]).toBe(measure === 'Range' ? 5 : 2);
				// At 0.45° the coarse grid reads 10 mm, but the 0.5° map cell samples 30 mm.
				expect(at(0.45)).toBe(measure === 'Range' ? 20 : 1);
				expect(map.codes[2]).toBe(measure === 'Range' ? 6 : 2);
				const values = planes.map((p) => pointValue(p, { lon: 0.45, lat: 0 }, undefined));
				expect(pointSummary(planes, values, measure, 15)).toBe(0);
			}
		}
	});
	it('withholds ranges for capped rainfall while still counting threshold crossings', () => {
		const planes = [rain(0, [255, 255, 254]), rain(0, [255, 11, 254])];
		const range = summaryPlane(planes, 'Range', 10, summaryBands(time, 'Range', 2), null);
		expect([...range.rainfall!.frames.codes]).toEqual([0, 0, 1]);
		const votes = summaryPlane(planes, 'Agreement', 10, summaryBands(time, 'Agreement', 2), null);
		expect([...votes.rainfall!.frames.codes]).toEqual([3, 3, 3]);
		expect(pointSummary(planes, [254, 254], 'Range', 10)).toBeNull();
		expect(pointSummary(planes, [254, 10], 'Range', 10)).toBeNull();
		expect(pointSummary(planes, [253, 253], 'Range', 10)).toBe(0);
		expect(pointSummary(planes, [254, 10], 'Agreement', 10)).toBe(2);
	});
	it('traces the exterior of connected wet cells and isolates a selected source', () => {
		const planes = [rain(0, [11, 11, 1]), rain(0, [1, 1, 11])];
		const trace = summaryPlane(planes, 'Contours', 10, summaryBands(time, 'Contours', 2), 0).lines!;
		expect(trace.features).toHaveLength(1);
		const segments = trace.features[0].geometry.coordinates;
		expect(segments.length).toBeGreaterThan(0);
		expect(segments.some(([a, b]) => a[0] === 0.5 && b[0] === 0.5)).toBe(false);
	});
	it('compares matching locations even if their order differs, keeping climatology out of the vote', () => {
		function source(values: number[], lons: number[], reference = false) {
			const data = { points: lons.map((lon) => ({ lon, lat: 20 })) } as BlendForecastData;
			const geometry = onsetGeometry(data, { dx: 1, dy: 1 }, null);
			return onsetPlane(
				'Sample',
				false,
				geometry,
				values.map((value) => ({ passed: false, probs: [value] })),
				0,
				1,
				false,
				false,
				reference
			);
		}
		const planes = [
			source([0.5, 0.3], [70, 71]),
			source([0.2, 0.7], [71, 70]),
			source([0.9, 0.9], [70, 71], true)
		];
		const bands = summaryBands({ kind: 'blends', unit: 'week' }, 'Agreement', 2);
		expect(summaryPlane(planes, 'Agreement', 0.5, bands, null).onset?.values).toEqual([2, 0]);
	});
	it('does not redistribute earlier climatological probability over future weeks', () => {
		const row = { passed: false, probs: [0.1, 0.2, 0.3, 0.15, 0.05] };
		expect(chance(row, 3, true)).toBeCloseTo(0.75);
		expect(chance(row, 3, false)).toBe(0.15);
		expect(chance({ ...row, passed: true }, 3, true)).toBeNull();
	});
});
