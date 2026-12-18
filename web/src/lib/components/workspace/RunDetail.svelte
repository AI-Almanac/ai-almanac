<script lang="ts">
	import type { MapTarget, OnsetComparison } from '#lib/benchmark-comparison.js';
	import type { MeasureKey } from '#lib/workspace/skill-by-area.js';
	import ComparisonWarning from '../ComparisonWarning.svelte';
	import { untrack } from 'svelte';
	import {
		failureMessage,
		getJob,
		type ForecastScheduleOut,
		type Job,
		type WorkspaceArtifact
	} from '#lib/api/index.js';
	import AllMetricsPanel from '#lib/components/AllMetricsPanel.svelte';
	import EnableAutoUpdates from '#lib/components/forecast-setup/EnableAutoUpdates.svelte';
	import ScheduleCard from '#lib/components/forecast-setup/ScheduleCard.svelte';
	import { scheduleForJobs } from '#lib/components/forecast-setup/schedule-helpers.js';
	import { useScheduling } from '#lib/components/forecast-setup/scheduling-context.js';
	import ResultsViewer from '#lib/components/ResultsViewer.svelte';
	import BlendResults from '#lib/components/blend/BlendResults.svelte';
	import ForecastMap from '#lib/components/ForecastMap.svelte';
	import SegmentedTabs, { type SegmentedTabOption } from '#lib/components/SegmentedTabs.svelte';
	import {
		areaExport,
		BLEND_STAGE_VIEW,
		headlineModelJobId
	} from '#lib/components/metric-map/stage-map.js';
	import { modelProgress, needsProgress, noFilesWords } from '#lib/workspace/run-lifecycle.js';
	import {
		finishedJobs,
		forecastHistory,
		forecastIssues,
		jobKind,
		type Run
	} from '#lib/workspace/runs.js';
	import FileFamilies from './FileFamilies.svelte';
	import RunProgress from './RunProgress.svelte';
	import SkillByArea from './SkillByArea.svelte';

	const MODELS_VIEW: SegmentedTabOption = {
		value: 'models',
		label: 'Models and map',
		hint: 'The models side by side, then the map'
	};
	const ZONES_VIEW: SegmentedTabOption = {
		value: 'zones',
		label: 'By zone',
		hint: 'Each model’s skill in each area'
	};
	const METRICS_VIEW: SegmentedTabOption = {
		value: 'metrics',
		label: 'All metrics',
		hint: 'Every metric by model and lead time, with skill curves'
	};

	interface Props {
		run: Run;
		onStage?: boolean;
		/** The workspace the run is in; the by-zone view needs it to ask for its table. */
		workspaceId?: string;
		onOpenFile: (file: WorkspaceArtifact) => void;
		onDownload: (file: WorkspaceArtifact) => void;
		onRenameFile?: (file: WorkspaceArtifact, title: string | null) => Promise<void>;
		/** Reopens the run's setup panel pre-filled so a failed run can be adjusted and retried. */
		onRetryRun?: (run: Run) => void | Promise<void>;
		/** The lead-time window the skill maps open on, e.g. from a metrics file. */
		initialWindow?: string;
		/** The forecast the stage header already offers to update, so its schedule card does not repeat it. */
		headerUpdateJobId?: string;
		/** Opens the settings of the schedule that keeps a forecast up to date. */
		onEditSchedule?: (schedule: ForecastScheduleOut) => void;
	}

	let {
		run,
		onStage = true,
		workspaceId,
		onOpenFile,
		onDownload,
		onRenameFile,
		onRetryRun,
		initialWindow,
		headerUpdateJobId,
		onEditSchedule
	}: Props = $props();

	const scheduling = useScheduling();

	let selectedWindow = $derived(initialWindow ?? '');
	let comparison = $state<OnsetComparison>();
	let target = $state<MapTarget>();
	let benchmarkPanel = $state<HTMLElement>();
	let zoneMeasure = $state<MeasureKey>();
	let benchmarkView = $state('models');
	// Skill by zone is worked out for a workspace, so a run shown outside one has no such view.
	const benchmarkViews = $derived(
		workspaceId ? [MODELS_VIEW, ZONES_VIEW, METRICS_VIEW] : [MODELS_VIEW, METRICS_VIEW]
	);
	const mapOffstage = $derived(benchmarkView !== 'models');

	const areaOfInterest = $derived(
		run.jobs.find((job) => job.area_of_interest?.length)?.area_of_interest ?? null
	);
	// A finished run with nothing wrong says so beside its title; anything else is spelled out.
	const showProgress = $derived(needsProgress(modelProgress(run, 0)));

	const completeBenchmarkIds = $derived(
		finishedJobs(run, 'benchmark')
			.map((job) => job.id)
			.sort()
			.join(',')
	);
	const finishedBlends = $derived(finishedJobs(run, 'blend'));
	const completedForecasts = $derived.by(() => {
		if (!run.jobs[0]?.schedule_id) return finishedJobs(run, 'forecast');
		const latest = forecastHistory(run).find((job) => job.status === 'complete');
		return latest ? [latest] : [];
	});
	const issueJobs = $derived(forecastIssues(run));

	function blendSummaryReady(jobId: string): boolean {
		return run.files.some(
			(file) => file.job_id === jobId && file.label.startsWith('summary_models_pooled')
		);
	}

	let jobs = $state<Job[]>([]);
	let loadError = $state<string | null>(null);
	const benchmarkJobs = $derived(run.jobs.filter((job) => jobKind(job) === 'benchmark'));

	// Another run opened in place: nothing of the last one's results may show under it.
	let shownRun: string | null = null;
	$effect(() => {
		const key = run.key;
		untrack(() => {
			if (shownRun !== null && shownRun !== key) {
				selectedWindow = initialWindow ?? '';
				target = undefined;
				zoneMeasure = undefined;
				comparison = undefined;
				jobs = [];
				loadError = null;
				benchmarkView = 'models';
			}
			shownRun = key;
		});
	});

	// Keyed on the id string so live workspace updates do not refetch unchanged jobs.
	$effect(() => {
		const ids = completeBenchmarkIds ? completeBenchmarkIds.split(',') : [];
		let cancelled = false;
		Promise.all(ids.map((id) => getJob(id)))
			.then((loaded) => {
				if (cancelled) return;
				jobs = loaded;
				loadError = null;
			})
			.catch((e) => {
				if (!cancelled) loadError = failureMessage(e);
			});
		return () => {
			cancelled = true;
		};
	});
</script>

<!-- Remounted per run, so its views start fresh rather than as the last run left them. -->
{#key run.key}
	<div class="run-detail">
		{#if showProgress}
			<RunProgress {run} onRetry={onRetryRun} />
		{/if}

		{#if loadError}
			<p class="error">Could not load these results: {loadError}</p>
		{:else if jobs.length > 0}
			<div class="viewer benchmark-panel" bind:this={benchmarkPanel}>
				<SegmentedTabs
					options={benchmarkViews}
					value={benchmarkView}
					onSelect={(value) => (benchmarkView = value)}
					ariaLabel="Benchmark view"
				/>
				{#if workspaceId && benchmarkView === 'zones'}
					{#if comparison?.mismatch}<ComparisonWarning {comparison} />{/if}
					<SkillByArea
						comparable={comparison != null && !comparison.mismatch}
						initialMeasure={zoneMeasure}
						onWindowChange={(w) => (selectedWindow = w)}
						{workspaceId}
						runKey={run.key}
						initialWindow={selectedWindow}
						finishedKey={completeBenchmarkIds}
						jobs={benchmarkJobs}
					/>
				{:else if benchmarkView === 'metrics'}
					<AllMetricsPanel
						{jobs}
						bind:activeWindow={selectedWindow}
						onMap={(value) => {
							target = value;
							benchmarkView = 'models';
						}}
						onZone={workspaceId
							? (value) => {
									benchmarkPanel?.scrollIntoView?.({ block: 'start' });
									zoneMeasure = value;
									benchmarkView = 'zones';
								}
							: undefined}
					/>
				{/if}
				<!-- Kept while another view is shown, so the map comes back as the reader left it. -->
				<div
					class="viewer"
					class:offstage={mapOffstage}
					inert={mapOffstage}
					aria-hidden={mapOffstage}
				>
					<ResultsViewer
						{target}
						onComparison={(value) => (comparison = value)}
						bind:selectedWindow
						{jobs}
						stage={{ areaOfInterest, bestModelJobId: headlineModelJobId(benchmarkJobs) }}
						shown={!mapOffstage}
						onShowAllMetrics={() => (benchmarkView = 'metrics')}
					/>
				</div>
			</div>
		{/if}

		{#each completedForecasts as job (job.id)}
			{@const attachedSchedule = scheduling.enabled
				? job.schedule_id
					? scheduling.schedules.find((schedule) => schedule.id === job.schedule_id)
					: scheduleForJobs(scheduling.schedules, [job.id])
				: null}
			<div class="viewer forecast-map">
				<ForecastMap
					jobId={job.id}
					{onStage}
					{issueJobs}
					blended={job.blended}
					regionId={job.region_id ?? null}
					initialView={BLEND_STAGE_VIEW}
					exportContext={areaExport(job)}
				/>
			</div>
			{#if attachedSchedule}
				<ScheduleCard
					schedule={attachedSchedule}
					showUpdate={job.id !== headerUpdateJobId}
					onEdit={onEditSchedule ? () => onEditSchedule(attachedSchedule) : undefined}
				/>
			{:else if scheduling.enabled}
				<EnableAutoUpdates sourceForecastId={job.id} />
			{/if}
		{/each}

		{#each finishedBlends as job (job.id)}
			<div class="viewer">
				<BlendResults
					jobId={job.id}
					summaryReady={blendSummaryReady(job.id)}
					mapView={BLEND_STAGE_VIEW}
					mapExport={areaExport(job)}
				/>
			</div>
		{/each}

		<section class="files">
			<h3>Files</h3>
			{#if run.files.length === 0}
				<p class="muted">{noFilesWords(run)}</p>
			{:else}
				<FileFamilies files={run.files} onOpen={onOpenFile} {onDownload} onRename={onRenameFile} />
			{/if}
		</section>
	</div>
{/key}

<style>
	.run-detail {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		min-width: 0;
	}
	.viewer {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: 0.6rem;
		min-width: 0;
	}
	/* Out of sight, out of the flow, and still laid out at its real size, so the map
	   inside keeps its canvas and camera. */
	.offstage {
		position: absolute;
		inset: 0;
		overflow: hidden;
		visibility: hidden;
		pointer-events: none;
	}
	/* The map fills its host, so the host sets its shape, as on the Forecasts page.
	   Never taller than the visible stage, so its timeline stays on screen. */
	.forecast-map {
		position: relative;
		width: 100%;
		aspect-ratio: 4 / 3;
		max-height: var(--stage-height, none);
		min-height: min(26rem, var(--stage-height, 26rem));
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		overflow: hidden;
	}
	/* Keep schedules and files mounted for the return to Map, out of the comparison's scroll area. */
	.run-detail:has(:global([data-forecast-comparison]))
		> :global(:not(:has([data-forecast-comparison]))) {
		display: none;
	}
	.forecast-map:has(:global([data-forecast-comparison])) {
		aspect-ratio: auto;
		height: var(--stage-height, auto);
	}
	.files {
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
	}
	h3 {
		margin: 0;
		padding: 0 0.4rem 0.3rem;
		border-bottom: 1px solid var(--color-border);
		font-size: var(--text-size-caption);
		font-weight: 600;
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	.muted {
		margin: 0;
		padding: 0 0.4rem;
		font-size: 0.84rem;
		color: var(--color-text-muted);
	}
	.error {
		margin: 0;
		color: var(--color-danger);
		font-size: 0.86rem;
	}
	.benchmark-panel {
		scroll-margin-top: calc(var(--nav-height, 0rem) + 1rem);
	}
</style>
