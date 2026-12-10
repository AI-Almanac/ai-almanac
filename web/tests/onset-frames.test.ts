/**
 * Onset map frames: one lead bin stacked across issue dates for playback, with
 * cells whose onset has passed left empty, and the colours the field layer draws.
 */
import { describe, expect, it } from 'vitest';

import type { FieldFrames } from '../src/lib/map-fields/fieldStore';
import { parseDescriptor } from '../src/lib/map-fields/fieldStore';
import { colourBytes } from '../src/lib/map-fields/FieldLayer';
import { binAcrossIssues, muteCells, storeIssueOrder } from '../src/lib/map-fields/onsetFrames';

const descriptor = parseDescriptor('onset_prob', {
	label: 'Chance of onset',
	units: 'probability',
	encoding: { dtype: 'uint8', transform: 'linear', min: 0, max: 1 },
	display: { colormap: 'plasma', smooth: false },
	step: { unit: 'week', values: [1, 2, 3], open_ended: true }
});

/** A 2 x 1 grid whose code at bin b of issue i is 10 * i + b + 1. */
function issueFrames(issue: number): FieldFrames {
	const codes = new Uint8Array(3 * 2);
	for (let bin = 0; bin < 3; bin++) codes.fill(10 * issue + bin + 1, bin * 2, bin * 2 + 2);
	return {
		descriptor,
		grid: { lon0: 70, lat0: 10, dlon: 2, dlat: 2, nx: 2, ny: 1 },
		codes,
		steps: 3
	};
}

describe('onset frames', () => {
	it('finds each issue date in the store, wherever the store keeps it', () => {
		// 2026-06-01 and 2026-06-04 as days since 1970-01-01
		expect(storeIssueOrder([20608, 20605], ['2026-06-01', '2026-06-04', '2026-06-08'])).toEqual([
			1, 0, -1
		]);
	});

	it('stacks one lead bin so each frame is the next issue date', () => {
		const stacked = binAcrossIssues([issueFrames(0), issueFrames(1), issueFrames(2)], 1);

		expect(stacked.steps).toBe(3);
		expect([...stacked.codes]).toEqual([2, 2, 12, 12, 22, 22]);
	});

	it('refuses a lead bin the store does not have', () => {
		expect(() => binAcrossIssues([issueFrames(0)], 3)).toThrow(RangeError);
	});

	it('mutes a cell only on the issue dates its onset has passed, keeping its value', () => {
		const stacked = binAcrossIssues([issueFrames(0), issueFrames(1)], 0);

		const muted = muteCells(stacked, [{ frame: 1, lat: 10, lon: 72 }]);
		const again = muteCells(muted, [{ frame: 0, lat: 10, lon: 70 }]);

		expect([...muted.muted!]).toEqual([0, 0, 0, 1]);
		expect([...again.muted!]).toEqual([1, 0, 0, 1]);
		expect([...again.codes]).toEqual([1, 1, 11, 11]);
		expect(stacked.muted).toBeUndefined();
	});
});

describe('field layer colours', () => {
	it('reads hex and rgb() colours alike', () => {
		expect(colourBytes('#0d0887')).toEqual([13, 8, 135]);
		expect(colourBytes('rgb(13, 8, 135)')).toEqual([13, 8, 135]);
	});

	it('refuses a colour it cannot draw', () => {
		expect(() => colourBytes('plasma')).toThrow();
	});
});
