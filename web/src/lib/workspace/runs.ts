import type { ForecastSummary, WorkspaceArtifact, WorkspaceJob } from '#lib/api/workspaces.js';
import { modelDisplayName } from '#lib/model-names.js';
import { runTime } from '#lib/run-status.js';
import {
	coverageWords,
	metricCoverage,
	modelWindow,
	sameCoverage
} from '#lib/benchmark-coverage.js';
import { cachedMetricsFor } from '#lib/benchmarks.svelte.js';
import { headlineWindow } from '#lib/metric-comparison.js';
import { groupByTurn, type Analysis } from './analyses';
import {
	FULL_NAME,
	LIST_NAME,
	TITLE_NAME,
	NO_SCOPE,
	nameParts,
	placeName,
	siblingNames,
	type ListName,
	type NameDetail,
	type RunNaming
} from './run-names';
import { forecastKind, issuedPhrase, skillFact } from './summary';

/** A product's current jobs, any earlier scheduled rollouts, and their files. */
export type Run = {
	key: string;
	jobs: WorkspaceJob[];
	previousRollouts?: WorkspaceJob[];
	files: WorkspaceArtifact[];
};

export type FileFamily = {
	name: string;
	files: WorkspaceArtifact[];
};

export type WorkspaceResults = {
	runs: Run[];
	/** Files not made by a run, grouped by the chat turn that made them. */
	analyses: Analysis[];
};

function runKeyOf(job: WorkspaceJob, groupSchedules: boolean): string {
	if (groupSchedules && job.job_type === 'forecast' && job.schedule_id)
		return `schedule:${job.schedule_id}`;
	return job.run_id ?? job.id;
}

export function forecastHistory(run: Run): WorkspaceJob[] {
	return [...run.jobs, ...(run.previousRollouts ?? [])];
}

export function forecastIssues(run: Run): Map<string, WorkspaceJob> {
	const issues = new Map<string, WorkspaceJob>();
	for (const job of forecastHistory(run)) {
		const summary = job.headline;
		if (
			!job.schedule_id ||
			job.blended ||
			job.status !== 'complete' ||
			summary?.kind !== 'forecast'
		)
			continue;
		const date = summary.last_issue_date;
		if (date && date === summary.first_issue_date && !issues.has(date)) issues.set(date, job);
	}
	return issues;
}

function latestCreated(run: Run): string {
	return run.jobs.reduce((latest, job) => (job.created_at > latest ? job.created_at : latest), '');
}

export function groupByRun(
	jobs: WorkspaceJob[],
	artifacts: WorkspaceArtifact[],
	{ groupSchedules = true } = {}
): WorkspaceResults {
	const runs = new Map<string, Run>();
	const runKeyByJob = new Map<string, string>();
	for (const job of jobs) {
		const key = runKeyOf(job, groupSchedules);
		runKeyByJob.set(job.id, key);
		const run = runs.get(key);
		if (run) run.jobs.push(job);
		else runs.set(key, { key, jobs: [job], files: [] });
	}

	for (const run of runs.values()) {
		if (!groupSchedules || !run.jobs[0].schedule_id || run.jobs.length < 2) continue;
		const [latest, ...previous] = run.jobs.sort((left, right) =>
			right.created_at.localeCompare(left.created_at)
		);
		run.jobs = [latest];
		run.previousRollouts = previous;
	}

	const unplaced: WorkspaceArtifact[] = [];
	for (const artifact of artifacts) {
		const keys = runKeysOf(artifact, runKeyByJob);
		for (const key of keys) {
			const run = runs.get(key)!;
			run.files.push(artifact);
		}
		if (keys.length === 0) unplaced.push(artifact);
	}

	const newestFirst = [...runs.values()].sort((a, b) =>
		latestCreated(b).localeCompare(latestCreated(a))
	);
	const analysed = artifacts.filter(
		(artifact) => isDerived(artifact) || unplaced.includes(artifact)
	);
	return { runs: newestFirst, analyses: groupByTurn(analysed) };
}

/** Made by the assistant or by hand from other files, rather than output by a run itself. */
function isDerived(artifact: WorkspaceArtifact): boolean {
	return !artifact.job_id;
}

/** Every linked run the file came from: its own run, or the runs of its inputs. */
function runKeysOf(artifact: WorkspaceArtifact, runKeyByJob: Map<string, string>): string[] {
	const jobIds = artifact.run_job_ids?.length
		? artifact.run_job_ids
		: artifact.job_id
			? [artifact.job_id]
			: [];
	return unique(jobIds.flatMap((jobId) => runKeyByJob.get(jobId) ?? []));
}

function familyName(artifact: WorkspaceArtifact): string {
	if (artifact.group) return artifact.group;
	return artifact.kind ? artifact.kind[0].toUpperCase() + artifact.kind.slice(1) : 'Other';
}

/** Files bucketed by their family (e.g. "Spatial metrics"), in first-seen order. */
export function groupByFamily(artifacts: WorkspaceArtifact[]): FileFamily[] {
	const families = new Map<string, WorkspaceArtifact[]>();
	for (const artifact of artifacts) {
		const name = familyName(artifact);
		families.set(name, [...(families.get(name) ?? []), artifact]);
	}
	return [...families.entries()].map(([name, files]) => ({ name, files }));
}

function unique<T>(values: T[]): T[] {
	return [...new Set(values)];
}

/** The models a job lists, else the one model it names. */
function jobModels(job: WorkspaceJob): string[] {
	const named = job.models.length > 0 ? job.models : job.model_name ? [job.model_name] : [];
	return named.map(modelDisplayName);
}

/** In a fixed order, so two runs of the same models read alike whatever order their jobs came in. */
function runModels(run: Run): string[] {
	return unique(run.jobs.flatMap(jobModels)).sort((a, b) => a.localeCompare(b));
}

export type RunKind = 'benchmark' | 'blend' | 'forecast';

/** A job is a blend or a forecast by its type; any other job scored models, as a benchmark does. */
export function jobKind(job: Pick<WorkspaceJob, 'job_type'>): RunKind {
	return job.job_type === 'blend' || job.job_type === 'forecast' ? job.job_type : 'benchmark';
}

export const RUN_KIND_LABEL: Record<RunKind, string> = {
	benchmark: 'Benchmark',
	blend: 'Blend',
	forecast: 'Forecast'
};

export function runKind(run: Run): RunKind {
	const kinds = run.jobs.map(jobKind);
	if (kinds.includes('forecast')) return 'forecast';
	return kinds.includes('blend') ? 'blend' : 'benchmark';
}

/** The run's finished jobs of a kind. */
export function finishedJobs(run: Run, kind: RunKind): WorkspaceJob[] {
	return run.jobs.filter((job) => jobKind(job) === kind && job.status === 'complete');
}

/** The interactive view a run opens to, named as the user would ask for it. */
const RUN_VIEW_NAME: Record<RunKind, string> = {
	benchmark: 'Skill maps',
	blend: 'Skill map',
	forecast: 'Onset map'
};

/** What opening the run shows beyond its files, or null until a job has something to show. */
export function runView(run: Run): string | null {
	const kind = runKind(run);
	const finished = finishedJobs(run, kind);
	if (finished.length === 0) return null;
	// A forecast without a blend has rainfall to map but no onset probabilities.
	const rawForecast = kind === 'forecast' && !finished.some((job) => job.blended);
	return rawForecast ? 'Rainfall map' : RUN_VIEW_NAME[kind];
}

/**
 * The run the stage opens on before anything is chosen: the newest run with a
 * view, else the newest run at all (still running, so its files and notice).
 */
export function defaultRun(runs: Run[]): Run | null {
	return runs.find((run) => runView(run) !== null) ?? runs[0] ?? null;
}

/** The lead-time window a spatial metrics file holds, e.g. "1-15", which its map opens on. */
export function metricsWindow(file: WorkspaceArtifact): string | null {
	return /^(?:e2s_)?spatial_metrics_.+_(\d+-\d+)$/.exec(file.label)?.[1] ?? null;
}

/** The run a file belongs to, if any. */
export function runOf(file: WorkspaceArtifact, runs: Run[]): Run | null {
	return runs.find((run) => run.files.some((each) => each.id === file.id)) ?? null;
}

export type RunSection = { kind: RunKind; title: string; runs: Run[] };

/** Benchmarks, blends, then forecasts; kinds with no runs are left out. */
export function runsByKind(runs: Run[]): RunSection[] {
	const sections: RunSection[] = [
		{ kind: 'benchmark', title: 'Benchmarks', runs: [] },
		{ kind: 'blend', title: 'Blends', runs: [] },
		{ kind: 'forecast', title: 'Forecasts', runs: [] }
	];
	for (const run of runs) sections.find((section) => section.kind === runKind(run))!.runs.push(run);
	return sections.filter((section) => section.runs.length > 0);
}

/** A blend's job carries the blend's own name rather than a model's. */
function blendNames(run: Run): string[] {
	return unique(run.jobs.flatMap((job) => (job.model_name ? [job.model_name] : [])));
}

function saysAnything(scope: WorkspaceJob['scope']): boolean {
	return Boolean(scope.place || scope.years || scope.lead_days);
}

function benchmarkCoverage(run: Run) {
	const jobs = finishedJobs(run, 'benchmark');
	const metrics = jobs.map((job) => cachedMetricsFor(job.id));
	const headline = runSummary(run);
	const reported = headline?.kind === 'benchmark' ? headline.coverage : null;
	if (!metrics.some(Boolean)) return reported;
	const window = headlineWindow(
		metrics.flatMap(
			(result) =>
				result?.windows.filter((row) => row.model !== 'climatology').map((row) => row.window) ?? []
		)
	);
	if (!window) return 'unknown';
	const counts = metrics.map((result, index) => {
		const row = modelWindow(result, jobs[index].model_name, window);
		return row?.metrics.mean_mae != null ? metricCoverage(row, 'mean_mae') : null;
	});
	if (counts.some((item) => !item)) return 'unknown';
	const first = counts[0];
	if (counts.some((item) => !sameCoverage(item, first))) return 'varied';
	return reported && !sameCoverage(reported, first) ? 'unknown' : first;
}

function benchmarkAreas(run: Run): string[] | null {
	const requested = run.jobs.find((job) => job.area_of_interest?.length)?.area_of_interest ?? null;
	if (!requested || runKind(run) !== 'benchmark') return requested;
	const coverage = benchmarkCoverage(run);
	if (coverage === 'varied') return ['Coverage varies by model'];
	if (coverage && coverage !== 'unknown') return [coverageWords(coverage)];
	return coverage === 'unknown' || runSummary(run)?.kind === 'benchmark'
		? [`Requested ${requested.join(', ')}`]
		: requested;
}

function runNaming(run: Run): RunNaming {
	const isBlend = runKind(run) === 'blend';
	return {
		ownName: isBlend ? blendNames(run).join(', ') || null : null,
		scope: run.jobs.map((job) => job.scope).find(saysAnything) ?? NO_SCOPE,
		areas: benchmarkAreas(run),
		onset: run.jobs.find((job) => job.onset_definition)?.onset_definition ?? null,
		models: isBlend ? [] : runModels(run)
	};
}

/** A run's name at the given level of detail, or its kind when nothing names it. */
function runName(run: Run, detail: NameDetail): string {
	return nameParts(runNaming(run), detail).join(' · ') || RUN_KIND_LABEL[runKind(run)];
}

/**
 * The stage's title, e.g. "Ethiopia · 1998–2024 · Two-stage · AIFS, FuXi · days 1–30"
 * for a benchmark, or "AIFS-FuXi Ethiopia Blend · Ethiopia · 2008–2024" for a blend.
 */
export function runTitle(run: Run): string {
	return runName(run, TITLE_NAME);
}

function sameName(a: ListName, b: ListName): boolean {
	return a.lead === b.lead && a.context === b.context;
}

function repeated(names: ListName[], name: ListName): boolean {
	return names.filter((each) => sameName(each, name)).length > 1;
}

function firstSubmitted(run: Run): string {
	const [submitted] = run.jobs.map((job) => job.created_at).sort();
	return submitted;
}

/** "started Nov 24, 8:12 AM", or when it was submitted for a run yet to start. */
function runStart(run: Run): string {
	const [started] = run.jobs.flatMap((job) => job.started_at ?? []).sort();
	if (started) return `started ${runTime(started)}`;
	return submittedWords(run);
}

function submittedWords(run: Run): string {
	return `submitted ${runTime(firstSubmitted(run))}`;
}

function withStart(name: ListName, run: Run): ListName {
	return { ...name, lead: `${name.lead} · ${runStart(run)}` };
}

/**
 * What each of a group of sibling runs is called in the products list, in the
 * order given: what sets it apart from the others first, with what they share
 * as context. Runs whose short names match are spelled out in full, and runs
 * that still match are told apart by when they started.
 */
export function runListLabels(runs: Run[]): ListName[] {
	if (runs.length < 2) return runs.map((run) => ({ lead: runName(run, LIST_NAME), context: null }));
	const namings = runs.map(runNaming);
	const short = siblingNames(namings, LIST_NAME);
	const full = siblingNames(namings, FULL_NAME);
	const spelled = short.map((name, index) => (repeated(short, name) ? full[index] : name));
	return spelled.map((name, index) =>
		repeated(spelled, name) ? withStart(name, runs[index]) : name
	);
}

function runSummary(run: Run): WorkspaceJob['headline'] {
	return run.jobs.find((job) => job.headline)?.headline ?? null;
}

function forecastHeadline(run: Run): ForecastSummary | null {
	const headline = runSummary(run);
	return headline?.kind === 'forecast' ? headline : null;
}

/**
 * A forecast in the products list, raw or blended alike: its issue dates lead,
 * since that is what a forecaster compares forecasts by, then where it covered
 * (given only when its siblings differ there) and the models it runs.
 */
function forecastListName(run: Run, place: string | null): ListName {
	const headline = forecastHeadline(run);
	const issued = headline && issuedPhrase(headline);
	if (!issued) return { lead: runName(run, LIST_NAME), context: null };
	const context = [place, runModels(run).join(', ')].filter(Boolean).join(' · ');
	return { lead: issued, context: context || null };
}

/**
 * Each of a group of sibling forecasts named; where names match they are told apart
 * by when they were submitted, the time the line beneath each name gives too.
 */
export function forecastListNames(runs: Run[]): ListName[] {
	const places = runs.map((run) => placeName(runNaming(run), LIST_NAME));
	const placesVary = unique(places).length > 1;
	const names = runs.map((run, index) => forecastListName(run, placesVary ? places[index] : null));
	return names.map((name, index) =>
		repeated(names, name)
			? { ...name, lead: `${name.lead} · ${submittedWords(runs[index])}` }
			: name
	);
}

export function findRunByJobs(runs: Run[], jobIds: string[]): Run | null {
	const wanted = new Set(jobIds);
	return runs.find((run) => forecastHistory(run).some((job) => wanted.has(job.id))) ?? null;
}

/** The chat refers to files by id or by label; ids win when both match. */
export function resolveArtifact(
	artifacts: WorkspaceArtifact[],
	ref: string
): WorkspaceArtifact | null {
	return (
		artifacts.find((artifact) => artifact.id === ref) ??
		artifacts.find((artifact) => artifact.label === ref) ??
		null
	);
}

export function jobStatusMap(jobs: WorkspaceJob[]): Record<string, string> {
	return Object.fromEntries(jobs.map((job) => [job.id, job.status]));
}

/**
 * The quieter line beneath a result row's name: the blend's skill, the best
 * model of a benchmark run, or what a forecast was made from and when it was
 * submitted. Null until the server has read it.
 */
export function runHeadline(run: Run): string | null {
	const headline = runSummary(run);
	if (!headline) return null;
	if (
		headline.kind === 'benchmark' &&
		run.jobs.some((job) => job.area_of_interest?.length) &&
		typeof benchmarkCoverage(run) === 'string'
	)
		return null;
	if (headline.kind !== 'forecast') return skillFact(headline).headline;
	return `${forecastKind(headline)} · ${submittedWords(run)}`;
}
