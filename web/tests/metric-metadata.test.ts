import { describe, expect, it } from 'vitest';
import type { MetricDefinition } from '../src/lib/api';
import {
	displayMetricUnit,
	formatMetricDelta,
	formatMetricValue,
	isPercentageMetric,
	lowerIsBetter,
	metricDomain,
	metricMap,
	metricOptions,
	metricUnit
} from '../src/lib/metric-metadata';

const definitions: MetricDefinition[] = [
	{
		id: 'false_alarm_rate',
		label: 'False alarm rate',
		abbreviation: 'FAR',
		unit: 'fraction',
		lower_is_better: true,
		description: ''
	},
	{
		id: 'mean_mae',
		label: 'Mean absolute error',
		abbreviation: 'MAE',
		unit: 'days',
		lower_is_better: true,
		description: ''
	},
	{
		id: 'mae',
		label: 'Mean absolute error',
		abbreviation: 'MAE',
		unit: 'mm',
		lower_is_better: true,
		description: ''
	},
	{
		id: 'acc',
		label: 'Anomaly correlation coefficient',
		abbreviation: 'ACC',
		unit: 'dimensionless',
		lower_is_better: false,
		description: ''
	},
	{
		id: 'bias',
		label: 'Mean bias',
		abbreviation: 'Bias',
		unit: 'mm',
		lower_is_better: false,
		description: ''
	}
];

describe('metric metadata helpers', () => {
	it('formats known metric units', () => {
		expect(formatMetricValue(0.1234, 'fraction')).toBe('12.3%');
		expect(formatMetricValue(2.25, 'days')).toBe('2.3 d');
		expect(formatMetricValue(4.567, 'mm')).toBe('4.57 mm');
		expect(formatMetricValue(0.8766, 'dimensionless')).toBe('0.877');
		expect(formatMetricDelta(-1.5, 'mm')).toBe('-1.50 mm');
	});

	it('orders configured metrics before annual onset series', () => {
		const options = metricOptions(['mae_2020', 'acc', 'false_alarm_rate', 'mae'], definitions);
		expect(options.map((option) => option.value)).toEqual(['false_alarm_rate', 'mae', 'acc']);
	});

	it('uses config units before API fallbacks and treats bias deltas as neutral', () => {
		const byId = metricMap(definitions);
		expect(metricUnit('mae', 'days', byId)).toBe('mm');
		expect(lowerIsBetter('acc', byId)).toBe(false);
		expect(lowerIsBetter('bias', byId)).toBeNull();
	});

	it('standardizes rate units to % while keeping AUC as a dimensionless score', () => {
		expect(isPercentageMetric('false_alarm_rate', 'fraction')).toBe(true);
		expect(isPercentageMetric('miss_rate', 'fraction')).toBe(true);
		expect(isPercentageMetric('auc', 'fraction')).toBe(false);
		expect(displayMetricUnit('false_alarm_rate', 'fraction')).toBe('%');
		expect(displayMetricUnit('miss_rate', 'fraction')).toBe('%');
		expect(displayMetricUnit('auc', 'fraction')).toBeNull();
		expect(displayMetricUnit('mean_mae', 'days')).toBe('days');
		expect(displayMetricUnit('rmse', 'mm')).toBe('mm');
		expect(displayMetricUnit('acc', 'dimensionless')).toBeNull();
		expect(formatMetricValue(0.328, '%')).toBe('32.8%');
	});

	it('separates onset timing metrics from daily rainfall metrics', () => {
		expect(metricDomain('false_alarm_rate', 'fraction')).toBe('onset');
		expect(metricDomain('miss_rate', 'fraction')).toBe('onset');
		expect(metricDomain('mean_mae', 'days')).toBe('onset');
		expect(metricDomain('mae_2024', 'days')).toBe('onset');
		expect(metricDomain('rmse', 'mm')).toBe('rainfall');
		expect(metricDomain('mae', 'mm')).toBe('rainfall');
		expect(metricDomain('bias', 'mm')).toBe('rainfall');
		expect(metricDomain('acc', 'dimensionless')).toBe('rainfall');
	});
});
