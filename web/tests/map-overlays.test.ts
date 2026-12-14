import { describe, expect, it } from 'vitest';

import {
	RAINFALL_OVERLAY,
	availableOverlays,
	fillView,
	leadFrame,
	overlayLead,
	sourcesWith,
	windowPlaybackFrame
} from '../src/lib/components/map-layers/overlays';
import type { RainfallMapSource } from '../src/lib/api';
import type { FieldFrames } from '../src/lib/map-fields/fieldStore';
import { DAILY_BINS, WEEKLY_BINS } from '../src/lib/onset';

/** One cell per step, holding a value unless the step is listed as `empty`. */
function framesWithSteps(values: number[], empty: number[] = []): FieldFrames {
	const codes = new Uint8Array(values.map((_, frame) => (empty.includes(frame) ? 0 : 100)));
	return {
		descriptor: { step: { values } },
		grid: { lon0: 0, lat0: 0, dlon: 1, dlat: 1, nx: 1, ny: 1 },
		codes,
		steps: values.length
	} as unknown as FieldFrames;
}

function source(model_id: string, variables: string[]): RainfallMapSource {
	return { model_id, url: `/jobs/j/maps/v1/raw/${model_id}`, variables };
}

describe('map overlays', () => {
	it('offers an overlay only from models whose store holds it at every window length', () => {
		const sources = [source('FuXi', ['tp', 'tp_week']), source('AIFS', ['tp'])];

		expect(sourcesWith(RAINFALL_OVERLAY, sources).map((s) => s.model_id)).toEqual(['FuXi']);
		expect(availableOverlays(sources)).toEqual([RAINFALL_OVERLAY]);
		expect(availableOverlays([source('AIFS', ['tp'])])).toEqual([]);
	});

	it('reads weekly totals for a week window and daily values for a day', () => {
		expect(overlayLead(RAINFALL_OVERLAY, WEEKLY_BINS, 0)).toEqual({
			variable: 'tp_week',
			step: 1
		});
		expect(overlayLead(RAINFALL_OVERLAY, WEEKLY_BINS, 3)).toEqual({
			variable: 'tp_week',
			step: 4
		});
		expect(overlayLead(RAINFALL_OVERLAY, DAILY_BINS, 4)).toEqual({ variable: 'tp', step: 5 });
	});

	it('has nothing to draw for the open-ended last window', () => {
		expect(overlayLead(RAINFALL_OVERLAY, WEEKLY_BINS, WEEKLY_BINS.laterIndex)).toBeNull();
		expect(overlayLead(RAINFALL_OVERLAY, DAILY_BINS, DAILY_BINS.laterIndex)).toBeNull();
	});

	it('finds the frame holding the lead, or none past the forecast', () => {
		const weeks = framesWithSteps([1, 2, 3]);
		expect(leadFrame(weeks, { variable: 'tp_week', step: 2 })).toBe(1);
		expect(leadFrame(weeks, { variable: 'tp_week', step: 4 })).toBe(-1);
		expect(leadFrame(framesWithSteps([0, 1, 2]), { variable: 'tp', step: 1 })).toBe(1);
	});

	it('treats a week the rollout was too short to fill as one it does not reach', () => {
		const weeks = framesWithSteps([1, 2, 3, 4], [2, 3]);
		expect(leadFrame(weeks, { variable: 'tp_week', step: 2 })).toBe(1);
		expect(leadFrame(weeks, { variable: 'tp_week', step: 3 })).toBe(-1);
	});
});

describe('rainfall overlay drawing', () => {
	it('draws every date and window on the same fixed scale', () => {
		const week = {
			descriptor: { step: { unit: 'week', values: [1, 2] } }
		} as unknown as FieldFrames;
		const display = { opacity: 1, smooth: true };
		const a = fillView(RAINFALL_OVERLAY.style, week, 0, display);
		const b = fillView(RAINFALL_OVERLAY.style, week, 1, display);
		expect(a.scaleMax).toBe(b.scaleMax);
		expect(a.fadeBelow).toBe(RAINFALL_OVERLAY.style.bands.week.edges[0]);
	});

	it('moves part way into the next window while playing windows, and holds before one with none', () => {
		const weeks = framesWithSteps([1, 2, 3, 4]);
		expect(windowPlaybackFrame(RAINFALL_OVERLAY, weeks, WEEKLY_BINS, 1.25)).toBeCloseTo(1.25);
		expect(windowPlaybackFrame(RAINFALL_OVERLAY, weeks, WEEKLY_BINS, 3.5)).toBe(3);
		expect(windowPlaybackFrame(RAINFALL_OVERLAY, weeks, WEEKLY_BINS, WEEKLY_BINS.laterIndex)).toBe(
			-1
		);
	});
});
