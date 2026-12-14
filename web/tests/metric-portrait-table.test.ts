// @vitest-environment jsdom
import { render, screen, within } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';

import type { JobMetrics, MetricDefinition } from '../src/lib/api';
import MetricPortrait from '../src/lib/components/MetricPortrait.svelte';
import { buildPortrait } from '../src/lib/metric-portrait';

const DEFINITIONS = [
	{ id: 'false_alarm_rate', label: 'False Alarm Rate', unit: 'fraction', lower_is_better: true },
	{ id: 'miss_rate', label: 'Miss Rate', unit: 'fraction', lower_is_better: true },
	{ id: 'mean_mae', label: 'Mean Absolute Error', unit: 'days', lower_is_better: true },
	{ id: 'rmse', label: 'Root Mean Squared Error', unit: 'mm', lower_is_better: true },
	{
		id: 'acc',
		label: 'Anomaly Correlation Coefficient',
		unit: 'dimensionless',
		lower_is_better: false
	}
] as MetricDefinition[];

const stat = (mean: number) => ({
	mean,
	min: mean,
	max: mean,
	p25: mean,
	p50: mean,
	p75: mean,
	p90: mean,
	unit: 'x'
});

function metrics(model: string, byWindow: Record<string, Record<string, number>>): JobMetrics {
	return {
		job_id: model,
		grid: null,
		bbox: null,
		windows: Object.entries(byWindow).map(([window, values]) => ({
			window,
			model,
			tolerance_days: 3,
			metrics: Object.fromEntries(Object.entries(values).map(([k, v]) => [k, stat(v)]))
		}))
	} as JobMetrics;
}

const MODELS = [
	{ key: 'a', model: 'aifsens2', label: 'AIFS ENS' },
	{ key: 'b', model: 'gencast', label: 'GenCast' }
];
const COLORED = [
	{ key: 'a', label: 'AIFS ENS', color: '#0f766e' },
	{ key: 'b', label: 'GenCast', color: '#2166ac' }
];

function renderPortrait() {
	// AIFS ENS leads on false alarms, error and RMSE; GenCast on misses and correlation.
	const a = { false_alarm_rate: 0.2, miss_rate: 0.3, mean_mae: 5, rmse: 6, acc: 0.4 };
	const b = { false_alarm_rate: 0.3, miss_rate: 0.2, mean_mae: 6, rmse: 7, acc: 0.6 };
	const portrait = buildPortrait({
		windows: ['1-15', '16-30', '31-45'],
		models: MODELS,
		metricsByJob: {
			a: metrics('aifsens2', { '1-15': a, '16-30': a, '31-45': a }),
			// GenCast misses the middle window, leaving it two isolated points.
			b: metrics('gencast', { '1-15': b, '31-45': b })
		},
		skillByJob: {},
		definitions: DEFINITIONS
	});
	return render(MetricPortrait, {
		props: { portrait, activeWindow: '1-15', coloredModels: COLORED, onSelectWindow: () => {} }
	});
}

describe('MetricPortrait', () => {
	it('names the false-alarm / miss trade-off instead of flagging it', () => {
		renderPortrait();
		expect(
			screen.getByText(
				/Trade-off: AIFS ENS has the fewest false alarms, GenCast\s+the fewest misses/
			)
		).toBeTruthy();
		expect(screen.queryByText(/False Alarm Rate, Miss Rate rank/)).toBeNull();
	});

	it('marks a dissenting metric next to its name, not in the reference column', () => {
		renderPortrait();
		const accHeader = screen.getByRole('rowheader', { name: /Anomaly Correlation Coefficient/ });
		expect(within(accHeader).getByText('◆')).toBeTruthy();
		const accRow = accHeader.closest('tr')!;
		expect(accRow.querySelector('td.ref')!.textContent).not.toContain('◆');
	});

	it('draws isolated sparkline points for a model with gaps between windows', () => {
		renderPortrait();
		const maeRow = screen.getByRole('rowheader', { name: /Mean Absolute Error/ }).closest('tr')!;
		// The 16-30 window is missing, so neither remaining point has a neighbour,
		// and both must still be drawn: one as the active marker, one hollow.
		expect(
			[...maeRow.querySelectorAll('circle')].filter(
				(circle) =>
					circle.getAttribute('stroke') === '#2166ac' || circle.getAttribute('fill') === '#2166ac'
			)
		).toHaveLength(2);
	});
});
