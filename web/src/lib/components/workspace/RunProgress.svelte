<script lang="ts">
	import { cancelJob, failureMessage, getJobLogs } from '#lib/api/index.js';
	import {
		cancellableJobIds,
		isUnfinished,
		modelProgress,
		type ModelState
	} from '#lib/workspace/run-lifecycle.js';
	import type { Run } from '#lib/workspace/runs.js';

	interface Props {
		run: Run;
		onRetry?: (run: Run) => void | Promise<void>;
	}

	let { run, onRetry }: Props = $props();

	type LogState =
		| { status: 'loading' }
		| { status: 'ready'; text: string }
		| { status: 'error'; message: string };

	const TICK_MS = 15_000;
	const MARK: Record<ModelState, string> = {
		waiting: 'M14 8a6 6 0 1 0-12 0 6 6 0 1 0 12 0',
		running: 'M8 2a6 6 0 1 0 6 6',
		cancelling: 'M5 3v10M11 3v10',
		done: 'm2 8 4 4 8-8',
		failed: 'm3 3 10 10M3 13 13 3',
		cancelled: 'M2 8h12'
	};

	let now = $state(Date.now());
	let confirming = $state(false);
	let requested = $state(false);
	let cancelError = $state<string | null>(null);
	let retrying = $state(false);
	let retryError = $state<string | null>(null);
	let logOpen = $state(false);
	let selectedLogKey = $state<string | null>(null);
	let logsByJob = $state<Record<string, LogState>>({});

	const models = $derived(modelProgress(run, now));
	const unfinished = $derived(isUnfinished(models));
	const running = $derived(models.filter((model) => model.state === 'running').length);
	const queued = $derived(models.filter((model) => model.state === 'waiting').length);
	const cancellable = $derived(cancellableJobIds(run));
	// Stays "Canceling…" from the click until the run itself reports it has stopped.
	const cancelling = $derived(
		unfinished && (requested || models.some((model) => model.state === 'cancelling'))
	);
	const failedModels = $derived(models.filter((model) => model.state === 'failed'));
	const hasFailed = $derived(!unfinished && failedModels.length > 0);
	const activeLogModel = $derived(
		failedModels.find((model) => model.key === selectedLogKey) ?? failedModels[0] ?? null
	);
	const activeLog = $derived(activeLogModel ? logsByJob[activeLogModel.key] : undefined);

	$effect(() => {
		if (!unfinished) return;
		const timer = setInterval(() => (now = Date.now()), TICK_MS);
		return () => clearInterval(timer);
	});

	async function cancelRun() {
		confirming = false;
		requested = true;
		cancelError = null;
		const outcomes = await Promise.allSettled(cancellable.map((id) => cancelJob(id)));
		const refused = outcomes.find((outcome) => outcome.status === 'rejected');
		if (refused) {
			requested = false;
			cancelError = `This run could not be canceled: ${failureMessage(refused.reason)}`;
		}
	}

	async function retryRun() {
		if (!onRetry || retrying) return;
		retrying = true;
		retryError = null;
		try {
			await onRetry(run);
		} catch (e) {
			retryError = `Could not reopen settings: ${failureMessage(e)}`;
		} finally {
			retrying = false;
		}
	}

	async function loadLog(jobId: string) {
		const existing = logsByJob[jobId];
		if (existing?.status === 'loading' || existing?.status === 'ready') return;
		logsByJob = { ...logsByJob, [jobId]: { status: 'loading' } };
		try {
			const res = await getJobLogs(jobId);
			logsByJob = { ...logsByJob, [jobId]: { status: 'ready', text: res.logs } };
		} catch (e) {
			logsByJob = {
				...logsByJob,
				[jobId]: { status: 'error', message: failureMessage(e) }
			};
		}
	}

	function toggleLog() {
		logOpen = !logOpen;
		if (logOpen && activeLogModel) {
			void loadLog(activeLogModel.key);
		}
	}

	function selectLogModel(jobId: string) {
		selectedLogKey = jobId;
		void loadLog(jobId);
	}
</script>

<section class="progress" aria-label="Run progress">
	{#if running || queued}
		<p class="note">
			{#if running}{running} {running === 1 ? 'model is' : 'models are'} still running.{/if}
			{#if queued}{queued} {queued === 1 ? 'model is' : 'models are'} queued.{/if}
			Results appear as each one finishes.
		</p>
	{/if}
	<ul>
		{#each models as model (model.key)}
			<li class={model.state}>
				<svg class="mark" viewBox="0 0 16 16" aria-hidden="true">
					<path d={MARK[model.state]} />
				</svg>
				<div class="model-line">
					<span class="name">{model.name}</span>
					<span class="state">
						{model.timing ? `${model.label} · ${model.timing}` : model.label}
					</span>
					{#if model.error}<span class="detail">{model.error}</span>{/if}
				</div>
			</li>
		{/each}
	</ul>

	{#if unfinished}
		<div class="actions">
			{#if cancelling}
				<p class="note" role="status">Canceling… this can take a moment.</p>
			{:else if confirming}
				<p class="note">Cancel this run? Models that have already finished keep their results.</p>
				<button type="button" class="danger" onclick={cancelRun}>Yes, cancel run</button>
				<button type="button" onclick={() => (confirming = false)}>Keep running</button>
			{:else if cancellable.length > 0}
				<button type="button" onclick={() => (confirming = true)}>Cancel run</button>
			{/if}
		</div>
	{:else if hasFailed}
		<div class="actions">
			{#if onRetry}
				<button
					type="button"
					class="primary"
					disabled={retrying}
					aria-busy={retrying}
					onclick={retryRun}
				>
					Edit settings & retry
				</button>
			{/if}
			<button type="button" aria-expanded={logOpen} onclick={toggleLog}>
				{logOpen ? 'Hide run log' : 'Show run log'}
			</button>
		</div>
		{#if retryError}<p class="error" role="alert">{retryError}</p>{/if}
		{#if logOpen && activeLogModel}
			<div class="log-panel">
				{#if failedModels.length > 1}
					<div class="log-models" role="tablist" aria-label="Failed models">
						{#each failedModels as failed (failed.key)}
							<button
								type="button"
								role="tab"
								class="log-tab"
								class:selected={failed.key === activeLogModel.key}
								aria-selected={failed.key === activeLogModel.key}
								onclick={() => selectLogModel(failed.key)}
							>
								{failed.name}
							</button>
						{/each}
					</div>
				{/if}
				{#if !activeLog || activeLog.status === 'loading'}
					<p class="note" role="status">Loading run log…</p>
				{:else if activeLog.status === 'error'}
					<p class="error" role="alert">Could not load run log: {activeLog.message}</p>
				{:else}
					<pre class="run-log">{activeLog.text.trim()
							? activeLog.text
							: 'No log output recorded.'}</pre>
				{/if}
			</div>
		{/if}
	{/if}
	{#if cancelError}<p class="error" role="alert">{cancelError}</p>{/if}
</section>

<style>
	.progress {
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		padding: var(--space-3);
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.4rem;
		font-size: var(--text-size-label);
	}
	ul {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
		margin: 0;
		padding: 0;
		list-style: none;
	}
	li {
		display: flex;
		align-items: flex-start;
		gap: var(--space-2);
	}
	.mark {
		flex: none;
		width: 1em;
		height: 1em;
		margin-block-start: calc((1lh - 1em) / 2);
		fill: none;
		stroke: currentColor;
		stroke-width: 1.75;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.model-line {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0 var(--space-2);
		min-width: 0;
		overflow-wrap: anywhere;
	}
	.name {
		font-weight: 600;
	}
	.state {
		color: var(--color-text-muted);
	}
	.detail {
		flex: 1 1 100%;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
		overflow-wrap: anywhere;
	}
	.running .mark,
	.cancelling .mark {
		color: var(--color-status-running);
	}
	.done .mark {
		color: var(--color-status-complete);
	}
	.failed .mark,
	.failed .state {
		color: var(--color-status-failed);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-2);
	}
	.note {
		margin: 0;
		color: var(--color-text-muted);
	}
	button {
		padding: var(--space-1) var(--space-3);
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		cursor: pointer;
	}
	button:hover:not(:disabled) {
		background: var(--color-surface-muted);
	}
	button:disabled {
		opacity: 0.6;
		cursor: progress;
	}
	button.primary {
		border-color: var(--color-accent);
		color: var(--color-accent);
		font-weight: 600;
	}
	button.danger {
		border-color: var(--color-danger);
		color: var(--color-danger);
	}
	.log-panel {
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
	}
	.log-models {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-1);
	}
	.log-tab {
		padding: 0.15rem var(--space-2);
		font-size: var(--text-size-caption);
	}
	.log-tab.selected {
		border-color: var(--color-accent);
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-weight: 600;
	}
	.run-log {
		margin: 0;
		padding: var(--space-2) var(--space-3);
		max-height: clamp(12rem, 35vh, 22rem);
		overflow: auto;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.35rem;
		background: var(--color-surface-raised);
		color: var(--color-text);
		font-family: var(--font-mono);
		font-size: var(--text-size-caption);
		line-height: 1.5;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}
	.error {
		margin: 0;
		color: var(--color-danger);
	}
</style>
