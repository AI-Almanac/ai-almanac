<script lang="ts">
	import { untrack } from 'svelte';
	import {
		createForecastSchedule,
		failureMessage,
		getJob,
		type ForecastScheduleOut,
		type Job,
		type WorkspaceArtifact
	} from '$lib/api';
	import AllMetricsPanel from '$lib/components/AllMetricsPanel.svelte';
	import ScheduleList from '$lib/components/forecast-setup/ScheduleList.svelte';
	import ResultsViewer from '$lib/components/ResultsViewer.svelte';
	import BlendResults from '$lib/components/blend/BlendResults.svelte';
	import BlendForecastMap from '$lib/components/BlendForecastMap.svelte';
	import SegmentedTabs, { type SegmentedTabOption } from '$lib/components/SegmentedTabs.svelte';
	import {
		areaExport,
		BLEND_STAGE_VIEW,
		headlineModelJobId
	} from '$lib/components/metric-map/stage-map';
	import { modelProgress, needsProgress, noFilesWords } from '$lib/workspace/run-lifecycle';
	import { finishedJobs, jobKind, type Run } from '$lib/workspace/runs';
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
		/** The workspace the run is in; the by-zone view needs it to ask for its table. */
		workspaceId?: string;
		/** Whether automatic forecast scheduling is enabled for the current user. */
		forecastSchedulingEnabled?: boolean;
		/** Workspace forecast schedules, used to show attached automation on forecast runs. */
		schedules?: ForecastScheduleOut[];
		onOpenFile: (file: WorkspaceArtifact) => void;
		onDownload: (file: WorkspaceArtifact) => void;
		onRenameFile?: (file: WorkspaceArtifact, title: string | null) => Promise<void>;
		onScheduleCreated?: (schedule: ForecastScheduleOut) => Promise<void> | void;
		onSchedulesChanged?: () => Promise<void> | void;
		/** Reopens the run's setup panel pre-filled so a failed run can be adjusted and retried. */
		onRetryRun?: (run: Run) => void | Promise<void>;
		/** The lead-time window the skill maps open on, e.g. from a metrics file. */
		initialWindow?: string;
	}

	let {
		run,
		workspaceId,
		forecastSchedulingEnabled = false,
		schedules = [],
		onOpenFile,
		onDownload,
		onRenameFile,
		onScheduleCreated,
		onSchedulesChanged,
		onRetryRun,
		initialWindow
	}: Props = $props();

	function scheduleForJob(jobId: string): ForecastScheduleOut | null {
		return schedules.find((s) => s.last_job_id === jobId || s.source_forecast_id === jobId) ?? null;
	}

	let enablingForJob = $state<Record<string, boolean>>({});
	let scheduleMessageForJob = $state<Record<string, { tone: 'info' | 'error'; text: string }>>({});

	async function enableAutoUpdates(jobId: string) {
		if (enablingForJob[jobId]) return;
		enablingForJob = { ...enablingForJob, [jobId]: true };
		try {
			const created = await createForecastSchedule({
				source_forecast_id: jobId,
				...(workspaceId ? { workspace_id: workspaceId } : {})
			});
			scheduleMessageForJob = {
				...scheduleMessageForJob,
				[jobId]: { tone: 'info', text: `Automatic updates enabled ("${created.name}").` }
			};
			await onScheduleCreated?.(created);
		} catch (err) {
			scheduleMessageForJob = {
				...scheduleMessageForJob,
				[jobId]: { tone: 'error', text: failureMessage(err) }
			};
		} finally {
			enablingForJob = { ...enablingForJob, [jobId]: false };
		}
	}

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
	const finishedForecasts = $derived(finishedJobs(run, 'forecast'));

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
			<div class="viewer">
				<SegmentedTabs
					options={benchmarkViews}
					value={benchmarkView}
					onSelect={(value) => (benchmarkView = value)}
					ariaLabel="Benchmark view"
				/>
				{#if workspaceId && benchmarkView === 'zones'}
					<SkillByArea
						{workspaceId}
						runKey={run.key}
						{initialWindow}
						finishedKey={completeBenchmarkIds}
						jobs={benchmarkJobs}
					/>
				{:else if benchmarkView === 'metrics'}
					<AllMetricsPanel {jobs} />
				{/if}
				<!-- Kept while another view is shown, so the map comes back as the reader left it. -->
				<div
					class="viewer"
					class:offstage={mapOffstage}
					inert={mapOffstage}
					aria-hidden={mapOffstage}
				>
					<ResultsViewer
						{jobs}
						{initialWindow}
						stage={{ areaOfInterest, bestModelJobId: headlineModelJobId(benchmarkJobs) }}
						shown={!mapOffstage}
						onShowAllMetrics={() => (benchmarkView = 'metrics')}
					/>
				</div>
			</div>
		{/if}

		{#each finishedForecasts as job (job.id)}
			{@const msg = scheduleMessageForJob[job.id]}
			{@const attachedSchedule = scheduleForJob(job.id)}
			<div class="viewer forecast-map">
				<BlendForecastMap
					jobId={job.id}
					regionId={job.region_id ?? null}
					initialView={BLEND_STAGE_VIEW}
					exportContext={areaExport(job)}
				/>
			</div>
			{#if attachedSchedule}
				<ScheduleList schedules={[attachedSchedule]} onChanged={onSchedulesChanged} />
			{:else if forecastSchedulingEnabled}
				<div class="forecast-schedule-bar">
					<button
						type="button"
						class="schedule-btn"
						disabled={Boolean(enablingForJob[job.id])}
						onclick={() => enableAutoUpdates(job.id)}
					>
						{enablingForJob[job.id] ? 'Enabling automatic updates…' : 'Enable automatic updates'}
					</button>
					{#if msg}
						<span class={msg.tone === 'error' ? 'error' : 'schedule-ok'} role="status">
							{msg.text}
						</span>
					{/if}
				</div>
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
	/* The map fills its host, so the host sets its shape, as on the Forecasts page. */
	.forecast-map {
		position: relative;
		width: 100%;
		aspect-ratio: 4 / 3;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		overflow: hidden;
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
	.forecast-schedule-bar {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.6rem;
	}
	.schedule-btn {
		padding: 0.35rem 0.7rem;
		border: 1px solid var(--color-accent-border);
		border-radius: 0.35rem;
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-size: var(--text-size-caption);
		font-weight: 650;
		cursor: pointer;
	}
	.schedule-btn:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}
	.schedule-ok {
		font-size: var(--text-size-caption);
		color: var(--color-accent);
	}
</style>
