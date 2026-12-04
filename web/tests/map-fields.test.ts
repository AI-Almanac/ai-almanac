import { describe, expect, it } from 'vitest';
import {
	MapStoreError,
	decodeCode,
	parseDescriptor,
	robustMax,
	stepHasData,
	valueAt,
	type FieldFrames
} from '../src/lib/map-fields/fieldStore';
import { advance } from '../src/lib/map-fields/playback.svelte';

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

describe('scale and coverage', () => {
	it('tops the scale where most cells lie, not at the one extreme cell', () => {
		expect(robustMax(frames(), 0.8)).toBeCloseTo(decodeCode(128, frames().descriptor.encoding)!);
	});

	it('knows which steps have data', () => {
		const shown = frames();
		shown.codes.fill(0, 6);
		expect(stepHasData(shown, 0)).toBe(true);
		expect(stepHasData(shown, 1)).toBe(false);
	});
});

describe('parseDescriptor', () => {
	it('refuses an encoding it cannot decode', () => {
		const odd = { ...RAINFALL, encoding: { ...RAINFALL.encoding, transform: 'log' } };
		expect(() => parseDescriptor('tp', odd)).toThrow(MapStoreError);
	});
});

describe('playback', () => {
	it('moves at its rate and wraps from the last step to the first', () => {
		expect(advance(0, 500, 2, 5)).toBe(1);
		expect(advance(3.5, 500, 2, 5)).toBeCloseTo(0.5);
	});

	it('stays put when there is nothing to play', () => {
		expect(advance(0, 1000, 2, 1)).toBe(0);
	});
});
