// @vitest-environment jsdom
/**
 * AllMetricsPanel Direction C1 layout, LeadWindowRail, sparkline switching,
 * docked Diagnostic Panel tabs, deterministic-only layout, tooltips, and error states.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import AllMetricsPanel from '../src/lib/components/AllMetricsPanel.svelte';
import type { Job, JobMetrics, JobSkillScores } from '../src/lib/api';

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
	},
	{
		id: 'brier_score',
		label: 'Brier Score',
		abbreviation: 'BS',
		unit: 'dimensionless',
		lower_is_better: true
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

function skill(jobId: string, aucShort = 0.82, aucLong = 0.68): JobSkillScores {
	const window = (name: string, min: number, max: number, auc: number, bss: number) => ({
		model: 'aifsens2',
		window: name,
		overall: { brier_skill_score: bss, auc, auc_ref: 0.51, brier_score: 0.09 },
		bins: [
			{
				bin: `Days ${min}-${max}`,
				label: `${min}-${max}`,
				lead_day_min: min,
				lead_day_max: max,
				brier_skill_score: bss,
				auc,
				auc_ref: 0.52,
				brier_score_forecast: 0.09,
				brier_score_climatology: 0.13
			}
		]
	});
	return {
		job_id: jobId,
		windows: [window('1-15', 1, 5, aucShort, 0.21), window('16-30', 16, 20, aucLong, 0.08)]
	};
}

describe('AllMetricsPanel', () => {
	it('renders LeadWindowRail, single-window portrait with sparklines, FAR tooltip, consensus note, and switches windows via rail or sparkline', async () => {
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
				},
				{
					window: '16-30',
					model: 'aifsens2',
					tolerance_days: 5,
					metrics: {
						false_alarm_rate: stat(0.412, 'fraction'),
						miss_rate: stat(0.205, 'fraction'),
						mean_mae: stat(8.5, 'days'),
						rmse: stat(9.1, 'mm')
					}
				}
			]
		} as JobMetrics);
		api.getJobSkillScores.mockResolvedValue(skill('p-1', 0.82, 0.68));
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

		const rail = await screen.findByRole('group', { name: 'Lead window' });
		const win1Btn = within(rail).getByRole('button', { name: 'Days 1–15' });
		const win2Btn = within(rail).getByRole('button', { name: 'Days 16–30' });
		expect(win1Btn.getAttribute('aria-pressed')).toBe('true');
		expect(win2Btn.getAttribute('aria-pressed')).toBe('false');

		// Active window 1-15 values are shown; 16-30 values are not yet in numeric columns
		expect(screen.getByText('32.8%')).toBeTruthy();
		expect(screen.queryByText('41.2%')).toBeNull();
		expect(screen.getByText('0.820')).toBeTruthy();
		expect(screen.queryByText('0.680')).toBeNull();

		// Spelled-out metric labels and group headers (with ensemble consensus note)
		expect(screen.getByText('Area Under ROC Curve')).toBeTruthy();
		expect(screen.queryByText('BSS')).toBeNull();
		expect(
			screen.getByText(
				'Onset timing — regional average · Ensemble models scored on consensus onset (≥50%)'
			)
		).toBeTruthy();
		expect(screen.getByText('Daily rainfall — regional average')).toBeTruthy();
		expect(screen.getByText('Across lead windows')).toBeTruthy();

		// False Alarm Rate InfoTip is present
		expect(
			screen.getByLabelText(
				'Share of non-onset forecasts that wrongly predicted onset: FP / (FP + TN). Lower is better.'
			)
		).toBeTruthy();

		// Uncomputed metrics remain visible
		for (const name of [
			'Reliability',
			'Continuous Ranked Probability Score',
			'Ensemble spread–skill ratio',
			'Rank histogram'
		]) {
			expect(screen.getByText(new RegExp(name))).toBeTruthy();
		}

		// Clicking a sparkline segment switches the active window across rail & table
		const sparkBtn = screen.getByRole('button', { name: 'False Alarm Rate: Days 16–30' });
		await fireEvent.click(sparkBtn);

		expect(win2Btn.getAttribute('aria-pressed')).toBe('true');
		expect(screen.getByText('41.2%')).toBeTruthy();
		expect(screen.queryByText('32.8%')).toBeNull();
		expect(screen.getByText('0.680')).toBeTruthy();

		// Clicking the rail switches back to Days 1–15
		await fireEvent.click(win1Btn);
		expect(win1Btn.getAttribute('aria-pressed')).toBe('true');
		expect(screen.getByText('32.8%')).toBeTruthy();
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

	it('defaults Diagnostic Panel to Reliability, uses Mean Calibration Error label, syncs window with ReliabilityChart, and switches to curve tabs', async () => {
		api.getJobMetrics.mockResolvedValue({ ...EMPTY_METRICS, job_id: 'rel-1' });
		api.getJobSkillScores.mockResolvedValue({
			job_id: 'rel-1',
			onset_rule: 'legacy',
			onset_rule_fingerprint: 'fp-a',
			windows: [
				{
					model: 'aifsens2',
					window: '1-15',
					overall: { brier_skill_score: 0.2, auc: 0.82, auc_ref: 0.52, brier_score: 0.09 },
					bins: [
						{
							bin: 'Days 1-5',
							label: '1-5',
							lead_day_min: 1,
							lead_day_max: 5,
							brier_skill_score: 0.25,
							auc: 0.82,
							auc_ref: 0.52,
							brier_score_forecast: 0.09,
							brier_score_climatology: 0.13
						}
					],
					reliability: [
						{
							bin_range: '0.2-0.4',
							bin_lower: 0.2,
							bin_upper: 0.4,
							n_forecasts: 25,
							mean_forecast_prob: 0.3,
							observed_frequency: 0.28,
							frequency: 0.5,
							error_bar: 0.04
						},
						{
							bin_range: '0.6-0.8',
							bin_lower: 0.6,
							bin_upper: 0.8,
							n_forecasts: 60,
							mean_forecast_prob: 0.7,
							observed_frequency: 0.72,
							frequency: 0.5,
							error_bar: 0.03
						}
					]
				},
				{
					model: 'aifsens2',
					window: '16-30',
					overall: { brier_skill_score: 0.1, auc: 0.71, auc_ref: 0.51, brier_score: 0.12 },
					bins: [
						{
							bin: 'Days 16-20',
							label: '16-20',
							lead_day_min: 16,
							lead_day_max: 20,
							brier_skill_score: 0.1,
							auc: 0.71,
							auc_ref: 0.51,
							brier_score_forecast: 0.12,
							brier_score_climatology: 0.14
						}
					],
					reliability: [
						{
							bin_range: '0.2-0.4',
							bin_lower: 0.2,
							bin_upper: 0.4,
							n_forecasts: 40,
							mean_forecast_prob: 0.3,
							observed_frequency: 0.25,
							frequency: 1.0,
							error_bar: 0.05
						}
					]
				}
			]
		});
		api.getMetricDefinitions.mockResolvedValue(DEFINITIONS);

		render(AllMetricsPanel, { props: { jobs: [job('rel-1')] } });

		// Row uses "Mean Calibration Error" (not "Reliability (calibration error)") with tooltip
		await screen.findByText('Mean Calibration Error');
		expect(
			screen.getByLabelText(
				'Weighted mean absolute difference between forecast probability and observed onset frequency across probability bins. 0.000 = perfect calibration; lower is better.'
			)
		).toBeTruthy();
		expect(screen.getByText('Onset definition: Standard wet spell')).toBeTruthy();
		expect(screen.queryByText(/Not computed by this benchmark:.*Reliability/)).toBeNull();

		// Diagnostic Panel defaults to Reliability tab with a synchronized lead-window rail
		const tablist = screen.getByRole('tablist', { name: 'Diagnostic charts' });
		const relTab = within(tablist).getByRole('tab', { name: 'Reliability' });
		const bssTab = within(tablist).getByRole('tab', { name: 'Brier Skill Score' });
		const aucTab = within(tablist).getByRole('tab', { name: 'AUC' });
		const bsTab = within(tablist).getByRole('tab', { name: 'Brier Score' });
		expect(relTab.getAttribute('aria-selected')).toBe('true');
		expect(screen.getByText('Reliability diagram')).toBeTruthy();
		expect(screen.getByText('Forecast frequency (sharpness)')).toBeTruthy();

		// Switching the table's LeadWindowRail updates ReliabilityChart's synchronized rail, and vice versa
		const tableRail = screen.getByRole('group', { name: 'Lead window' });
		const relRail = screen.getByRole('group', { name: 'Reliability lead window' });
		expect(
			within(relRail).getByRole('button', { name: 'Days 1–15' }).getAttribute('aria-pressed')
		).toBe('true');

		await fireEvent.click(within(tableRail).getByRole('button', { name: 'Days 16–30' }));
		expect(
			within(relRail).getByRole('button', { name: 'Days 16–30' }).getAttribute('aria-pressed')
		).toBe('true');

		await fireEvent.click(within(relRail).getByRole('button', { name: 'Days 1–15' }));
		expect(
			within(tableRail).getByRole('button', { name: 'Days 1–15' }).getAttribute('aria-pressed')
		).toBe('true');

		// Switching to AUC / BSS / Brier Score tabs swaps out ReliabilityChart
		await fireEvent.click(aucTab);
		expect(aucTab.getAttribute('aria-selected')).toBe('true');
		expect(relTab.getAttribute('aria-selected')).toBe('false');
		expect(screen.queryByText('Forecast frequency (sharpness)')).toBeNull();

		await fireEvent.click(bssTab);
		expect(bssTab.getAttribute('aria-selected')).toBe('true');

		await fireEvent.click(bsTab);
		expect(bsTab.getAttribute('aria-selected')).toBe('true');
	});

	it('displays a warning banner when compared runs used different onset definitions', async () => {
		api.getJobMetrics.mockImplementation(async (id: string) => ({
			...EMPTY_METRICS,
			job_id: id
		}));
		api.getJobSkillScores.mockImplementation(async (id: string) => ({
			...skill(id),
			onset_rule: id === 'm-1' ? 'legacy' : 'two_stage',
			onset_rule_fingerprint: id === 'm-1' ? 'fp-legacy' : 'fp-two-stage'
		}));
		api.getMetricDefinitions.mockResolvedValue(DEFINITIONS);

		render(AllMetricsPanel, {
			props: {
				jobs: [
					job('m-1', { model_name: 'aifs', model_display_name: 'AIFS' }),
					job('m-2', { model_name: 'fuxi', model_display_name: 'FuXi' })
				]
			}
		});

		await waitFor(() => {
			expect(
				screen.getByText(
					/Runs in this comparison used different onset definitions — scores are not directly comparable\./
				)
			).toBeTruthy();
		});
	});

	it('displays a partial provenance note when an untracked run is compared with a non-default rule', async () => {
		api.getJobMetrics.mockImplementation(async (id: string) => ({
			...EMPTY_METRICS,
			job_id: id
		}));
		api.getJobSkillScores.mockImplementation(async (id: string) => ({
			...skill(id),
			...(id === 'pp-2' ? { onset_rule: 'two_stage', onset_rule_fingerprint: 'fp-two-stage' } : {})
		}));
		api.getMetricDefinitions.mockResolvedValue(DEFINITIONS);

		render(AllMetricsPanel, {
			props: {
				jobs: [
					job('pp-1', { model_name: 'aifs', model_display_name: 'AIFS' }),
					job('pp-2', { model_name: 'fuxi', model_display_name: 'FuXi' })
				]
			}
		});

		await waitFor(() => {
			expect(
				screen.getByText(/Some runs in this comparison predate onset definition tracking/)
			).toBeTruthy();
		});
	});

	it('renders deterministic-only runs full-width with no diagnostic panel and custom referenceLabel', async () => {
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
			job_id: 'ref-1',
			grid: null,
			bbox: null,
			windows: [
				{
					window: '1-15',
					model: 'aifs',
					tolerance_days: 3,
					onset_rule: 'two_stage',
					onset_rule_fingerprint: 'fp-ts',
					metrics: { false_alarm_rate: stat(0.45, 'fraction') }
				},
				{
					window: '1-15',
					model: 'graphcast',
					tolerance_days: 3,
					onset_rule: 'two_stage',
					onset_rule_fingerprint: 'fp-ts',
					metrics: { false_alarm_rate: stat(0.123, 'fraction') }
				}
			]
		} as JobMetrics);
		api.getJobSkillScores.mockResolvedValue({ job_id: 'ref-1', windows: [] });
		api.getMetricDefinitions.mockResolvedValue([
			{
				id: 'false_alarm_rate',
				label: 'False Alarm Rate',
				abbreviation: 'FAR',
				unit: 'fraction',
				lower_is_better: true
			}
		]);

		render(AllMetricsPanel, {
			props: {
				jobs: [
					job('ref-1', {
						model_name: 'graphcast',
						model_display_name: 'GraphCast',
						params: { ref_model: 'aifs' }
					})
				]
			}
		});

		await waitFor(() => {
			expect(screen.getByText('12.3%')).toBeTruthy();
		});

		// Model cell displays graphcast's 12.3%; reference cell displays custom ref_model aifs's 45.0%.
		const modelCell = screen.getByText('12.3%').closest('td');
		const refCell = screen.getByText('45.0%').closest('td');
		expect(modelCell?.classList.contains('ref')).toBe(false);
		expect(refCell?.classList.contains('ref')).toBe(true);

		// Reference column header uses custom baseline display name ("AIFS") rather than hardcoded climatology
		expect(screen.getByRole('columnheader', { name: 'AIFS' })).toBeTruthy();

		// No diagnostic panel, no tablist, no LeadWindowRail (single window), no sparkline column
		expect(screen.queryByRole('complementary', { name: 'Probabilistic diagnostics' })).toBeNull();
		expect(screen.queryByRole('tablist')).toBeNull();
		expect(screen.queryByRole('group', { name: 'Lead window' })).toBeNull();
		expect(screen.queryByText('Across lead windows')).toBeNull();

		// Deterministic two_stage job with empty skill scores must not trigger partial provenance.
		expect(screen.getByText('Onset definition: Two-stage')).toBeTruthy();
		expect(
			screen.queryByText(/Some runs in this comparison predate onset definition tracking/)
		).toBeNull();
	});
});
