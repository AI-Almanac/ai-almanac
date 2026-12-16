import { describe, expect, it } from 'vitest';
import {
	coverageNotice,
	coverageWords,
	mapCoverage,
	sameCoverage
} from '../src/lib/benchmark-coverage';
import type { JobMetrics } from '../src/lib/api/jobs';

const partial = { cells: 7, by_area: { 'West Shewa': 0, 'South West Shewa': 7 } };
const fewer = { cells: 4, by_area: { 'West Shewa': 0, 'South West Shewa': 4 } };
const metrics: JobMetrics[] = [
	{
		job_id: 'graphcast',
		grid: null,
		bbox: null,
		windows: [
			{ window: '8-14', model: 'GraphCast', metrics: {}, tolerance_days: null, coverage: partial },
			{
				window: '22-28',
				model: 'GraphCast',
				metrics: {},
				tolerance_days: null,
				coverage: partial,
				coverage_by_metric: { false_alarm_rate: fewer }
			}
		]
	}
];

describe('benchmark coverage', () => {
	it('names only the scored place and flags the missing place in the comparison', () => {
		expect(coverageNotice(metrics, '8-14')).toBe(
			'South West Shewa only · 7 cells. No scored cells in West Shewa.'
		);
		expect(coverageWords(mapCoverage(metrics, 'graphcast', false, '8-14', 'mean_mae')!)).toBe(
			'South West Shewa only · 7 cells'
		);
	});
	it('uses the selected metric and lead window for the export', () => {
		expect(
			coverageWords(mapCoverage(metrics, 'graphcast', false, '22-28', 'false_alarm_rate')!)
		).toBe('South West Shewa only · 4 cells');
		expect(sameCoverage(partial, fewer)).toBe(false);
		expect(
			sameCoverage(partial, { cells: 7, by_area: { 'West Shewa': 7, 'South West Shewa': 0 } })
		).toBe(false);
	});
});
