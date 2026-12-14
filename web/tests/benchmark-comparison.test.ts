import { describe, expect, it } from 'vitest';

import type { Job, JobMetrics } from '../src/lib/api';
import { onsetComparison } from '../src/lib/benchmark-comparison';

type Rule = { onset_rule: string; onset_rule_params: Record<string, unknown>; fingerprint: string };

function metrics(jobId: string, windows: { model: string; rule: Rule }[]): JobMetrics {
	return {
		job_id: jobId,
		grid: null,
		bbox: null,
		windows: windows.map(({ model, rule }) => ({
			window: '1-15',
			model,
			tolerance_days: 3,
			metrics: {},
			onset_rule: rule.onset_rule,
			onset_rule_params: rule.onset_rule_params,
			onset_rule_fingerprint: rule.fingerprint
		}))
	} as unknown as JobMetrics;
}

const job = (id: string, model: string, label: string, refModel?: string) =>
	({ id, model_name: model, model_display_name: label, params: { ref_model: refModel } }) as Job;

const rule = (fingerprint: string, months: number[]): Rule => ({
	onset_rule: 'rainfall_threshold',
	onset_rule_params: { wet_day_mm: 1, months },
	fingerprint
});

describe('comparing the onset definitions of runs', () => {
	it('shows the setting that differs, even when it is a list', () => {
		const comparison = onsetComparison(
			[job('a', 'aifs', 'AIFS'), job('b', 'fuxi', 'FuXi')],
			[
				metrics('a', [{ model: 'aifs', rule: rule('f1', [6, 7]) }]),
				metrics('b', [{ model: 'fuxi', rule: rule('f2', [6, 8]) }])
			]
		);

		expect(comparison.mismatch).toBe(true);
		expect(comparison.details).toHaveLength(2);
		expect(comparison.details[0]).toContain('AIFS');
		expect(comparison.details[0]).toContain('months 6 / 7');
		expect(comparison.details[1]).toContain('months 6 / 8');
	});

	it('leaves out the reference model a run was scored against', () => {
		const comparison = onsetComparison(
			[job('a', 'fuxi', 'FuXi', 'aifs')],
			[
				metrics('a', [
					{ model: 'fuxi', rule: rule('f1', [6]) },
					{ model: 'aifs', rule: rule('f2', [7]) },
					{ model: 'climatology', rule: rule('f3', [8]) }
				])
			]
		);

		expect(comparison.mismatch).toBe(false);
		expect(comparison.details).toHaveLength(1);
	});
});
