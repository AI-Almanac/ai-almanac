import { describe, it, expect } from 'vitest';

import type { JobMetrics, JobSkillScores, MetricDefinition } from '../src/lib/api';
import {
	buildPortrait,
	calibrationError,
	disagreeingMetricsForWindow,
	onsetTradeOff,
	markDisagreements,
	portraitWindows,
	rankValues,
	sharedReferenceLabel,
	skillAgainstReference,
	skillScaleFor,
	type PortraitColumn,
	type SkillScale,
	type PortraitRow
} from '../src/lib/metric-portrait';

const WINDOWS = ['1-15', '16-30'];

const DEFINITIONS = [
	{ id: 'false_alarm_rate', label: 'False Alarm Rate', unit: 'fraction', lower_is_better: true },
	{ id: 'mean_mae', label: 'Mean Absolute Error', unit: 'days', lower_is_better: true },
	{ id: 'brier_score', label: 'Brier Score', unit: 'dimensionless', lower_is_better: true },
	{
		id: 'brier_skill_score',
		label: 'Brier Skill Score',
		unit: 'dimensionless',
		lower_is_better: false,
		skill_score: true
	},
	{
		id: 'auc',
		label: 'Area Under ROC Curve',
		unit: 'fraction',
		lower_is_better: false,
		no_skill: 0.5
	},
	{ id: 'bias', label: 'Bias', unit: 'mm', lower_is_better: null }
] as MetricDefinition[];

describe('rankValues', () => {
	it('ranks lower-is-better ascending and higher-is-better descending', () => {
		expect(rankValues([0.3, 0.1, 0.2], true)).toEqual([3, 1, 2]);
		expect(rankValues([0.3, 0.1, 0.2], false)).toEqual([1, 3, 2]);
	});

	it('shares a rank on ties', () => {
		expect(rankValues([0.2, 0.2, 0.5], false)).toEqual([2, 2, 1]);
	});

	it('leaves missing values unranked rather than ranking them worst', () => {
		expect(rankValues([0.3, null, 0.1], true)).toEqual([2, null, 1]);
	});

	it('refuses to rank when direction is unknown', () => {
		// romp.yaml leaves lower_is_better null for bias; guessing would mislead.
		expect(rankValues([0.3, 0.1], null)).toEqual([null, null]);
	});
});

const SKILL_SCORE: SkillScale = { lowerIsBetter: false, isSkillScore: true, noSkill: 0 };
const LOWER_IS_BETTER: SkillScale = { lowerIsBetter: true, isSkillScore: false, noSkill: 0 };
const HIGHER_IS_BETTER: SkillScale = { lowerIsBetter: false, isSkillScore: false, noSkill: 0 };
const ROC_AREA: SkillScale = { lowerIsBetter: false, isSkillScore: false, noSkill: 0.5 };

describe('skillScaleFor', () => {
	it('reads skill-score and no-skill traits from the metric definitions', () => {
		expect(skillScaleFor('brier_skill_score', DEFINITIONS)).toEqual(SKILL_SCORE);
		expect(skillScaleFor('auc', DEFINITIONS)).toEqual(ROC_AREA);
		expect(skillScaleFor('mean_mae', DEFINITIONS)).toEqual(LOWER_IS_BETTER);
	});
});

describe('skillAgainstReference', () => {
	it('passes skill scores through, since they already are the quantity', () => {
		expect(skillAgainstReference(-0.398, 0, SKILL_SCORE)).toBe(-0.398);
		expect(skillAgainstReference(0.21, 0, SKILL_SCORE)).toBe(0.21);
	});

	it('uses the standard skill-score form for lower-is-better metrics', () => {
		// Brier 0.117 against climatology 0.084 → 1 - 0.117/0.084.
		expect(skillAgainstReference(0.117, 0.084, LOWER_IS_BETTER)).toBeCloseTo(-0.393, 3);
		// Matching the reference is exactly zero on the scale.
		expect(skillAgainstReference(0.084, 0.084, LOWER_IS_BETTER)).toBe(0);
		// Halving the error is halfway to perfect.
		expect(skillAgainstReference(0.042, 0.084, LOWER_IS_BETTER)).toBeCloseTo(0.5, 6);
	});

	it('measures ROC shortfall against climatology headroom above chance', () => {
		// (0.756 - 0.905) / (0.905 - 0.5). Dividing by (1 - reference) instead would
		// give -1.57 and saturate the ramp on a modest shortfall.
		expect(skillAgainstReference(0.756, 0.905, ROC_AREA)).toBeCloseTo(-0.368, 3);
		expect(skillAgainstReference(0.905, 0.905, ROC_AREA)).toBe(0);
	});

	it('measures ROC gain against the room left below a perfect score', () => {
		// (0.93 - 0.905) / (1 - 0.905).
		expect(skillAgainstReference(0.93, 0.905, ROC_AREA)).toBeCloseTo(0.263, 3);
	});

	it('keeps ROC gains distinguishable when climatology sits near chance', () => {
		const strong = skillAgainstReference(0.83, 0.52, ROC_AREA) as number;
		const weak = skillAgainstReference(0.61, 0.52, ROC_AREA) as number;
		expect(strong).toBeLessThan(1);
		expect(weak).toBeLessThan(strong);
	});

	it('reads a correlation against a zero climatology as its own skill', () => {
		expect(skillAgainstReference(0.62, 0, HIGHER_IS_BETTER)).toBe(0.62);
	});

	it('shades a correlation below a stronger reference model as worse', () => {
		expect(skillAgainstReference(0.5, 0.55, HIGHER_IS_BETTER) as number).toBeLessThan(0);
	});

	it('takes the raw drop as the shortfall when the reference has no headroom above chance', () => {
		expect(skillAgainstReference(-0.2, 0, HIGHER_IS_BETTER)).toBeCloseTo(-0.2, 6);
		expect(skillAgainstReference(0.45, 0.5, ROC_AREA)).toBeCloseTo(-0.05, 6);
	});

	it('returns null when no reference exists, rather than inventing severity', () => {
		// Ranked Probability Score has no reference on disk.
		expect(skillAgainstReference(0.538, null, LOWER_IS_BETTER)).toBeNull();
	});

	it('returns null rather than dividing by a zero reference', () => {
		expect(skillAgainstReference(0.1, 0, LOWER_IS_BETTER)).toBeNull();
	});

	it('returns null for a missing value or unknown direction', () => {
		expect(skillAgainstReference(null, 0.084, LOWER_IS_BETTER)).toBeNull();
		const unknown: SkillScale = { lowerIsBetter: null, isSkillScore: false, noSkill: 0 };
		expect(skillAgainstReference(0.3, 0.2, unknown)).toBeNull();
	});
});

function columns(keys: string[]): PortraitColumn[] {
	return keys.map((key) => ({ key, model: key, label: key.toUpperCase() }));
}

/** A row whose ranks per window are given directly. */
function row(
	metric: string,
	ranksByWindow: Record<string, (number | null)[]>,
	keys = ['a', 'b', 'c']
): PortraitRow {
	const cellsByWindow: Record<string, PortraitRow['cellsByWindow'][string]> = {};
	for (const [window, ranks] of Object.entries(ranksByWindow)) {
		cellsByWindow[window] = keys.map((key, index) => ({
			key,
			model: key.toUpperCase(),
			window,
			value: ranks[index] == null ? null : 1 / (ranks[index] as number),
			skill: null,
			rank: ranks[index],
			isBest: ranks[index] === 1,
			worseThanReference: false
		}));
	}
	return {
		metric,
		label: metric,
		group: 'probabilistic',
		unit: null,
		lowerIsBetter: false,
		cellsByWindow,
		referenceByWindow: Object.fromEntries(Object.keys(ranksByWindow).map((w) => [w, 0])),
		referenceLabel: null,
		description: null,
		disagreeingWindows: [],
		disagrees: false
	};
}

describe('markDisagreements', () => {
	const cols = columns(['a', 'b', 'c']);

	it('flags the row that orders models differently from the majority', () => {
		const rows = [
			row('m1', { '1-15': [1, 2, 3] }),
			row('m2', { '1-15': [1, 2, 3] }),
			row('m3', { '1-15': [2, 1, 3] })
		];
		markDisagreements(rows, ['1-15'], cols);
		expect(rows.map((r) => r.disagrees)).toEqual([false, false, true]);
	});

	it('reports disagreement per window, not pooled across them', () => {
		// Everyone agrees at short range; m3 dissents only at extended range.
		const rows = [
			row('m1', { '1-15': [1, 2, 3], '16-30': [1, 2, 3] }),
			row('m2', { '1-15': [1, 2, 3], '16-30': [1, 2, 3] }),
			row('m3', { '1-15': [1, 2, 3], '16-30': [2, 1, 3] })
		];
		markDisagreements(rows, WINDOWS, cols);
		expect(rows[2].disagreeingWindows).toEqual(['16-30']);
		expect(rows[0].disagreeingWindows).toEqual([]);
	});

	it('does not treat a fully tied row as a dissent', () => {
		// A row where every model scores identically expresses no ordering, so it
		// cannot contradict one.
		const rows = [
			row('m1', { '1-15': [1, 2, 3] }),
			row('m2', { '1-15': [1, 2, 3] }),
			row('tied', { '1-15': [1, 1, 1] })
		];
		markDisagreements(rows, ['1-15'], cols);
		expect(rows.every((r) => !r.disagrees)).toBe(true);
	});

	it('flags nothing on an even split, having no majority to deviate from', () => {
		const rows = [row('m1', { '1-15': [1, 2, 3] }), row('m2', { '1-15': [3, 2, 1] })];
		markDisagreements(rows, ['1-15'], cols);
		expect(rows.every((r) => !r.disagrees)).toBe(true);
	});

	it('flags nothing with a single model, where ranking is meaningless', () => {
		const rows = [row('m1', { '1-15': [1] }, ['a']), row('m2', { '1-15': [1] }, ['a'])];
		markDisagreements(rows, ['1-15'], columns(['a']));
		expect(rows.every((r) => !r.disagrees)).toBe(true);
	});

	it('does not flag false alarms and misses for pulling against each other', () => {
		const rows = [
			row('m1', { '1-15': [1, 2, 3] }),
			row('m2', { '1-15': [1, 2, 3] }),
			row('false_alarm_rate', { '1-15': [3, 2, 1] }),
			row('miss_rate', { '1-15': [1, 2, 3] })
		];
		markDisagreements(rows, ['1-15'], cols);
		expect(rows.every((r) => !r.disagrees)).toBe(true);
	});

	it('ignores unrankable rows when finding the majority', () => {
		const rows = [
			row('m1', { '1-15': [1, 2, 3] }),
			row('m2', { '1-15': [1, 2, 3] }),
			row('bias', { '1-15': [null, null, null] }),
			row('m3', { '1-15': [3, 2, 1] })
		];
		markDisagreements(rows, ['1-15'], cols);
		expect(rows.map((r) => r.disagrees)).toEqual([false, false, false, true]);
	});
});

describe('onsetTradeOff', () => {
	it('names the leaders when different models lead on false alarms and misses', () => {
		const rows = [
			row('false_alarm_rate', { '1-15': [2, 1, 3] }),
			row('miss_rate', { '1-15': [1, 2, 3] })
		];
		expect(onsetTradeOff(rows, '1-15')).toEqual({ fewestFalseAlarms: 'B', fewestMisses: 'A' });
	});

	it('names nothing when one model leads both', () => {
		const rows = [
			row('false_alarm_rate', { '1-15': [1, 2, 3] }),
			row('miss_rate', { '1-15': [1, 2, 3] })
		];
		expect(onsetTradeOff(rows, '1-15')).toBeNull();
	});
});

const stats = (mean: number) => ({
	mean,
	min: mean,
	max: mean,
	p25: mean,
	p50: mean,
	p75: mean,
	p90: mean,
	unit: 'x'
});

/** Spatial payload with a per-window value; longer lead is worse, as in reality. */
function metricsFor(model: string, short: number, long: number): JobMetrics {
	return {
		job_id: `job-${model}`,
		grid: null,
		bbox: null,
		windows: [
			{
				window: '1-15',
				model,
				tolerance_days: 3,
				metrics: { false_alarm_rate: stats(short), mae_2019: stats(1) }
			},
			{ window: '16-30', model, tolerance_days: 5, metrics: { false_alarm_rate: stats(long) } },
			{
				window: '1-15',
				model: 'climatology',
				tolerance_days: 3,
				metrics: { false_alarm_rate: stats(0.53) }
			},
			{
				window: '16-30',
				model: 'climatology',
				tolerance_days: 5,
				metrics: { false_alarm_rate: stats(0.58) }
			}
		]
	} as JobMetrics;
}

function skillFor(
	model: string,
	shortBss: number,
	shortAuc: number,
	longBss: number,
	longAuc: number,
	longBrier = 0.13
): JobSkillScores {
	const bin = (min: number, max: number, bss: number, auc: number, ref: number) => ({
		bin: `Days ${min}-${max}`,
		label: `${min}-${max}`,
		lead_day_min: min,
		lead_day_max: max,
		brier_skill_score: bss,
		auc,
		auc_ref: ref,
		brier_score_forecast: 0.1,
		brier_score_climatology: 0.14
	});
	// ROMP's overall CSV always carries Fair_RPS, so ranked_probability_score is
	// always present — and is the one row with no reference on disk. Omitting it
	// meant the row was never built and the no-reference assertions below silently
	// asserted against undefined.
	return {
		job_id: `job-${model}`,
		windows: [
			{
				model,
				window: '1-15',
				overall: {
					brier_skill_score: shortBss,
					auc: shortAuc,
					auc_ref: 0.51,
					brier_score: 0.1,
					ranked_probability_score: 0.09
				},
				bins: [bin(1, 5, shortBss, shortAuc, 0.51)]
			},
			{
				model,
				window: '16-30',
				overall: {
					brier_skill_score: longBss,
					auc: longAuc,
					auc_ref: 0.5,
					brier_score: longBrier,
					ranked_probability_score: 0.12
				},
				bins: [bin(16, 20, longBss, longAuc, 0.5)]
			}
		]
	};
}

describe('buildPortrait', () => {
	const models = [
		{ key: 'job-gc', model: 'graphcast', label: 'GraphCast' },
		{ key: 'job-ai', model: 'aifsens2', label: 'AIFSENS2' }
	];

	// GraphCast leads everything at 1-15. At 16-30 it still leads Brier Skill
	// Score and Brier Score but loses the ROC curve — the disagreement worth surfacing.
	const input = {
		windows: WINDOWS,
		models,
		metricsByJob: {
			'job-gc': metricsFor('graphcast', 0.09, 0.19),
			'job-ai': metricsFor('aifsens2', 0.14, 0.24)
		},
		skillByJob: {
			'job-gc': skillFor('graphcast', 0.24, 0.79, 0.11, 0.62, 0.12),
			'job-ai': skillFor('aifsens2', 0.19, 0.72, 0.06, 0.7, 0.13)
		},
		definitions: DEFINITIONS
	};

	it.each([{ windows: WINDOWS }, { windows: ['1-15'] }])(
		'carries a cell group per model for every window in $windows',
		({ windows }) => {
			const portrait = buildPortrait({ ...input, windows });
			expect(portrait.windows).toEqual(windows);
			for (const row of portrait.rows) {
				expect(Object.keys(row.cellsByWindow)).toEqual(windows);
				for (const window of windows) {
					expect(row.cellsByWindow[window]).toHaveLength(2);
				}
			}
		}
	);

	it.each(['graphcast', 'climatology'])(
		'withholds comparisons only in the window where %s has different cells',
		(model) => {
			const run = structuredClone(input);
			for (const result of Object.values(run.metricsByJob)) {
				for (const row of result.windows) {
					row.coverage = { cells: 1, by_area: { Shewa: 1 }, cell_signature: 'west' };
				}
			}
			const affected = run.metricsByJob['job-gc'].windows.find(
				(row) => row.window === '1-15' && row.model === model
			)!;
			affected.coverage_by_metric = {
				false_alarm_rate: { cells: 1, by_area: { Shewa: 1 }, cell_signature: 'east' }
			};
			const far = buildPortrait(run).rows.find((row) => row.metric === 'false_alarm_rate')!;
			expect(far.unequalCoverage).toEqual(['1-15']);
			expect(far.cellsByWindow['1-15'][0]).toMatchObject({
				value: 0.09,
				rank: null,
				isBest: false,
				skill: null,
				worseThanReference: false
			});
			expect(far.cellsByWindow['16-30'][0].isBest).toBe(true);
		}
	);

	it('shades by distance from that window’s own climatology reference', () => {
		const portrait = buildPortrait(input);
		const far = portrait.rows.find((r) => r.metric === 'false_alarm_rate');
		// Both models beat climatology in both windows, so all four are positive —
		// but each is measured against its own window's reference (0.53 / 0.58),
		// not against the other window.
		expect(far?.cellsByWindow['1-15'][0].skill).toBeCloseTo(1 - 0.09 / 0.53, 6);
		expect(far?.cellsByWindow['16-30'][0].skill).toBeCloseTo(1 - 0.19 / 0.58, 6);
		for (const window of WINDOWS) {
			for (const cell of far?.cellsByWindow[window] ?? []) {
				expect(cell.skill).toBeGreaterThan(0);
			}
		}
	});

	it('grades severity rather than flattening everything below climatology', () => {
		// The real GenCast case: skill degrades with lead time, and the scale has to
		// show that rather than painting every sub-climatology cell identically.
		const worse = {
			...input,
			models: [models[0]],
			metricsByJob: {},
			skillByJob: { 'job-gc': skillFor('graphcast', -0.398, 0.756, -0.571, 0.665) }
		};
		const portrait = buildPortrait(worse);
		const bss = portrait.rows.find((r) => r.metric === 'brier_skill_score');
		const short = bss!.cellsByWindow['1-15'][0].skill!;
		const long = bss!.cellsByWindow['16-30'][0].skill!;
		expect(short).toBeLessThan(0);
		expect(long).toBeLessThan(short);
	});

	it.each([
		{
			case: 'uses zero as the skill-score reference',
			metric: 'brier_skill_score',
			window: '1-15',
			reference: 0
		},
		{
			case: 'uses zero as the skill-score reference',
			metric: 'brier_skill_score',
			window: '16-30',
			reference: 0
		},
		{
			case: 'reads the ROC reference from each window separately',
			metric: 'auc',
			window: '1-15',
			reference: 0.51
		},
		{
			case: 'reads the ROC reference from each window separately',
			metric: 'auc',
			window: '16-30',
			reference: 0.5
		},
		{
			case: 'recovers the Brier reference by averaging the per-bin climatology column',
			metric: 'brier_score',
			window: '1-15',
			reference: 0.14
		}
	])('$case ($metric, $window)', ({ metric, window, reference }) => {
		const row = buildPortrait(input).rows.find((r) => r.metric === metric);
		expect(row?.referenceByWindow[window]).toBeCloseTo(reference);
	});

	it('flags the metric that dissents, and says which window it dissents in', () => {
		const portrait = buildPortrait(input);
		expect(portrait.rows.filter((r) => r.disagrees).map((r) => r.metric)).toEqual(['auc']);
		const auc = portrait.rows.find((r) => r.metric === 'auc');
		expect(auc?.disagreeingWindows).toEqual(['16-30']);
	});

	it('excludes the per-year MAE series', () => {
		expect(buildPortrait(input).rows.map((r) => r.metric)).not.toContain('mae_2019');
	});

	it('flags a model worse than climatology', () => {
		const worse = {
			...input,
			skillByJob: {
				'job-gc': skillFor('graphcast', -0.04, 0.45, -0.1, 0.4),
				'job-ai': skillFor('aifsens2', 0.19, 0.84, 0.06, 0.7)
			}
		};
		const bss = buildPortrait(worse).rows.find((r) => r.metric === 'brier_skill_score');
		expect(bss?.cellsByWindow['1-15'][0].worseThanReference).toBe(true);
		expect(bss?.cellsByWindow['1-15'][1].worseThanReference).toBe(false);
	});

	it('still shades a single-model run, but crowns no winner', () => {
		// The GenCast-only case. Distance from climatology is meaningful with one
		// model, so cells stay informative — unlike rank, which is not.
		const solo = {
			...input,
			models: [models[0]],
			metricsByJob: { 'job-gc': input.metricsByJob['job-gc'] },
			skillByJob: { 'job-gc': input.skillByJob['job-gc'] }
		};
		const portrait = buildPortrait(solo);
		for (const row of portrait.rows) {
			for (const window of WINDOWS) {
				for (const cell of row.cellsByWindow[window]) {
					// "Best of one" is not a claim worth making.
					expect(cell.isBest).toBe(false);
				}
			}
		}
		// Not optional-chained: a missing row must fail loudly rather than quietly
		// asserting against undefined.
		const bss = portrait.rows.find((r) => r.metric === 'brier_skill_score')!;
		expect(bss.cellsByWindow['1-15'][0].skill).not.toBeNull();

		// Ranked Probability Score has no reference on disk, so it carries no signal
		// at all — it must stay unshaded rather than look like a win.
		const rps = portrait.rows.find((r) => r.metric === 'ranked_probability_score')!;
		expect(rps).toBeDefined();
		expect(rps.referenceByWindow['1-15']).toBeNull();
		expect(rps.cellsByWindow['1-15'][0].skill).toBeNull();
		expect(rps.cellsByWindow['1-15'][0].worseThanReference).toBe(false);
	});

	it.each([
		{
			case: 'builds spatial-only rows for a deterministic run',
			drop: 'skillByJob',
			group: 'spatial'
		},
		{
			case: 'builds probabilistic-only rows for an ensemble run with no spatial data',
			drop: 'metricsByJob',
			group: 'probabilistic'
		}
	])('$case', ({ drop, group }) => {
		const rows = buildPortrait({ ...input, [drop]: {} }).rows;
		expect(rows.length).toBeGreaterThan(0);
		expect(rows.every((r) => r.group === group)).toBe(true);
	});

	it('prefers exact overall climatology BS and RPS over legacy bin averages when present', () => {
		const exactSkill: JobSkillScores = {
			job_id: 'job-gc',
			windows: [
				{
					model: 'graphcast',
					window: '1-15',
					overall: {
						brier_score: 0.08,
						brier_score_climatology: 0.16,
						ranked_probability_score: 0.06,
						ranked_probability_score_climatology: 0.12
					},
					bins: [
						{
							bin: 'Days 1-5',
							label: '1-5',
							lead_day_min: 1,
							lead_day_max: 5,
							brier_skill_score: 0.5,
							auc: 0.85,
							auc_ref: 0.52,
							brier_score_forecast: 0.08,
							brier_score_climatology: 0.22
						}
					]
				}
			]
		};
		const portrait = buildPortrait({
			windows: ['1-15'],
			models: [models[0]],
			metricsByJob: {},
			skillByJob: { 'job-gc': exactSkill },
			definitions: [
				...DEFINITIONS,
				{
					id: 'ranked_probability_score',
					label: 'Ranked Probability Score',
					abbreviation: 'RPS',
					unit: 'dimensionless',
					lower_is_better: true,
					description: ''
				}
			]
		});
		const bs = portrait.rows.find((r) => r.metric === 'brier_score')!;
		const rps = portrait.rows.find((r) => r.metric === 'ranked_probability_score')!;
		expect(bs.referenceByWindow['1-15']).toBeCloseTo(0.16);
		expect(bs.cellsByWindow['1-15'][0].skill).toBeCloseTo(0.5);
		expect(rps.referenceByWindow['1-15']).toBeCloseTo(0.12);
		expect(rps.cellsByWindow['1-15'][0].skill).toBeCloseTo(0.5);
	});

	it('computes a reliability calibration row and drops Reliability from notComputed when bins exist', () => {
		expect(
			calibrationError([
				{
					bin_range: '0.0-0.2',
					bin_lower: 0,
					bin_upper: 0.2,
					n_forecasts: 100,
					mean_forecast_prob: 0.1,
					observed_frequency: 0.12,
					frequency: 0.5,
					error_bar: 0.03
				},
				{
					bin_range: '0.8-1.0',
					bin_lower: 0.8,
					bin_upper: 1.0,
					n_forecasts: 100,
					mean_forecast_prob: 0.9,
					observed_frequency: 0.84,
					frequency: 0.5,
					error_bar: 0.04
				}
			])
		).toBeCloseTo(0.04);

		const withReliability = (jobId: string, model: string, obsHigh: number): JobSkillScores => ({
			job_id: jobId,
			windows: [
				{
					model,
					window: '1-15',
					overall: { brier_skill_score: 0.2 },
					bins: [],
					reliability: [
						{
							bin_range: '0.8-1.0',
							bin_lower: 0.8,
							bin_upper: 1.0,
							n_forecasts: 80,
							mean_forecast_prob: 0.9,
							observed_frequency: obsHigh,
							frequency: 1.0,
							error_bar: 0.03
						}
					]
				}
			]
		});

		const portrait = buildPortrait({
			windows: ['1-15'],
			models,
			metricsByJob: {},
			skillByJob: {
				'job-gc': withReliability('job-gc', 'graphcast', 0.88),
				'job-ai': withReliability('job-ai', 'aifsens2', 0.7)
			},
			definitions: DEFINITIONS
		});

		const relRow = portrait.rows.find((r) => r.metric === 'reliability');
		expect(relRow).toBeDefined();
		expect(relRow!.label).toBe('Mean Calibration Error');
		expect(relRow!.lowerIsBetter).toBe(true);
		expect(relRow!.cellsByWindow['1-15'][0].value).toBeCloseTo(0.02);
		expect(relRow!.cellsByWindow['1-15'][0].isBest).toBe(true);
		expect(relRow!.cellsByWindow['1-15'][1].value).toBeCloseTo(0.2);
		expect(portrait.notComputed).not.toContain('Reliability');
	});

	it('derives referenceLabel and mixedReferences from model refModel values', () => {
		const clim = buildPortrait(input);
		expect(clim.referenceLabel).toBe('Traditional Climatology');
		expect(clim.mixedReferences).toBe(false);

		const custom = buildPortrait({
			...input,
			models: [
				{ key: 'job-gc', model: 'graphcast', label: 'GraphCast', refModel: 'aifs' },
				{ key: 'job-ai', model: 'aifsens2', label: 'AIFSENS2', refModel: 'aifs' }
			]
		});
		expect(custom.referenceLabel).toBe('AIFS');
		expect(custom.mixedReferences).toBe(false);

		const mixed = buildPortrait({
			...input,
			models: [
				{ key: 'job-gc', model: 'graphcast', label: 'GraphCast', refModel: 'aifs' },
				{ key: 'job-ai', model: 'aifsens2', label: 'AIFSENS2', refModel: 'climatology' }
			]
		});
		expect(mixed.referenceLabel).toBe('Baseline');
		expect(mixed.mixedReferences).toBe(true);
	});

	it('names climatology for probabilistic rows even when the runs use a reference model', () => {
		const custom = buildPortrait({
			...input,
			models: models.map((model) => ({ ...model, refModel: 'aifs' }))
		});
		const auc = custom.rows.find((r) => r.metric === 'auc')!;
		expect(auc.referenceLabel).toBe('Traditional Climatology');
		// The spatial payloads have no AIFS rows, so the reference fell back to climatology.
		const far = custom.rows.find((r) => r.metric === 'false_alarm_rate')!;
		expect(far.referenceLabel).toBe('Traditional Climatology');
		expect(sharedReferenceLabel(custom.rows)).toBe('Traditional Climatology');
	});

	it('names the reference model where its values were used', () => {
		const withAifs: JobMetrics = {
			...metricsFor('graphcast', 0.09, 0.19),
			windows: [
				...metricsFor('graphcast', 0.09, 0.19).windows,
				{
					window: '1-15',
					model: 'aifs',
					tolerance_days: 3,
					metrics: { false_alarm_rate: stats(0.2) }
				},
				{
					window: '16-30',
					model: 'aifs',
					tolerance_days: 5,
					metrics: { false_alarm_rate: stats(0.3) }
				}
			]
		};
		const portrait = buildPortrait({
			...input,
			models: [{ ...models[0], refModel: 'aifs' }],
			metricsByJob: { 'job-gc': withAifs }
		});
		const far = portrait.rows.find((r) => r.metric === 'false_alarm_rate')!;
		expect(far.referenceLabel).toBe('AIFS');
		expect(far.referenceByWindow['1-15']).toBeCloseTo(0.2);
		expect(sharedReferenceLabel(portrait.rows)).toBe('Reference');
	});

	it('leaves spatial rows without a reference when runs used different reference models', () => {
		const mixed = buildPortrait({
			...input,
			models: [
				{ ...models[0], refModel: 'aifs' },
				{ ...models[1], refModel: 'climatology' }
			]
		});
		const far = mixed.rows.find((r) => r.metric === 'false_alarm_rate')!;
		expect(far.referenceLabel).toBeNull();
		expect(Object.values(far.referenceByWindow).every((value) => value == null)).toBe(true);
		expect(far.cellsByWindow['1-15'].every((cell) => cell.skill == null)).toBe(true);
		// Probabilistic rows are scored against climatology either way.
		expect(mixed.rows.find((r) => r.metric === 'auc')!.referenceLabel).toBe(
			'Traditional Climatology'
		);
	});

	it('leaves every row unshaded and unranked when runs used different onset definitions', () => {
		const portrait = buildPortrait({ ...input, comparable: false });
		for (const row of portrait.rows) {
			expect(row.referenceLabel).toBeNull();
			for (const cells of Object.values(row.cellsByWindow)) {
				expect(cells.every((cell) => cell.skill == null && !cell.isBest)).toBe(true);
				expect(cells.every((cell) => !cell.worseThanReference)).toBe(true);
			}
		}
	});

	it('carries each metric description from its definition', () => {
		const described = buildPortrait({
			...input,
			definitions: DEFINITIONS.map((d) =>
				d.id === 'false_alarm_rate' ? { ...d, description: 'From the server.\n' } : d
			)
		});
		expect(described.rows.find((r) => r.metric === 'false_alarm_rate')!.description).toBe(
			'From the server.'
		);
	});

	it('filters disagreeing metrics scoped to a single window', () => {
		const portrait = buildPortrait(input);
		expect(disagreeingMetricsForWindow(portrait.rows, '1-15')).toEqual([]);
		expect(disagreeingMetricsForWindow(portrait.rows, '16-30').map((r) => r.metric)).toEqual([
			'auc'
		]);
	});

	it('picks the forecast model spatial window and custom refModel reference even when ref_model sorts before model', () => {
		const metricsWithAlphaEarlierRef: JobMetrics = {
			job_id: 'job-gc',
			grid: null,
			bbox: null,
			windows: [
				{
					window: '1-15',
					model: 'aifs',
					tolerance_days: 3,
					metrics: { false_alarm_rate: stats(0.4) }
				},
				{
					window: '1-15',
					model: 'graphcast',
					tolerance_days: 3,
					metrics: { false_alarm_rate: stats(0.1) }
				}
			]
		};

		const portrait = buildPortrait({
			windows: ['1-15'],
			models: [{ key: 'job-gc', model: 'graphcast', label: 'GraphCast', refModel: 'aifs' }],
			metricsByJob: { 'job-gc': metricsWithAlphaEarlierRef },
			skillByJob: {},
			definitions: DEFINITIONS
		});

		const far = portrait.rows.find((r) => r.metric === 'false_alarm_rate')!;
		expect(far.cellsByWindow['1-15'][0].value).toBeCloseTo(0.1);
		expect(far.referenceByWindow['1-15']).toBeCloseTo(0.4);
		expect(far.cellsByWindow['1-15'][0].skill).toBeCloseTo(1 - 0.1 / 0.4, 6);
		expect(far.cellsByWindow['1-15'][0].worseThanReference).toBe(false);
	});

	it('falls back to the first non-reference spatial window for legacy runs and climatology when refModel is absent', () => {
		const legacyMetrics: JobMetrics = {
			job_id: 'job-legacy',
			grid: null,
			bbox: null,
			windows: [
				{
					window: '1-15',
					model: 'climatology',
					tolerance_days: 3,
					metrics: { false_alarm_rate: stats(0.5) }
				},
				{
					window: '1-15',
					model: 'legacy_netcdf_name',
					tolerance_days: 3,
					metrics: { false_alarm_rate: stats(0.2) }
				}
			]
		};

		const portrait = buildPortrait({
			windows: ['1-15'],
			models: [
				{
					key: 'job-legacy',
					model: 'different_job_model_name',
					label: 'Legacy Model',
					refModel: 'missing_ref'
				}
			],
			metricsByJob: { 'job-legacy': legacyMetrics },
			skillByJob: {},
			definitions: DEFINITIONS
		});

		const far = portrait.rows.find((r) => r.metric === 'false_alarm_rate')!;
		expect(far.cellsByWindow['1-15'][0].value).toBeCloseTo(0.2);
		expect(far.referenceByWindow['1-15']).toBeCloseTo(0.5);
	});
});

describe('portraitWindows', () => {
	const metrics = {
		a: {
			job_id: 'a',
			grid: null,
			bbox: null,
			windows: [
				{ window: '16-30', model: 'm', tolerance_days: 5, metrics: {} },
				{ window: '1-15', model: 'climatology', tolerance_days: 3, metrics: {} }
			]
		} as JobMetrics,
		stale: {
			job_id: 'stale',
			grid: null,
			bbox: null,
			windows: [{ window: 'all', model: 'm', tolerance_days: 3, metrics: {} }]
		} as JobMetrics
	};
	const skill = {
		b: { job_id: 'b', windows: [{ model: 'm', window: '1-15', overall: {}, bins: [] }] }
	};

	it('orders windows by lead day and merges both payload families', () => {
		// The climatology-only spatial window doesn't count; 1-15 arrives from the
		// skill payload instead.
		expect(portraitWindows(metrics, skill, ['a', 'b'])).toEqual(['1-15', '16-30']);
	});

	it('ignores cached jobs outside the current run set', () => {
		// The caches are module-level and never pruned, so a previously-viewed run
		// set would otherwise contribute an entire column group of em-dashes.
		expect(portraitWindows(metrics, skill, ['a', 'b'])).not.toContain('all');
		expect(portraitWindows(metrics, skill, ['stale'])).toEqual(['all']);
	});
});
