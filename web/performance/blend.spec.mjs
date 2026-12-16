import { expect, test } from '@playwright/test';
import { workspaceArtifact, workspaceJob } from '../tests/fixtures/workspace.ts';
import { openWorkspace } from './workspace.mjs';

const csv = [
	'model,auc,n,auc_week1,auc_week2,auc_week3,auc_week4,auc_later',
	'blended_model,0.8,150,,0.78,,0.72,0.88'
].join('\n');

test('shows the isolated Week 2 AUC marker and leaves Week 3 blank', async ({ page }) => {
	const job = workspaceJob({ id: 'blend', job_type: 'blend', run_id: 'latest' });
	const summary = workspaceArtifact({
		job_id: job.id,
		run_job_ids: [job.id],
		label: 'summary_models_pooled_2008_2024',
		kind: 'table',
		format: 'csv',
		group: 'Tables'
	});
	const { errors } = await openWorkspace(page, 'build', {
		run: { jobs: [job], artifacts: [summary] },
		responses: {
			'/jobs/blend/blend-summary': { csv, calendar: null },
			'/jobs/blend/blend-cell-metrics': {
				blend_model: 'blended_model',
				available_models: ['blended_model'],
				grids: [],
				areas: []
			}
		}
	});

	const chart = page.getByRole('region', { name: 'Area Under ROC Curve' });
	await expect(chart.locator('canvas')).toBeVisible();
	await expect.poll(() => chart.evaluate(visibleScores)).toEqual([true, false, true]);
	expect(errors).toEqual([]);
});

// Match the series color inside the plot to exclude axis labels and grid lines.
function visibleScores(chart) {
	const canvas = chart.querySelector('canvas');
	const bounds = canvas.getBoundingClientRect();
	const plot = chart.querySelector('.u-over').getBoundingClientRect();
	const ratio = canvas.width / bounds.width;
	const { data, width } = canvas
		.getContext('2d')
		.getImageData(
			(plot.left - bounds.left) * ratio,
			(plot.top - bounds.top) * ratio,
			plot.width * ratio,
			plot.height * ratio
		);
	const swatch = chart.querySelector('button[aria-pressed="true"] i');
	const [r, g, b] = getComputedStyle(swatch).backgroundColor.match(/\d+/g).map(Number);
	const visible = [false, false, false];
	for (let i = 0; i < data.length; i += 4) {
		if (data[i] !== r || data[i + 1] !== g || data[i + 2] !== b || data[i + 3] < 200) continue;
		// The middle fifth is Week 3. Only the isolated marker lies to its left.
		const x = ((i / 4) % width) / width;
		visible[x < 0.4 ? 0 : x < 0.6 ? 1 : 2] = true;
	}
	return visible;
}
