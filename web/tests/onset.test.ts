import { describe, it, expect } from 'vitest';
import { latestIssueDate } from '../src/lib/forecast-freshness';
import {
	DAILY_BINS,
	WEEKLY_BINS,
	binDateLabel,
	calendarMatchedProb,
	consensusOnsetDay,
	dayToIso,
	deltaColor,
	deltaGradient,
	deltaScaleMax,
	fmtDelta,
	isoToDay,
	laterStartDay,
	onsetHasPassed,
	probScaleMax,
	rampColor,
	windowColor,
	windowDelta,
	windowGradient
} from '../src/lib/onset';

const ISSUE = '2025-05-01';
const issueDay = isoToDay(ISSUE);

function oneHot(count: number, idx: number): number[] {
	return Array.from({ length: count }, (_, i) => (i === idx ? 1 : 0));
}

describe('onset bins', () => {
	it('starts Week 1 the day after issue and ends Week 4 at issue + 28', () => {
		expect(WEEKLY_BINS.dayRange(ISSUE, 0)).toEqual({ start: issueDay + 1, end: issueDay + 7 });
		expect(WEEKLY_BINS.dayRange(ISSUE, 3)).toEqual({ start: issueDay + 22, end: issueDay + 28 });
	});

	it('maps day d to the calendar date issue + d', () => {
		expect(dayToIso(DAILY_BINS.dayRange(ISSUE, 0).start)).toBe('2025-05-02');
		expect(DAILY_BINS.dayRange(ISSUE, 27)).toEqual({ start: issueDay + 28, end: issueDay + 28 });
	});

	it('puts "Later" last, starting at issue + 29 for both binnings', () => {
		expect(WEEKLY_BINS.count).toBe(5);
		expect(DAILY_BINS.count).toBe(29);
		expect(WEEKLY_BINS.labels[WEEKLY_BINS.laterIndex]).toBe('After 4 weeks');
		expect(DAILY_BINS.labels[DAILY_BINS.laterIndex]).toBe('After 4 weeks');
		expect(laterStartDay(ISSUE)).toBe(issueDay + 29);
	});

	it('describes each bin on the calendar', () => {
		expect(binDateLabel(WEEKLY_BINS, ISSUE, 0)).toBe('May 2–May 8');
		expect(binDateLabel(DAILY_BINS, ISSUE, 2)).toBe('May 4');
		expect(binDateLabel(DAILY_BINS, ISSUE, DAILY_BINS.laterIndex)).toBe('after May 29');
	});
});

describe('consensusOnsetDay', () => {
	it('is null when all mass sits in the undated "Later" bin', () => {
		expect(consensusOnsetDay(WEEKLY_BINS, [ISSUE], [[0, 0, 0, 0, 1]])).toBeNull();
		expect(consensusOnsetDay(DAILY_BINS, [ISSUE], [oneHot(29, 28)])).toBeNull();
	});

	it('is null when there is no forecast mass at all', () => {
		expect(consensusOnsetDay(WEEKLY_BINS, [ISSUE], [[0, 0, 0, 0, 0]])).toBeNull();
	});

	it('lands on the Week 1 midpoint (issue + 4) when all mass is in Week 1', () => {
		expect(consensusOnsetDay(WEEKLY_BINS, [ISSUE], [[1, 0, 0, 0, 0]])).toBe(issueDay + 4);
	});

	it('lands on the exact day when all mass is on one day', () => {
		expect(consensusOnsetDay(DAILY_BINS, [ISSUE], [oneHot(29, 9)])).toBe(issueDay + 10);
	});

	it('weights days across forecasts by their probability', () => {
		const later = '2025-05-08';
		const day = consensusOnsetDay(
			DAILY_BINS,
			[ISSUE, later],
			[oneHot(29, 0), oneHot(29, 0).map((p) => p * 3)]
		);
		// issue+1 at weight 1, (issue+7)+1 at weight 3.
		expect(day).toBe(issueDay + 1 + (3 * 7) / 4);
	});

	it('ignores forecasts issued after the onset the earlier ones agree on', () => {
		// Both early forecasts date onset to Jun 2; each later one rings its own Week 1,
		// as a blend does once the rains are under way.
		const dates = ['2025-05-15', '2025-05-29', '2025-06-12', '2025-06-26', '2025-07-10'];
		const probs = [[0, 0, 1, 0, 0], ...Array(4).fill([1, 0, 0, 0, 0])];
		expect(consensusOnsetDay(WEEKLY_BINS, dates, probs)).toBe(isoToDay('2025-06-02'));
	});
});

describe('onsetHasPassed', () => {
	const onset = isoToDay('2025-06-05');

	it('is false on the onset day and within the ±3d grace band', () => {
		expect(onsetHasPassed('2025-06-05', onset)).toBe(false);
		expect(onsetHasPassed('2025-06-08', onset)).toBe(false); // exactly onset + 3
	});

	it('is true once a forecast is issued past the grace band', () => {
		expect(onsetHasPassed('2025-06-09', onset)).toBe(true);
		expect(onsetHasPassed('2025-07-15', onset)).toBe(true);
	});

	it('is false when the cell never dated an onset', () => {
		expect(onsetHasPassed('2025-07-15', null)).toBe(false);
	});
});

describe('probScaleMax', () => {
	const rows = [
		[...Array(28).fill(0.01), 0.72],
		[0.064, ...Array(27).fill(0), 0.9]
	];

	it('keeps the full 0–100% scale for weeks', () => {
		expect(probScaleMax(WEEKLY_BINS, [[0.1, 0.1, 0.1, 0.1, 0.6]])).toBe(1);
	});

	it('scales days to the peak daily chance, rounded up to a whole percent', () => {
		expect(probScaleMax(DAILY_BINS, rows)).toBe(0.07);
	});

	it('keeps the full scale when "Later" is the shown bin', () => {
		expect(probScaleMax(DAILY_BINS, rows, DAILY_BINS.laterIndex)).toBe(1);
	});
});

describe('windowColor', () => {
	it('runs the plasma ramp from soonest (vivid) to "Later" (dim)', () => {
		expect(windowColor(WEEKLY_BINS, 0)).toBe(rampColor(1));
		expect(windowColor(DAILY_BINS, DAILY_BINS.laterIndex)).toBe(rampColor(0));
		expect(windowColor(WEEKLY_BINS, 0, true)).toBe(rampColor(0));
	});
});

// Normalizes '#rrggbb' and 'rgb(r, g, b)' so colors from either source compare.
function rgb(color: string): number[] {
	if (color.startsWith('#')) return [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
	return (color.match(/\d+/g) ?? []).map(Number);
}

function gradientEnds(gradient: string): [number[], number[]] {
	const stops = gradient.match(/#[0-9a-f]{6}|rgb\([^)]*\)/gi) ?? [];
	const [first, last] = [stops.at(0), stops.at(-1)];
	if (!first || !last) throw new Error(`no color stops in ${gradient}`);
	return [rgb(first), rgb(last)];
}

describe('windowGradient', () => {
	it('runs from the soonest bin color on the left to the Later color on the right', () => {
		for (const reversed of [false, true]) {
			const [left, right] = gradientEnds(windowGradient(reversed));
			expect(left).toEqual(rgb(windowColor(DAILY_BINS, 0, reversed)));
			expect(right).toEqual(rgb(windowColor(DAILY_BINS, DAILY_BINS.laterIndex, reversed)));
		}
	});
});

describe('calendar-matched probability delta (ΔP)', () => {
	it('matches Week 1 of a forecast to Week 2 of an issue 7 days earlier', () => {
		const prevDate = '2025-05-01';
		const currDate = '2025-05-08';
		// On May 1, May 9–May 15 is Week 2 (index 1, prob 0.35).
		// On May 8, May 9–May 15 is Week 1 (index 0, prob 0.55).
		const result = windowDelta(
			WEEKLY_BINS,
			currDate,
			[0.55, 0.2, 0.1, 0.05, 0.1],
			prevDate,
			[0.1, 0.35, 0.25, 0.15, 0.15],
			0
		);
		expect(result.current).toBeCloseTo(0.55);
		expect(result.previous).toBeCloseTo(0.35);
		expect(result.delta).toBeCloseTo(0.2);
	});

	it('proportionally interpolates when issue dates are offset by fewer than 7 days', () => {
		const prevDate = '2025-05-01';
		const currDate = '2025-05-04'; // 3 days later
		// Curr Week 1 = May 5–May 11 (4 days in prev Week 1 [May 2–8], 3 days in prev Week 2 [May 9–15])
		const target = WEEKLY_BINS.dayRange(currDate, 0);
		const matched = calendarMatchedProb(WEEKLY_BINS, prevDate, [0.7, 0.0, 0, 0, 0.3], target);
		expect(matched).toBeCloseTo((4 / 7) * 0.7);
	});

	it('returns null delta when the target window was beyond the previous issue horizon', () => {
		const prevDate = '2025-05-01';
		const currDate = '2025-05-08';
		// Curr Week 4 (May 30–Jun 5) was past May 1's 28-day horizon (ends May 29).
		const result = windowDelta(
			WEEKLY_BINS,
			currDate,
			[0.1, 0.1, 0.2, 0.4, 0.2],
			prevDate,
			[0.1, 0.2, 0.2, 0.2, 0.3],
			3
		);
		expect(result.previous).toBeNull();
		expect(result.delta).toBeNull();
	});

	it('returns null delta for the open-ended "After 4 weeks" tail because its start date shifts with the horizon', () => {
		const result = windowDelta(
			WEEKLY_BINS,
			'2025-05-08',
			[0.2, 0.2, 0.2, 0.1, 0.3],
			'2025-05-01',
			[0.1, 0.1, 0.1, 0.2, 0.5],
			WEEKLY_BINS.laterIndex
		);
		expect(result.current).toBeCloseTo(0.3);
		expect(result.previous).toBeNull();
		expect(result.delta).toBeNull();
	});

	it('matches exact calendar days in daily resolution', () => {
		const prevRow = Array(29).fill(0);
		prevRow[9] = 0.08; // May 1 + 10 = May 11
		const currRow = Array(29).fill(0);
		currRow[2] = 0.14; // May 8 + 3 = May 11
		const result = windowDelta(DAILY_BINS, '2025-05-08', currRow, '2025-05-01', prevRow, 2);
		expect(result.previous).toBeCloseTo(0.08);
		expect(result.delta).toBeCloseTo(0.06);
	});

	it('formats signed percentage deltas without -0%', () => {
		expect(fmtDelta(0.184)).toBe('+18%');
		expect(fmtDelta(-0.124)).toBe('-12%');
		expect(fmtDelta(-0.002)).toBe('0%');
		expect(fmtDelta(0)).toBe('0%');
	});

	it('computes symmetric delta scale caps with a 15% floor and 5% steps', () => {
		expect(deltaScaleMax([null, 0.04, -0.09])).toBe(0.15);
		expect(deltaScaleMax([0.21, -0.18])).toBeCloseTo(0.25);
		expect(deltaScaleMax([1.2])).toBe(1);
	});

	it('runs deltaGradient from negative extreme to positive extreme', () => {
		const [left, right] = gradientEnds(deltaGradient());
		expect(left).toEqual(rgb(deltaColor(-0.25, 0.25)));
		expect(right).toEqual(rgb(deltaColor(0.25, 0.25)));
	});
});

describe('latestIssueDate', () => {
	it('reports the newest issue date regardless of input order or time suffix', () => {
		expect(latestIssueDate(['2026-05-22T00:00:00', '2026-05-01', '2026-05-08'])).toBe('2026-05-22');
	});

	it('ignores unparseable dates', () => {
		expect(latestIssueDate(['not-a-date', '2026-05-01'])).toBe('2026-05-01');
	});

	it('returns null without issue dates', () => {
		expect(latestIssueDate([])).toBeNull();
	});
});
