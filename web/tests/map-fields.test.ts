import { describe, expect, it } from 'vitest';
import {
	MapStoreError,
	decodeCode,
	parseDescriptor,
	valueAt,
	wrapsLongitude,
	type FieldFrames,
	type RegularGrid
} from '../src/lib/map-fields/fieldStore';
import { frameCache } from '../src/lib/map-fields/frameCache';
import { worldCopies } from '../src/lib/map-fields/FieldLayer';
import { advance, availableLoop, selectedRange } from '../src/lib/map-fields/playback.svelte';

const RAINFALL = {
	label: 'Daily rainfall',
	units: 'mm/day',
	kind: 'scalar',
	encoding: { dtype: 'uint8', transform: 'sqrt', min: 0, max: 250, nodata: 0 },
	display: { colormap: 'rainfall', smooth: true },
	step: { unit: 'day', values: [1, 2] }
};

/** Two steps on a 3 × 2 grid (lon 38–39, lat 8.5–9): step 0 all code 128, step 1 empty but one cell. */
function frames(): FieldFrames {
	const codes = new Uint8Array(2 * 3 * 2);
	codes.fill(128, 0, 6);
	codes[6 + 4] = 255;
	return {
		descriptor: parseDescriptor('tp', RAINFALL),
		grid: { lon0: 38, lat0: 8.5, dlon: 0.5, dlat: 0.5, nx: 3, ny: 2 },
		codes,
		steps: 2
	};
}

describe('decoding', () => {
	it('matches the server encoding at both ends and in the middle', () => {
		const enc = parseDescriptor('tp', RAINFALL).encoding;
		expect(decodeCode(1, enc)).toBe(0);
		expect(decodeCode(255, enc)).toBe(250);
		expect(decodeCode(128, enc)).toBeCloseTo((127 / 254) ** 2 * 250, 6);
	});

	it('treats code 0 as no data', () => {
		expect(decodeCode(0, parseDescriptor('tp', RAINFALL).encoding)).toBeNull();
	});
});

describe('valueAt', () => {
	it('reads the cell a point falls in', () => {
		expect(valueAt(frames(), 38.6, 9.1, 1)).toBe(250);
	});

	it('is empty outside the grid and where a cell has no data', () => {
		expect(valueAt(frames(), 40, 9, 0)).toBeNull();
		expect(valueAt(frames(), 38, 8.5, 1)).toBeNull();
	});
});

const GLOBAL_GRID: RegularGrid = {
	lon0: -180,
	lat0: -90,
	dlon: 0.25,
	dlat: 0.25,
	nx: 1440,
	ny: 721
};

/** One step of a global grid whose westernmost column reads code 255 and the rest code 2. */
function globalFrames(): FieldFrames {
	const { nx, ny } = GLOBAL_GRID;
	const codes = new Uint8Array(nx * ny).fill(2);
	for (let j = 0; j < ny; j++) codes[j * nx] = 255;
	return { descriptor: parseDescriptor('tp', RAINFALL), grid: GLOBAL_GRID, codes, steps: 1 };
}

describe('grids round the globe', () => {
	it('knows a 0.25° grid of 1440 columns goes round the globe and a regional box does not', () => {
		expect(wrapsLongitude(GLOBAL_GRID)).toBe(true);
		expect(wrapsLongitude(frames().grid)).toBe(false);
	});

	it('reads the cells either side of the antimeridian', () => {
		const shown = globalFrames();
		expect(valueAt(shown, -179.9, 0, 0)).toBe(250);
		expect(valueAt(shown, 179.9, 0, 0)).toBe(250);
		expect(valueAt(shown, 179.5, 0, 0)).not.toBe(250);
	});

	it('reads longitudes given as 0–360', () => {
		const shown = globalFrames();
		expect(valueAt(shown, 180.05, 0, 0)).toBe(250);
		expect(valueAt(shown, 270, 0, 0)).toBe(valueAt(shown, -90, 0, 0));
	});

	it('reads a regional grid the same on every copy of the world, and nothing beside it', () => {
		expect(valueAt(frames(), 38 + 360, 9, 0)).toBe(valueAt(frames(), 38, 9, 0));
		expect(valueAt(frames(), 38 - 360, 9, 0)).not.toBeNull();
		expect(valueAt(frames(), 38 - 1.5, 9, 0)).toBeNull();
	});

	it('draws on every copy of the world a zoomed-out view shows', () => {
		expect(worldCopies(-100, 100)).toEqual([0]);
		expect(worldCopies(-500, 600)).toEqual([-1, 0, 1, 2]);
		expect(worldCopies(170, 200)).toEqual([0, 1]);
	});
});

describe('frame cache', () => {
	const MB = 1024 * 1024;

	function counted() {
		const loads: string[] = [];
		const cache = frameCache<Uint8Array>(3 * MB, (bytes) => bytes.byteLength);
		const get = (key: string, size = MB) =>
			cache.get(key, async () => {
				loads.push(key);
				return new Uint8Array(size);
			});
		return { get, loads };
	}

	it('drops the least recently used frames once past its byte budget', async () => {
		const { get, loads } = counted();
		for (const key of ['a', 'b', 'c', 'd']) await get(key);
		await get('d');
		await get('b');
		expect(loads).toEqual(['a', 'b', 'c', 'd']);
		await get('a');
		expect(loads).toEqual(['a', 'b', 'c', 'd', 'a']);
	});

	it('keeps a recently read frame over an older one', async () => {
		const { get, loads } = counted();
		for (const key of ['a', 'b', 'c']) await get(key);
		await get('a');
		await get('d');
		await get('a');
		await get('b');
		expect(loads).toEqual(['a', 'b', 'c', 'd', 'b']);
	});

	it('keeps the frame just read even when it alone is over budget', async () => {
		const { get, loads } = counted();
		await get('small');
		await get('huge', 5 * MB);
		await get('huge');
		await get('small');
		expect(loads).toEqual(['small', 'huge', 'small']);
	});

	it('reads a frame again after a failed read', async () => {
		const cache = frameCache<Uint8Array>(MB, (bytes) => bytes.byteLength);
		await expect(cache.get('a', () => Promise.reject(new Error('offline')))).rejects.toThrow();
		await expect(cache.get('a', async () => new Uint8Array(1))).resolves.toHaveLength(1);
	});
});

describe('parseDescriptor', () => {
	it('refuses an encoding it cannot decode', () => {
		const odd = { ...RAINFALL, encoding: { ...RAINFALL.encoding, transform: 'log' } };
		expect(() => parseDescriptor('tp', odd)).toThrow(MapStoreError);
	});
});

describe('playback', () => {
	it('defaults to the full rollout and follows its length after restoring both endpoints', () => {
		expect(availableLoop(null, [1, 2, 3])).toEqual({ start: 0, end: 2 });
		const range = selectedRange({ start: 0, end: 2 }, [1, 2, 4]);
		expect(availableLoop(range, [1, 2, 3, 4, 5])).toEqual({ start: 0, end: 4 });
		expect(availableLoop(range, [1])).toBeNull();
		expect(availableLoop(range, [])).toBeNull();
	});

	it('clips trimmed bounds to the available days and uses the full range if fewer than two overlap', () => {
		const loop = selectedRange({ start: 1, end: 2 }, [1, 2, 4, 5]);
		expect(availableLoop(loop, [1, 2, 3, 4, 5])).toEqual({ start: 1, end: 3 });
		expect(availableLoop(loop, [1, 3, 4, 5])).toEqual({ start: 1, end: 2 });
		expect(availableLoop(loop, [1, 2])).toEqual({ start: 0, end: 1 });
	});

	it('gives each step its full interval, including the last step before the wrap', () => {
		expect(advance(0, 500, 0.5, 5)).toBe(1);
		expect(advance(3.5, 1500, 1.5, 5)).toBeCloseTo(4.5);
		expect(advance(4.5, 1500, 1.5, 5)).toBeCloseTo(0.5);
		expect(advance(0, -5, 1.5, 5)).toBe(0);
	});

	it('stays put when there is nothing to play', () => {
		expect(advance(0, 1000, 2, 1)).toBe(0);
	});
});
