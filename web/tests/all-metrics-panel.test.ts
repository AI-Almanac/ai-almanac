// @vitest-environment jsdom
/**
 * AllMetricsPanel rendering, empty state, and error handling.
 */
import { render, screen, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import AllMetricsPanel from '../src/lib/components/AllMetricsPanel.svelte';
import type { Job, JobMetrics, JobSkillScores } from '../src/lib/api';

// uPlot and MapLibre both need real layout/canvas, which jsdom doesn't provide.
//
// Mocked with a real component rather than `{ default: {} }`: an object throws
// "default is not a function" on instantiation, and when that happens inside an
// effect Vitest reports it as an unhandled error while the test still passes.
// The factory must be inline: vi.mock calls are hoisted above const declarations,
// so a shared `stub` reference would be read before initialization.
vi.mock('../src/lib/components/SkillCurveChart.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/MetricMap.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));
vi.mock('../src/lib/components/MetricsTable.svelte', async () => ({
	default: (await import('./fixtures/StubComponent.svelte')).default
}));

const api = vi.hoisted(() => ({
	getJobSkillScores: vi.fn(),
	getJobMetrics: vi.fn(),
	getMetricDefinitions: vi.fn()
}));

vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return {
		...actual,
		getJobSkillScores: api.getJobSkillScores,
		getJobMetrics: api.getJobMetrics,
		getMetricDefinitions: api.getMetricDefinitions
	};
});

const DEFINITIONS = [
	{
		id: 'brier_skill_score',
		label: 'Brier Skill Score',
		abbreviation: 'BSS',
		unit: 'dimensionless',
		lower_is_better: false
	},
	{
		id: 'auc',
		label: 'Area Under ROC Curve',
		abbreviation: 'AUC',
		unit: 'fraction',
		lower_is_better: false
	}
];

function job(id: string, overrides: Partial<Job> = {}): Job {
	return {
		id,
		status: 'complete',
		model_name: 'aifsens2',
		model_display_name: 'AIFSENS2',
		...overrides
	} as Job;
}

const EMPTY_METRICS: JobMetrics = {
	job_id: 'x',
	windows: [],
	grid: null,
	bbox: null
} as JobMetrics;

function skill(jobId: string, auc = 0.82): JobSkillScores {
	const window = (name: string, min: number, max: number) => ({
		model: 'aifsens2',
		window: name,
		overall: { brier_skill_score: 0.21, auc, auc_ref: 0.51 },
		bins: [
			{
				bin: `Days ${min}-${max}`,
				label: `${min}-${max}`,
				lead_day_min: min,
				lead_day_max: max,
				brier_skill_score: 0.31,
				auc,
				auc_ref: 0.52,
				brier_score_forecast: 0.09,
				brier_score_climatology: 0.13
			}
		]
	});
	return { job_id: jobId, windows: [window('1-15', 1, 5), window('16-30', 16, 20)] };
}

describe('AllMetricsPanel', () => {
	it('renders both lead-time windows, spelled-out metrics, decimal scores, percentage rates, sections, and uncomputed metrics', async () => {
		const stat = (mean: number, unit: string) => ({
			mean,
			min: mean,
			max: mean,
			p25: mean,
			p50: mean,
			p75: mean,
			p90: mean,
			unit
		});
		api.getJobMetrics.mockResolvedValue({
			job_id: 'p-1',
			grid: null,
			bbox: null,
			windows: [
				{
					window: '1-15',
					model: 'aifsens2',
					tolerance_days: 3,
					metrics: {
						false_alarm_rate: stat(0.328, 'fraction'),
						miss_rate: stat(0.142, 'fraction'),
						mean_mae: stat(6.0, 'days'),
						rmse: stat(7.3, 'mm')
					}
				}
			]
		} as JobMetrics);
		api.getJobSkillScores.mockResolvedValue(skill('p-1', 0.82));
		api.getMetricDefinitions.mockResolvedValue([
			...DEFINITIONS,
			{
				id: 'false_alarm_rate',
				label: 'False Alarm Rate',
				abbreviation: 'FAR',
				unit: 'fraction',
				lower_is_better: true
			},
			{
				id: 'miss_rate',
				label: 'Miss Rate',
				abbreviation: 'MR',
				unit: 'fraction',
				lower_is_better: true
			},
			{
				id: 'mean_mae',
				label: 'Mean Absolute Error',
				abbreviation: 'MAE',
				unit: 'days',
				lower_is_better: true
			},
			{
				id: 'rmse',
				label: 'Root Mean Squared Error',
				abbreviation: 'RMSE',
				unit: 'mm',
				lower_is_better: true
			}
		]);

		render(AllMetricsPanel, { props: { jobs: [job('p-1')] } });

		await waitFor(() => {
			expect(screen.getByText('Days 1–15')).toBeTruthy();
		});
		expect(screen.getByText('Days 16–30')).toBeTruthy();
		expect(screen.getByText('Brier Skill Score')).toBeTruthy();
		expect(screen.getByText('Area Under ROC Curve')).toBeTruthy();
		expect(screen.queryByText('BSS')).toBeNull();
		expect(screen.queryByText('AUC')).toBeNull();
		expect(screen.getAllByText('0.820').length).toBeGreaterThan(0);
		expect(screen.queryByText('82.0%')).toBeNull();
		expect(screen.getByText('32.8%')).toBeTruthy();
		expect(screen.getByText('14.2%')).toBeTruthy();
		expect(screen.queryByText('fraction')).toBeNull();
		expect(screen.getByText('Onset timing — averaged over the region')).toBeTruthy();
		expect(screen.getByText('Daily rainfall — averaged over the region')).toBeTruthy();
		expect(screen.getByText(/Reliability/)).toBeTruthy();
		for (const name of [
			'Continuous Ranked Probability Score',
			'Ensemble spread–skill ratio',
			'Rank histogram'
		]) {
			expect(screen.getByText(new RegExp(name))).toBeTruthy();
		}
	});

	it('distinguishes an empty run set from a fetch failure', async () => {
		api.getJobMetrics.mockResolvedValue(EMPTY_METRICS);
		api.getJobSkillScores.mockResolvedValue({ job_id: 'e-1', windows: [] });
		api.getMetricDefinitions.mockResolvedValue(DEFINITIONS);

		const emptyView = render(AllMetricsPanel, { props: { jobs: [job('e-1')] } });
		await waitFor(() => {
			expect(screen.getByText(/No metrics found for this run set/)).toBeTruthy();
		});
		emptyView.unmount();

		api.getJobSkillScores.mockRejectedValue(new Error('boom'));
		render(AllMetricsPanel, { props: { jobs: [job('err-1')] } });
		await waitFor(() => {
			expect(screen.getByText(/Failed to load metrics: boom/)).toBeTruthy();
		});
	});
});
