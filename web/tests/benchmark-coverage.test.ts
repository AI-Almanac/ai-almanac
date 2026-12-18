import { describe, expect, it } from 'vitest';
import {
	coverageNotice,
	coverageWords,
	mapCoverage,
	sameCoverage
} from '../src/lib/benchmark-coverage';
import type { JobMetrics } from '../src/lib/api/jobs';
import { mapTitle } from '../src/lib/components/metric-map/exportTitle';
import { CLIMATOLOGY_ONSET_METRIC } from '../src/lib/components/metric-map/lensSelection';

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
	it('matches the selected model even when a custom reference sorts first', () => {
		const results = structuredClone(metrics);
		results[0].windows.unshift({ ...results[0].windows[0], model: 'AIFS', coverage: fewer });
		expect(mapCoverage(results, 'graphcast', 'GraphCast', '8-14', 'mean_mae')).toEqual(partial);
		expect(mapCoverage(results, 'graphcast', 'AIFS', '8-14', 'mean_mae')).toEqual(fewer);
	});

	it('labels historical onset with the observation area and years only', () => {
		expect(
			mapCoverage(metrics, 'graphcast', 'GraphCast', '8-14', CLIMATOLOGY_ONSET_METRIC)
		).toBeUndefined();
		expect(
			mapTitle({
				metric: CLIMATOLOGY_ONSET_METRIC,
				metricLabel: 'Historical onset',
				area: 'Shewa',
				years: '2012–2025',
				model: 'GraphCast',
				reference: 'AIFS',
				window: '8-14'
			})
		).toEqual({ title: 'Historical onset', subtitle: 'Shewa · 2012–2025' });
	});
	it('names only the scored place and flags the missing place in the comparison', () => {
		expect(coverageNotice(metrics, '8-14')).toBe(
			'South West Shewa only · 7 cells. No scored cells in West Shewa.'
		);
		expect(coverageWords(mapCoverage(metrics, 'graphcast', 'GraphCast', '8-14', 'mean_mae')!)).toBe(
			'South West Shewa only · 7 cells'
		);
	});
	it('uses the selected metric and lead window for the export', () => {
		expect(
			coverageWords(mapCoverage(metrics, 'graphcast', 'GraphCast', '22-28', 'false_alarm_rate')!)
		).toBe('South West Shewa only · 4 cells');
		expect(sameCoverage(partial, fewer)).toBe(false);
		expect(
			sameCoverage(partial, { cells: 7, by_area: { 'West Shewa': 7, 'South West Shewa': 0 } })
		).toBe(false);
	});
});
