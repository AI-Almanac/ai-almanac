import { render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';

import type { Job, JobMetrics, MetricDefinition } from '../src/lib/api';
import ModelComparisonTable from '../src/lib/components/ModelComparisonTable.svelte';
import { metricsFor } from './fixtures/workspace';

const DEFINITIONS: MetricDefinition[] = [
	{
		id: 'false_alarm_rate',
		label: 'False Alarm Rate',
		abbreviation: 'FAR',
		unit: 'fraction',
		lower_is_better: true,
		description: ''
	},
	{
		id: 'miss_rate',
		label: 'Miss Rate',
		abbreviation: 'MR',
		unit: 'fraction',
		lower_is_better: true,
		description: ''
	},
	{
		id: 'mean_mae',
		label: 'Mean Absolute Error',
		abbreviation: 'MAE',
		unit: 'days',
		lower_is_better: true,
		description: ''
	},
	{
		id: 'rmse',
		label: 'Root Mean Squared Error',
		abbreviation: 'RMSE',
		unit: 'mm',
		lower_is_better: true,
		description: ''
	},
	{
		id: 'mae',
		label: 'Rainfall Mean Absolute Error',
		abbreviation: 'Rainfall MAE',
		unit: 'mm',
		lower_is_better: true,
		description: ''
	}
];

function stat(mean: number, unit: string) {
	return { mean, min: mean, max: mean, p25: mean, p50: mean, p75: mean, p90: mean, unit };
}

describe('the models side by side', () => {
	it('lists two runs of the same model as two rows', () => {
		const jobs = [
			{ id: 'j-1', model_name: 'aifs', model_display_name: 'AIFS' },
			{ id: 'j-2', model_name: 'aifs', model_display_name: 'AIFS' }
		] as Job[];
		const metrics = [
			metricsFor('j-1', 'aifs', { '1-15': 6.4 }, { '1-15': 11.9 }),
			metricsFor('j-2', 'aifs', { '1-15': 7.1 }, { '1-15': 11.9 })
		];

		render(ModelComparisonTable, { jobs, metrics, definitions: [] });

		expect(screen.getAllByRole('rowheader', { name: 'AIFS' })).toHaveLength(2);
	});

	it('groups onset timing and daily rainfall columns under separate domain headers', () => {
		const jobs = [{ id: 'j-1', model_name: 'fuxi', model_display_name: 'FuXi' }] as Job[];
		const metrics: JobMetrics[] = [
			{
				job_id: 'j-1',
				grid: null,
				bbox: null,
				windows: [
					{
						window: '1-15',
						model: 'fuxi',
						tolerance_days: 3,
						metrics: {
							false_alarm_rate: stat(0.328, 'fraction'),
							miss_rate: stat(0.142, 'fraction'),
							mean_mae: stat(6.0, 'days'),
							rmse: stat(7.3, 'mm'),
							mae: stat(4.5, 'mm')
						}
					}
				]
			} as JobMetrics
		];

		const { container } = render(ModelComparisonTable, {
			jobs,
			metrics,
			definitions: DEFINITIONS
		});

		const groupHeaders = [...container.querySelectorAll('th[scope="colgroup"]')];
		expect(groupHeaders.map((th) => [th.textContent?.trim(), th.getAttribute('colspan')])).toEqual([
			['Onset timing', '3'],
			['Daily rainfall', '2']
		]);

		expect(screen.getByText('32.8%')).toBeTruthy();
		expect(screen.getByText('14.2%')).toBeTruthy();
		expect(screen.getByText('6.0 d')).toBeTruthy();
		expect(screen.getByText('7.30 mm')).toBeTruthy();
		expect(screen.getByText('4.50 mm')).toBeTruthy();
	});
});
