<script lang="ts">
	import { untrack } from 'svelte';
	import { exposeHeight } from '#lib/attachments/expose-height.js';
	import {
		downloadWorkspaceArtifact,
		failureMessage,
		type WorkspaceArtifact,
		type WorkspaceDetail
	} from '#lib/api/index.js';
	import {
		backLink,
		keepView,
		KEPT_VIEWS,
		type CanvasView,
		type KeptView
	} from '#lib/workspace/canvas-view.js';
	import {
		defaultRun,
		metricsWindow,
		runKind,
		runOf,
		runTitle,
		runView,
		RUN_KIND_LABEL,
		type Run,
		type WorkspaceResults
	} from '#lib/workspace/runs.js';
	import type { Analysis } from '#lib/workspace/analyses.js';
	import { analysisFileName } from '#lib/workspace/supporting.js';
	import ArtifactDetail from './ArtifactDetail.svelte';
	import DeleteRun from './DeleteRun.svelte';
	import RunDetail from './RunDetail.svelte';
	import RunStatusIndicator from './RunStatusIndicator.svelte';
	import ScheduleDetail from './ScheduleDetail.svelte';
	import { useScheduling } from '#lib/components/forecast-setup/scheduling-context.js';

	interface Props {
		workspace: WorkspaceDetail;
		/** The workspace's runs and analyses, grouped once by the page. */
		results: WorkspaceResults;
		/** Analyses hidden from the list, whose files can still be opened, e.g. from the chat. */
		hiddenAnalyses?: Analysis[];
		view: CanvasView;
		onNavigate: (view: CanvasView) => void;
		onOpenTurn?: (turnId: string) => void;
		onRenameFile?: (file: WorkspaceArtifact, title: string | null) => Promise<void>;
		/** Deletes the open run's jobs; without it, runs cannot be deleted here. */
		onDeleteRun?: (jobIds: string[]) => Promise<void>;
		/** Removes the open run from this workspace without deleting the underlying jobs. */
		onRemoveRun?: (jobIds: string[]) => Promise<void>;
		/** Reopens setup with a failed run's settings so the user can edit and retry it. */
		onRetryRun?: (run: Run) => void | Promise<void>;
		/** The forecast that can be brought up to date, and how to ask for it; its run offers the update. */
		forecastUpdate?: {
			jobId: string;
			request: () => Promise<{ up_to_date: boolean } | void> | void;
			onAskChanged?: () => void;
		};
	}

	let {
		workspace,
		results,
		hiddenAnalyses = [],
		view,
		onNavigate,
		onOpenTurn,
		onRenameFile,
		onDeleteRun,
		onRemoveRun,
		onRetryRun,
		forecastUpdate
	}: Props = $props();

	/** A product the stage can show, keyed so that going back to it finds the same view. */
	type StageTarget =
		| { key: string; kind: 'run'; runKey: string; window?: string }
		| { key: string; kind: 'file'; artifactId: string; fromRunKey: string | null };
	type StageView = StageTarget & KeptView;

	let downloadError = $state<string | null>(null);
	let updatingForecast = $state(false);
	let updateNotice = $state<string | null>(null);
	let updateError = $state<string | null>(null);

	$effect(() => {
		void openRun?.key;
		updateNotice = null;
		updateError = null;
	});

	async function runForecastUpdate() {
		if (!updatable || updatingForecast) return;
		updatingForecast = true;
		updateNotice = null;
		updateError = null;
		try {
			const outcome = await updatable.request();
			if (outcome && outcome.up_to_date) {
				updateNotice = 'Already up to date — no new issue dates yet.';
			}
		} catch (e) {
			updateError = `Could not update forecast: ${failureMessage(e)}`;
		} finally {
			updatingForecast = false;
		}
	}

	// The stage lands on the newest run until one is chosen.
	const openRun = $derived(
		view.kind === 'run'
			? (results.runs.find((run) => run.key === view.runKey) ?? null)
			: view.kind === 'overview'
				? defaultRun(results.runs)
				: null
	);
	const scheduling = useScheduling();
	const openSchedule = $derived(
		view.kind === 'schedule'
			? (scheduling.schedules.find((s) => s.id === view.scheduleId) ?? null)
			: null
	);
	const updatable = $derived(
		openRun?.jobs.some((job) => job.id === forecastUpdate?.jobId) ? forecastUpdate : undefined
	);
	const back = $derived(backLink(view, results.runs.length > 0));
	const openFile = $derived(
		view.kind === 'file'
			? (workspace.artifacts.find((file) => file.id === view.artifactId) ?? null)
			: null
	);

	// A run opened on a lead-time window is its own view: the map starts on that window.
	const target = $derived.by((): StageTarget | null => {
		if (openRun) {
			const window = view.kind === 'run' ? view.window : undefined;
			const key = window ? `run:${openRun.key}@${window}` : `run:${openRun.key}`;
			return { key, kind: 'run', runKey: openRun.key, window };
		}
		if (openFile) {
			const fromRunKey = view.kind === 'file' ? view.runKey : null;
			return { key: `file:${openFile.id}`, kind: 'file', artifactId: openFile.id, fromRunKey };
		}
		return null;
	});
	const targetKey = $derived(target?.key ?? null);

	// Each product keeps its own view while the stage shows others, so going back to one
	// finds its data, map settings and scroll as they were left, with nothing fetched again.
	let kept = $state<StageView[]>([]);
	let uses = 0;
	$effect(() => {
		if (targetKey === null) return;
		untrack(() => {
			if (target) kept = keepView(kept, { ...target, usedAt: ++uses }, KEPT_VIEWS);
		});
	});

	function runNamed(runKey: string | null): Run | null {
		return results.runs.find((run) => run.key === runKey) ?? null;
	}

	function fileNamed(artifactId: string): WorkspaceArtifact | null {
		return workspace.artifacts.find((file) => file.id === artifactId) ?? null;
	}

	/** A file named among the others its analysis made, so a script says what it made. */
	function nameInAnalysis(file: WorkspaceArtifact): string {
		const analysis = [...results.analyses, ...hiddenAnalyses].find((entry) =>
			entry.files.some((f) => f.id === file.id)
		);
		return analysisFileName(file, analysis?.files ?? [file]);
	}

	/** Where a file can be explored: its run's view, on the file's own lead-time window. */
	function mapViewOf(file: WorkspaceArtifact) {
		const run = runOf(file, results.runs);
		const name = run ? runView(run) : null;
		if (!run || !name) return undefined;
		const window = metricsWindow(file) ?? undefined;
		return { name, onOpen: () => onNavigate({ kind: 'run', runKey: run.key, window }) };
	}

	function showFile(file: WorkspaceArtifact, fromRun: Run | null = null) {
		onNavigate({ kind: 'file', artifactId: file.id, runKey: fromRun?.key ?? null });
	}

	async function download(file: WorkspaceArtifact) {
		try {
			await downloadWorkspaceArtifact(workspace.id, file);
			downloadError = null;
		} catch (e) {
			downloadError = failureMessage(e);
		}
	}
</script>

<div class="canvas">
	{#if view.kind === 'file'}
		{#if back}
			<header class="canvas-head">
				<button type="button" class="link back" onclick={() => onNavigate(back.view)}>
					{back.label}
				</button>
			</header>
		{/if}
	{:else if openRun}
		<header class="canvas-head">
			<div class="run-heading">
				<div class="run-name">
					<div class="run-meta">
						<p class="eyebrow">{RUN_KIND_LABEL[runKind(openRun)]}</p>
						<RunStatusIndicator run={openRun} />
					</div>
					<h2>{runTitle(openRun)}</h2>
				</div>
				<div class="run-actions">
					{#if updatable}
						<button
							type="button"
							class="update"
							disabled={updatingForecast}
							onclick={runForecastUpdate}
						>
							{updatingForecast ? 'Checking…' : 'Update forecast'}
						</button>
						{#if updatable.onAskChanged}
							<button type="button" class="link" onclick={updatable.onAskChanged}>
								Ask what changed
							</button>
						{/if}
					{/if}
					{#if onDeleteRun || onRemoveRun}
						{#key openRun.jobs[0]?.schedule_id ? openRun.jobs[0].id : openRun.key}
							<DeleteRun run={openRun} onDelete={onDeleteRun} onRemoveFromWorkspace={onRemoveRun} />
						{/key}
					{/if}
				</div>
				{#if updateNotice}<p class="muted update-feedback" role="status">{updateNotice}</p>{/if}
				{#if updateError}<p class="error update-feedback" role="alert">{updateError}</p>{/if}
			</div>
		</header>
	{:else if openSchedule}
		<header class="canvas-head">
			<div class="run-heading">
				<div class="run-name">
					<p class="eyebrow">Scheduled forecast</p>
					<h2>{openSchedule.name}</h2>
				</div>
			</div>
		</header>
	{/if}

	{#if downloadError}<p class="error">{downloadError}</p>{/if}

	<div class="canvas-body">
		{#if openSchedule}
			{#key openSchedule.id}
				<div class="kept-view">
					<ScheduleDetail
						schedule={openSchedule}
						area={workspace.settings.study_area ?? null}
						onDeleted={() => onNavigate({ kind: 'overview' })}
					/>
				</div>
			{/key}
		{/if}
		<!-- One view per product: nothing chosen for one run carries to the next. The views
		     not on show stay in place, unpainted and out of reach. -->
		{#each kept as entry (entry.key)}
			{@const onShow = !openSchedule && entry.key === targetKey}
			<div
				class="kept-view"
				class:away={!onShow}
				inert={!onShow}
				{@attach exposeHeight('--stage-height')}
			>
				{#if entry.kind === 'run'}
					{@const run = runNamed(entry.runKey)}
					{#if run}
						<RunDetail
							{run}
							onStage={onShow}
							workspaceId={workspace.id}
							initialWindow={entry.window}
							headerUpdateJobId={forecastUpdate?.jobId}
							onEditSchedule={(schedule) =>
								onNavigate({ kind: 'schedule', scheduleId: schedule.id })}
							onOpenFile={(file) => showFile(file, run)}
							onDownload={download}
							{onRenameFile}
							{onRetryRun}
						/>
					{/if}
				{:else}
					{@const file = fileNamed(entry.artifactId)}
					{#if file}
						<ArtifactDetail
							workspaceId={workspace.id}
							{file}
							onDownload={download}
							{onOpenTurn}
							onRename={onRenameFile}
							mapView={mapViewOf(file)}
							displayName={nameInAnalysis(file)}
						/>
					{/if}
				{/if}
			</div>
		{/each}
		{#if !openSchedule && !target}
			{#if view.kind === 'overview'}
				<p class="empty">
					Nothing here yet. Benchmarks, blends, forecasts and analyses show up here as they are
					made.
				</p>
			{:else}
				<p class="muted">This result isn’t available in the workspace yet.</p>
			{/if}
		{/if}
	</div>
</div>

<style>
	.canvas {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		flex: 1;
		min-height: 0;
		min-width: 0;
	}
	.canvas-head {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		align-items: center;
		gap: 0.4rem 1rem;
		padding-bottom: 0.6rem;
		border-bottom: 1px solid var(--color-border-subtle);
	}
	@media (max-width: 70rem), (max-height: 46rem) {
		.canvas:has(.kept-view:not(.away) :global([data-forecast-comparison])) .run-actions {
			display: none;
		}
	}
	@media (max-height: 45rem) and (max-width: 65.625rem) {
		.canvas:has(.kept-view:not(.away) :global([data-forecast-comparison])) .canvas-head {
			display: none;
		}
	}
	.run-heading {
		display: flex;
		flex: 1 1 100%;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.6rem;
		min-width: 0;
	}
	.run-name {
		display: flex;
		flex: 1 1 min(24rem, 100%);
		flex-direction: column;
		gap: 0.15rem;
		min-width: 0;
	}
	.run-meta {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: var(--space-1) var(--space-3);
	}
	.eyebrow {
		margin: 0;
		font-size: var(--text-size-caption);
		font-weight: 600;
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	h2 {
		margin: 0;
		font-family: var(--font-display);
		font-size: 1.05rem;
		line-height: 1.35;
		text-wrap: balance;
		overflow-wrap: anywhere;
	}
	.canvas-body {
		position: relative;
		display: flex;
		flex-direction: column;
		flex: 1;
		min-height: 0;
	}
	/* Each kept view scrolls on its own, so its place is still there on the way back.
	   It exposes its height as --stage-height, so a view can fit itself to the visible stage. */
	.kept-view {
		position: absolute;
		inset: 0;
		display: flex;
		flex-direction: column;
		gap: 0.9rem;
		overflow-y: auto;
		overscroll-behavior: contain;
		padding-right: 0.25rem;
	}
	/* Kept but not painted: scroll, maps and charts keep their state and size. */
	.kept-view.away {
		content-visibility: hidden;
		pointer-events: none;
	}
	.link {
		padding: 0;
		border: 0;
		background: none;
		color: var(--color-accent);
		font: inherit;
		font-size: 0.84rem;
		cursor: pointer;
	}
	.run-actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: flex-end;
		gap: var(--space-2);
		margin-left: auto;
	}
	.update {
		flex: none;
		padding: var(--space-1) var(--space-3);
		border: 1px solid var(--color-accent);
		border-radius: 0.4rem;
		background: none;
		color: var(--color-accent);
		font: inherit;
		font-size: var(--text-size-label);
		font-weight: 600;
		cursor: pointer;
	}
	.update:hover {
		background: var(--color-surface-muted);
	}
	.muted,
	.empty {
		margin: 0;
		font-size: 0.86rem;
		color: var(--color-text-muted);
	}
	.empty {
		padding: 2rem 1rem;
		text-align: center;
	}
	.error {
		margin: 0;
		color: var(--color-danger);
		font-size: 0.84rem;
	}
	.update-feedback {
		flex: 1 1 100%;
		text-align: right;
	}
</style>
