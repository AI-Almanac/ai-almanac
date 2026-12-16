// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import type { Job, MetricDefinition } from '../src/lib/api';
import ModelComparisonTable from '../src/lib/components/ModelComparisonTable.svelte';
import { metricsFor } from './fixtures/workspace';

const jobs = [
	{ id: 'j-aifs', model_name: 'aifs', model_display_name: 'AIFS' },
	{ id: 'j-fuxi', model_name: 'fuxi', model_display_name: 'FuXi' }
] as Job[];

const metrics = [
	metricsFor('j-aifs', 'aifs', { '1-15': 6.2, '16-30': 9.0 }, { '1-15': 7.5, '16-30': 9.9 }),
	metricsFor('j-fuxi', 'fuxi', { '1-15': 4.8, '16-30': 9.5 }, { '1-15': 7.5, '16-30': 9.9 })
];

const definitions: MetricDefinition[] = [
	{
		id: 'mean_mae',
		label: 'Mean absolute error',
		abbreviation: 'MAE',
		unit: 'days',
		lower_is_better: true,
		description: ''
	}
];

function renderTable(props: Record<string, unknown> = {}) {
	return render(ModelComparisonTable, { props: { jobs, metrics, definitions, ...props } });
}

describe('the models side by side', () => {
	it('hands a window choice to its owner instead of switching on its own', async () => {
		const onWindowChange = vi.fn();
		renderTable({ initialWindow: '1-15', onWindowChange });

		await fireEvent.click(screen.getByRole('button', { name: 'Days 16–30' }));

		expect(onWindowChange).toHaveBeenCalledWith('16-30');
		expect(screen.getByText(/Means over scored cells for days 1–15/)).toBeTruthy();
	});

	it('warns when only part of the requested area contributed scores', () => {
		const coverage = { cells: 7, by_area: { 'South West Shewa': 7, 'West Shewa': 0 } };
		const partial = metrics.map((job) => ({
			...job,
			windows: job.windows.map((row) => ({ ...row, coverage }))
		}));
		renderTable({ metrics: partial, initialWindow: '1-15' });

		expect(
			screen.getByText(/South West Shewa only · 7 cells. No scored cells in West Shewa/)
		).toBeTruthy();
		expect(screen.queryByText(/Region-wide means/)).toBeNull();
	});

	it('marks no best value and says why when the runs cannot be ranked', () => {
		const { container } = renderTable({ comparable: false });

		expect(container.querySelectorAll('td.best')).toHaveLength(0);
		expect(screen.getByText(/Model rankings are hidden/)).toBeTruthy();
	});
});
