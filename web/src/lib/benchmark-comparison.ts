import type { Job, JobMetrics, JobSkillScores } from './api/index.js';
import { modelDisplayName } from './model-names.js';
import { summarizeOnsetProvenance, onsetRuleDisplayName } from './onset-rules.js';

export type MapTarget = { modelJobId: string; metric: string };

export function onsetComparison(jobs: Job[], metrics: JobMetrics[], scores: JobSkillScores[] = []) {
	const entries = jobs.flatMap((job) => {
		const reference = job.params?.ref_model?.trim() || 'climatology';
		const spatial =
			metrics
				.find((m) => m.job_id === job.id)
				?.windows.filter(
					(w) => w.model === job.model_name || (w.model !== 'climatology' && w.model !== reference)
				) ?? [];
		const pooled = scores.filter((s) => s.job_id === job.id && s.windows.length);
		return [...spatial, ...pooled].map((entry) => ({
			...entry,
			label: job.model_display_name || modelDisplayName(job.model_name)
		}));
	});
	const details = entries.map((e) => {
		const rule = e.onset_rule ? onsetRuleDisplayName(e.onset_rule) : 'Definition unavailable';
		const params = Object.entries(e.onset_rule_params ?? {})
			.filter(([, v]) => typeof v === 'number' || typeof v === 'boolean' || typeof v === 'string')
			.map(([k, v]) => k.replaceAll('_', ' ') + ' ' + v);
		return e.label + ' — ' + [rule, ...params].join(', ');
	});
	return { ...summarizeOnsetProvenance(entries), details: [...new Set(details)] };
}
export type OnsetComparison = ReturnType<typeof onsetComparison>;
