/** Where a new run started from the workspace begins: an earlier run, a draft, or nothing. */
import type { BlendRunSpec } from '#lib/api/chat.js';
import type { DataSource } from '#lib/api/data-sources.js';
import type { FocusAreaValue, Job } from '#lib/api/jobs.js';
import type { WorkspaceJob } from '#lib/api/workspaces.js';
import type {
	BenchmarkStart,
	SharedParamValue
} from '#lib/components/benchmark-setup/setup-form.svelte.js';
import type { BenchmarkDraft, BlendDraft, ForecastDraft } from '#lib/interface-actions/actions.js';
import type { PanelRequest } from './panels';
import { groupByRun, jobKind, runKind, type RunKind } from './runs';

/** The workspace's most recent finished blend, which a new forecast starts from; null without one. */
export function latestBlendId(jobs: WorkspaceJob[]): string | null {
	const finished = jobs.filter((job) => jobKind(job) === 'blend' && job.status === 'complete');
	const newest = finished.reduce<WorkspaceJob | null>(
		(latest, job) => (latest && latest.created_at >= job.created_at ? latest : job),
		null
	);
	return newest?.id ?? null;
}

/** The workspace's most recent blend job, finished or not, which a new blend starts from. */
export function latestBlendJobId(jobs: WorkspaceJob[]): string | null {
	const blends = jobs.filter((job) => jobKind(job) === 'blend');
	const newest = blends.reduce<WorkspaceJob | null>(
		(latest, job) => (latest && latest.created_at >= job.created_at ? latest : job),
		null
	);
	return newest?.id ?? null;
}

/** The jobs of the workspace's most recent benchmark; none when it has no benchmark. */
export function latestBenchmarkJobIds(jobs: WorkspaceJob[]): string[] {
	const latest = groupByRun(jobs, []).runs.find((run) => runKind(run) === 'benchmark');
	return latest ? latest.jobs.map((job) => job.id) : [];
}

// What makes up an onset definition & verification setup among a benchmark's settings.
const ONSET_DEFINITION_KEYS = [
	'onset_rule',
	'onset_rule_params',
	'wet_threshold',
	'wet_init',
	'wet_spell',
	'dry_spell',
	'dry_extent',
	'mok',
	'fallback_date',
	'thresh_file',
	'thresh_var',
	'verification_window_list',
	'tolerance_days_list',
	'day_bins',
	'ref_model_source_id',
	'onset_percentage_threshold'
] as const;

function carriedSettings(params: Job['params']): Record<string, SharedParamValue> {
	const carried: Record<string, SharedParamValue> = {};
	if (params?.focus_area) carried.focus_area = params.focus_area;
	for (const key of ONSET_DEFINITION_KEYS) {
		const value = params?.[key];
		if (value !== undefined && value !== null) carried[key] = value;
	}
	return carried;
}

/**
 * The model as the setup form lists it: by the forecast data it was scored from. A
 * job's own model name is what the scoring run called it, which the form never offers.
 */
function formModelId(job: Job): string {
	return job.model_source_id ?? job.model_name;
}

/**
 * What a new benchmark begins from, given the jobs of an earlier one: its region,
 * observations, models, area of interest and onset definition. Evaluation years
 * are left to the form's defaults.
 */
export function benchmarkStart(jobs: Job[]): BenchmarkStart | null {
	const first = jobs[0];
	if (!first) return null;
	const maxForecastDay = first.params?.max_forecast_day;
	return {
		regionId: first.region_id ?? first.params?.region ?? '',
		datasetId: first.dataset_id,
		modelIds: [...new Set(jobs.map(formModelId))],
		...(typeof maxForecastDay === 'number' && { forecastWindowDays: maxForecastDay }),
		sharedParams: carriedSettings(first.params)
	};
}

/**
 * What a new benchmark begins from when something supplied a draft. A draft that
 * names observations but no region takes the region those observations are for.
 */
export function benchmarkStartFromDraft(
	draft: BenchmarkDraft,
	datasets: { id: string; region?: string | null }[],
	area?: FocusAreaValue | null
): BenchmarkStart {
	const dataset = datasets.find((candidate) => candidate.id === draft.dataset_id);
	const focus = draft.focus_area === undefined ? area : draft.focus_area;
	return {
		regionId: draft.region_id ?? dataset?.region ?? '',
		datasetId: draft.dataset_id ?? '',
		modelIds: draft.model_ids,
		sharedParams: focus ? { focus_area: focus } : {}
	};
}

export type BenchmarkStartSource = 'draft' | 'previous' | 'area';

export type ResolvedBenchmarkStart = {
	start: BenchmarkStart;
	source: BenchmarkStartSource;
};

const BENCHMARK_START_NOTES: Record<BenchmarkStartSource, string> = {
	draft: 'Filled in by the assistant. Check it over and change anything before you run it.',
	previous:
		'Starts from this workspace’s most recent benchmark: its region, observations, models, area of interest and onset definition. Change anything before you run it.',
	area: 'Starts in this workspace’s study area. Choose observations and models to run it.'
};

export function benchmarkStartNote(source: BenchmarkStartSource | null): string | null {
	return source ? BENCHMARK_START_NOTES[source] : null;
}

/** Picks what a new benchmark starts from, recording whether it came from a draft, a past run, or the study area. */
export function resolveBenchmarkStart(options: {
	draft?: BenchmarkDraft;
	previous: BenchmarkStart | null;
	area?: FocusAreaValue | null;
	datasets: { id: string; region?: string | null }[];
}): ResolvedBenchmarkStart | null {
	if (options.draft) {
		return {
			start: benchmarkStartFromDraft(options.draft, options.datasets, options.area),
			source: 'draft'
		};
	}
	if (options.previous) {
		return {
			start: options.previous,
			source: 'previous'
		};
	}
	if (options.area) {
		return {
			start: benchmarkStartFromDraft({ model_ids: [], focus_area: options.area }, options.datasets),
			source: 'area'
		};
	}
	return null;
}

/** What a workspace starts a new blend from where the blend leaves a field unset. */
export type BlendDefaults = {
	area?: FocusAreaValue | null;
	/** Where a new blend here searches for onset when it names no date, as the workspace settings give it. */
	blendSearchStart?: string | null;
	blendIssueEnd?: string | null;
	referenceOnset?: string | null;
};

/** A draft as the blend form takes a setup: every field present, with unset onset dates filled from the workspace's season and reference onset. */
export function blendSetupFromDraft(draft: BlendDraft, defaults: BlendDefaults = {}): BlendRunSpec {
	return {
		intent: '',
		name: draft.name ?? '',
		obs_dataset_id: draft.obs_dataset_id ?? null,
		model_ids: draft.model_ids,
		model_names: [],
		training_years: draft.training_years ?? '',
		cv_holdout_years: draft.cv_holdout_years ?? '',
		forecast_years: draft.forecast_years ?? '',
		true_holdout_years: draft.true_holdout_years ?? '',
		formula_text: draft.formula_text ?? '',
		focus_area: draft.focus_area === undefined ? (defaults.area ?? null) : draft.focus_area,
		threshold_mm: draft.threshold_mm ?? null,
		cutoff_month_day: draft.cutoff_month_day || defaults.blendSearchStart || '',
		issue_end_month_day: draft.issue_end_month_day || defaults.blendIssueEnd || '',
		ref_onset_month_day: draft.ref_onset_month_day || defaults.referenceOnset || '',
		status: 'collecting',
		missing_fields: [],
		assumptions: []
	};
}

export type MatchableSource = Pick<DataSource, 'id' | 'name'> & {
	path?: string;
	region?: string | null;
	metadata?: Record<string, unknown>;
};

function trimTrailingSlash(path: string): string {
	return path.replace(/\/+$/, '');
}

function slugKey(text: string): string {
	return text
		.trim()
		.toLowerCase()
		.replace(/[^a-z0-9]+/g, '_')
		.replace(/^_+|_+$/g, '');
}

function matchObsSource(job: Job, obsSources: MatchableSource[]): MatchableSource | null {
	if (job.dataset_id) {
		const byId = obsSources.find((source) => source.id === job.dataset_id);
		if (byId) return byId;
	}
	if (job.obs_dir) {
		const targetDir = trimTrailingSlash(job.obs_dir);
		const byPath = obsSources.find(
			(source) => source.path && trimTrailingSlash(source.path) === targetDir
		);
		if (byPath) return byPath;
	}
	const names = [job.dataset_id, job.params?.obs].filter((value): value is string =>
		Boolean(value)
	);
	for (const candidate of names) {
		const key = slugKey(candidate);
		const byName = obsSources.find((source) => slugKey(source.name) === key);
		if (byName) return byName;
	}
	return null;
}

function matchModelSource(
	job: Job,
	modelSources: MatchableSource[],
	preferredRegion: string | null
): string | null {
	if (job.model_source_id) {
		const bySourceId = modelSources.find((source) => source.id === job.model_source_id);
		if (bySourceId) return bySourceId.id;
	}
	if (job.model_name) {
		const byId = modelSources.find((source) => source.id === job.model_name);
		if (byId) return byId.id;
	}
	if (job.model_dir) {
		const targetDir = trimTrailingSlash(job.model_dir);
		const byPath = modelSources.find(
			(source) => source.path && trimTrailingSlash(source.path) === targetDir
		);
		if (byPath) return byPath.id;
	}
	const keys = new Set(
		[job.model_name, job.model_display_name]
			.filter((value): value is string => Boolean(value))
			.map(slugKey)
	);
	if (keys.size === 0) return null;
	const matching = modelSources.filter((source) => {
		if (keys.has(slugKey(source.name))) return true;
		const rompName = source.metadata?.romp_name;
		return typeof rompName === 'string' && keys.has(slugKey(rompName));
	});
	if (matching.length === 0) return null;
	const inRegion = preferredRegion
		? matching.find((source) => source.region === preferredRegion)
		: undefined;
	return (inRegion ?? matching[0]).id;
}

/** A new blend seeded from an earlier blend job, falling back to the workspace's study area and season when unset. */
export function blendSetupFromBlendJob(job: Job, defaults: BlendDefaults = {}): BlendRunSpec {
	const params = job.blend_params;
	return blendSetupFromDraft(
		{
			obs_dataset_id: job.dataset_id || undefined,
			model_ids: [...(job.model_source_ids ?? [])],
			training_years: params?.training_years ?? undefined,
			cv_holdout_years: params?.cv_holdout_years ?? undefined,
			forecast_years: params?.forecast_years ?? undefined,
			true_holdout_years: params?.true_holdout_years ?? undefined,
			formula_text: params?.formula_text ?? undefined,
			threshold_mm: params?.threshold_mm ?? undefined,
			cutoff_month_day: params?.cutoff_month_day ?? undefined,
			issue_end_month_day: params?.issue_end_month_day ?? undefined,
			ref_onset_month_day: params?.ref_onset_month_day ?? params?.mok_month_day ?? undefined,
			focus_area: params?.focus_area ?? defaults.area ?? undefined
		},
		defaults
	);
}

/** A new blend seeded from an earlier benchmark's observations, models and study area, plus the workspace season. */
export function blendSetupFromBenchmarkJobs(
	jobs: Job[],
	context: BlendDefaults & {
		obsSources: MatchableSource[];
		modelSources: MatchableSource[];
	}
): BlendRunSpec | null {
	const first = jobs[0];
	if (!first) return null;
	const matchedObs = matchObsSource(first, context.obsSources);
	const preferredRegion = matchedObs?.region ?? first.region_id ?? first.params?.region ?? null;
	const modelIds = [
		...new Set(
			jobs
				.map((job) => matchModelSource(job, context.modelSources, preferredRegion))
				.filter((id): id is string => id !== null)
		)
	];
	if (!matchedObs && modelIds.length === 0) return null;
	const focusArea = first.params?.focus_area ?? context.area ?? undefined;
	return blendSetupFromDraft(
		{
			obs_dataset_id: matchedObs?.id,
			model_ids: modelIds,
			focus_area: focusArea
		},
		context
	);
}

export type BlendStartSource =
	'draft' | 'previous_blend' | 'previous_benchmark' | 'workspace_defaults';

export type ResolvedBlendStart = {
	spec: BlendRunSpec;
	source: BlendStartSource;
	note: string;
};

const legacyComparisonNote =
	' The earlier blend used June 2 as a separate cutoff for individual models. This run uses the same earliest onset for observations and models.';

export function blendStartNote(
	source: BlendStartSource | null,
	context: { hasArea?: boolean; searchesFromSeason?: boolean } = {}
): string | null {
	if (!source) return null;
	if (source === 'draft') {
		return 'Filled in by the assistant. Check it over and change anything before you train it.';
	}
	if (source === 'previous_blend') {
		return 'Starts from this workspace’s most recent blend: its observations, models, year split, study area and onset definition. Give this blend a name and change anything before you train it.';
	}
	if (source === 'previous_benchmark') {
		return context.searchesFromSeason
			? 'Starts from this workspace’s most recent benchmark and uses the workspace season for issue dates. Name the blend and check the years before training.'
			: 'Starts from this workspace’s most recent benchmark: its observations, models and study area. Name the blend and check the years before you train it.';
	}
	if (context.hasArea && context.searchesFromSeason) {
		return 'Uses the workspace study area and season for issue dates. Choose observations and models to train a blend.';
	}
	if (context.searchesFromSeason) {
		return 'Uses the workspace season for issue dates. Choose observations and models to train a blend.';
	}
	if (context.hasArea) {
		return 'Starts in this workspace’s study area. Choose observations and models to train a blend.';
	}
	return 'Uses the workspace reference date as the earliest possible onset. Choose observations and models to train a blend.';
}

/** Picks what a new blend starts from across draft, most recent blend, most recent benchmark, and workspace settings. */
export function resolveBlendStart(
	options: BlendDefaults & {
		draft?: BlendDraft;
		previousBlend?: Job | null;
		previousBenchmark?: Job[];
		obsSources: MatchableSource[];
		modelSources: MatchableSource[];
	}
): ResolvedBlendStart | null {
	const hasArea = Boolean(options.area);
	const searchesFromSeason = Boolean(options.blendSearchStart);
	if (options.draft) {
		return {
			spec: blendSetupFromDraft(options.draft, options),
			source: 'draft',
			note: options.draft.retryFrom
				? 'Review the settings from the failed blend before training again.' +
					(options.draft.retryFrom === 'legacy' ? legacyComparisonNote : '')
				: blendStartNote('draft')!
		};
	}
	if (options.previousBlend) {
		return {
			spec: blendSetupFromBlendJob(options.previousBlend, options),
			source: 'previous_blend',
			note:
				blendStartNote('previous_blend')! +
				(options.previousBlend.blend_params?.fixed_cutoff_month_day ? '' : legacyComparisonNote)
		};
	}
	if (options.previousBenchmark && options.previousBenchmark.length > 0) {
		const fromBenchmark = blendSetupFromBenchmarkJobs(options.previousBenchmark, options);
		if (fromBenchmark) {
			return {
				spec: fromBenchmark,
				source: 'previous_benchmark',
				note: blendStartNote('previous_benchmark', { searchesFromSeason })!
			};
		}
	}
	if (hasArea || searchesFromSeason || Boolean(options.referenceOnset)) {
		return {
			spec: blendSetupFromDraft(
				{
					model_ids: [],
					...(options.area ? { focus_area: options.area } : {})
				},
				options
			),
			source: 'workspace_defaults',
			note: blendStartNote('workspace_defaults', { hasArea, searchesFromSeason })!
		};
	}
	return null;
}

function definedFields<T extends object>(draft: T): T {
	return Object.fromEntries(Object.entries(draft).filter(([, value]) => value !== undefined)) as T;
}

function fullJobKind(job: Job): RunKind {
	if (job.job_type === 'forecast' || job.job_type === 'blend') return job.job_type;
	if (job.job_type === 'benchmark') return 'benchmark';
	if (job.blend_id != null || job.forecast_model_ids != null) return 'forecast';
	if (job.blend_params != null || job.blend_name != null) return 'blend';
	return 'benchmark';
}

function retryForecastDraft(job: Job): ForecastDraft {
	const models = job.forecast_model_ids?.length
		? [...job.forecast_model_ids]
		: [...(job.model_source_ids ?? [])];
	return definedFields({
		blend_id: job.blend_id || undefined,
		models
	});
}

function retryBlendDraft(job: Job): BlendDraft {
	const params = job.blend_params;
	return definedFields({
		retryFrom: params?.fixed_cutoff_month_day ? 'aligned' : 'legacy',
		name: job.blend_name || undefined,
		obs_dataset_id: job.dataset_id || undefined,
		model_ids: [...(job.model_source_ids ?? [])],
		training_years: params?.training_years || undefined,
		cv_holdout_years: params?.cv_holdout_years || undefined,
		forecast_years: params?.forecast_years || undefined,
		true_holdout_years: params?.true_holdout_years || undefined,
		formula_text: params?.formula_text || undefined,
		focus_area: params?.focus_area ?? undefined,
		threshold_mm: params?.threshold_mm ?? undefined,
		cutoff_month_day: params?.cutoff_month_day || undefined,
		issue_end_month_day: params?.issue_end_month_day || undefined,
		ref_onset_month_day: params?.ref_onset_month_day || params?.mok_month_day || undefined
	});
}

function retryBenchmarkDraft(jobs: Job[]): BenchmarkDraft {
	const first = jobs[0];
	const regionId = first.region_id || first.params?.region || undefined;
	return definedFields({
		region_id: regionId,
		dataset_id: first.dataset_id || undefined,
		model_ids: [...new Set(jobs.map(formModelId).filter(Boolean))],
		focus_area: first.params?.focus_area ?? undefined
	});
}

/** Rebuilds a setup-panel request with a draft carrying a failed run's settings, so the user can edit and retry it. */
export function retryPanelForJobs(jobs: Job[]): PanelRequest | null {
	const first = jobs[0];
	if (!first) return null;
	const kinds = jobs.map(fullJobKind);
	if (kinds.includes('forecast')) {
		return { panel: 'forecast_setup', draft: retryForecastDraft(first) };
	}
	if (kinds.includes('blend')) {
		return { panel: 'blend_setup', draft: retryBlendDraft(first) };
	}
	return { panel: 'benchmark_setup', draft: retryBenchmarkDraft(jobs) };
}

/** What the setup panel says when a run started but could not be put into the workspace. */
export function attachFailure(kind: RunKind): string {
	return `The ${kind} started, but it could not be added to this workspace. Add it with New → Add an existing run.`;
}
