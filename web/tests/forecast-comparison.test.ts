import { describe, expect, it } from 'vitest';
import {
	gridLayout,
	gridView,
	locate,
	project,
	zoomAround,
	zoomTo
} from '../src/lib/components/forecast-comparison/viewport';
import {
	unwrapRing,
	windowIndices,
	baselineAt,
	onsetIssue
} from '../src/lib/components/forecast-comparison/fields';
import { DAILY_BINS, WEEKLY_BINS } from '../src/lib/onset';
import type { BlendForecastData } from '../src/lib/api';

describe('linked forecast maps', () => {
	const world = gridView({ lon0: 0, lat0: -90, dlon: 1, dlat: 1, nx: 360, ny: 181 });
	it('fits larger maps in two rows when there is height to spare', () => {
		const layout = gridLayout(73, 37.75, 3, 2);
		expect(layout.columns).toBe(2);
		expect(layout.width).toBeGreaterThan(30);
		expect(gridLayout(90, 20, 3, 2).columns).toBe(3);
		expect(gridLayout(23, 30, 3, 2)).toEqual({ columns: 1, width: 23 });
	});
	it.each([0, 0.65])('zooms about the pointer across the date line at depth %s', (depth) => {
		const view = zoomTo(world, { lon: 179, lat: -16 }, 4);
		const anchor = { lon: -177, lat: -18 };
		const before = project(view, anchor, depth)!;
		const after = project(zoomTo(world, zoomAround(view, anchor, 2), 8), anchor, depth)!;
		expect(after.x).toBeCloseTo(before.x);
		expect(after.y).toBeCloseTo(before.y);
	});
	it.each([0, 0.3, 0.65])('keeps the same point across the date line at depth %s', (depth) => {
		const view = zoomTo(world, { lon: 179, lat: -16 }, 8);
		const place = { lon: -177, lat: -18 };
		const point = project(view, place, depth)!;
		expect(point.x).toBeGreaterThan(0.5);
		const found = locate(view, point, depth)!;
		expect(found.lon).toBeCloseTo(place.lon);
		expect(found.lat).toBeCloseTo(place.lat);
		expect(project(view, { lon: 0, lat: 0 }, depth)).toBeNull();
	});
	it('ignores clicks in the empty corners above a tilted plane', () => {
		expect(locate(world, { x: 0.005, y: 0.005 }, 0.45)).toBeNull();
	});
	it('avoids a line across the whole world at the Fiji coast', () => {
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
	it('limits a regional zoom to the forecast coverage', () => {
		const view = zoomTo({ lon: 39, lat: 9, width: 10, height: 8 }, { lon: 50, lat: 18 }, 2);
		expect(view).toEqual({ lon: 41.5, lat: 11, width: 5, height: 4 });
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
	it('distinguishes a zero chance from a missing issue or a missing cell', () => {
		const issue = onsetIssue(data, date, [null, null])!;
		expect(issue[0].probs?.[0]).toBe(0);
		expect(issue[1].probs).toBeNull();
		expect(onsetIssue(data, '2026-12-09', [null, null])).toBeNull();
	});
});
