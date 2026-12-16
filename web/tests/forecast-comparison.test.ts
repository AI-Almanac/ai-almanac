import { describe, expect, it, vi } from 'vitest';
import {
	gridLayout,
	gridView,
	unwrapRing,
	markerPosition,
	stackPerspective
} from '../src/lib/components/forecast-comparison/viewport';
import {
	windowIndices,
	baselineAt,
	onsetIssue
} from '../src/lib/components/forecast-comparison/fields';
import { DAILY_BINS, WEEKLY_BINS } from '../src/lib/onset';
import { LinkedMaps, coordinates } from '../src/lib/components/forecast-comparison/linkedMaps';
import type { Map as MapLibreMap } from 'maplibre-gl';
import type { BlendForecastData } from '../src/lib/api';

describe('linked forecast maps', () => {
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
		expect(gridLayout(23, 30, 3, 2)).toEqual({ columns: 1, width: 23 });
	});
	it('clips markers to the tilted map and shows them on a flat grid', () => {
		const { inset } = stackPerspective(0.45);
		const corner = { x: 5, y: 5 };
		expect(markerPosition(corner, 400, 200, inset)).toBeNull();
		expect(markerPosition(corner, 400, 200, 0)).toEqual({ x: 0.0125, y: 0.025 });
		expect(markerPosition({ x: 200, y: 100 }, 400, 200, inset)).toEqual({ x: 0.5, y: 0.5 });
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
			linked.layout(world, 0);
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
