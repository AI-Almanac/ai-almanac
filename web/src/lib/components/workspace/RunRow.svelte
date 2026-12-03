<script lang="ts">
	import {
		deleteForecastSchedule,
		failureMessage,
		runForecastScheduleNow,
		updateForecastSchedule,
		type ForecastScheduleOut
	} from '$lib/api';
	import {
		formatCadenceSummary,
		formatScheduleDate,
		scheduleDisplayStatus
	} from '$lib/components/forecast-setup/schedule-helpers';
	import { runTime } from '$lib/run-status';
	import type { RunProduct } from '$lib/workspace/products';
	import { runHeadline, runView } from '$lib/workspace/runs';
	import RunStatusIndicator from './RunStatusIndicator.svelte';

	interface Props {
		product: RunProduct;
		/** Automatic update schedule attached to this forecast run, if any. */
		schedule?: ForecastScheduleOut | null;
		onOpen: (product: RunProduct) => void;
		onSchedulesChanged?: () => void | Promise<void>;
		/** Whether the stage is showing this run. */
		selected?: boolean;
	}

	let { product, schedule = null, onOpen, onSchedulesChanged, selected = false }: Props = $props();

	const view = $derived(runView(product.run));
	const headline = $derived(runHeadline(product.run));
	const openLabel = $derived(
		view ? `Open the ${view.toLowerCase()}: ${product.name}` : product.name
	);
	const isForecastCard = $derived(product.kind === 'forecast');

	let busy = $state(false);
	let expandedNotice = $state(false);
	let feedback = $state<{ tone: 'warn' | 'error' | 'info'; message: string } | null>(null);

	function compactBadgeLabel(label: string): string {
		if (label === 'Waiting for data') return 'Waiting';
		if (label === 'Completed') return 'Done';
		return label;
	}

	async function handleRunNow() {
		if (!schedule || busy || schedule.active_job_id) return;
		busy = true;
		feedback = null;
		try {
			const res = await runForecastScheduleNow(schedule.id, false);
			feedback = { tone: 'info', message: `Started (${res.forecast.id.slice(0, 8)}).` };
			await onSchedulesChanged?.();
		} catch (err) {
			feedback = { tone: 'warn', message: failureMessage(err) };
		} finally {
			busy = false;
		}
	}

	async function handleTogglePause() {
		if (!schedule || busy) return;
		busy = true;
		feedback = null;
		try {
			await updateForecastSchedule(schedule.id, {
				status: schedule.status === 'paused' ? 'active' : 'paused'
			});
			await onSchedulesChanged?.();
		} catch (err) {
			feedback = { tone: 'error', message: failureMessage(err) };
		} finally {
			busy = false;
		}
	}

	async function handleDelete() {
		if (!schedule || busy) return;
		if (
			typeof confirm === 'function' &&
			!confirm(
				`Delete schedule "${schedule.name}"? Existing forecast runs will be kept, and no further automatic updates will run.`
			)
		) {
			return;
		}
		busy = true;
		feedback = null;
		try {
			await deleteForecastSchedule(schedule.id);
			await onSchedulesChanged?.();
		} catch (err) {
			feedback = { tone: 'error', message: failureMessage(err) };
		} finally {
			busy = false;
		}
	}
</script>

{#if isForecastCard}
	{@const badge = schedule ? scheduleDisplayStatus(schedule) : null}
	{@const isRunning = Boolean(schedule?.active_job_id)}
	<li class="forecast-card" class:selected>
		<button
			type="button"
			class="card-open"
			title={openLabel}
			aria-current={selected ? 'true' : undefined}
			onclick={() => onOpen(product)}
		>
			<div class="card-head">
				<strong class="card-title">{product.label}</strong>
				{#if badge}
					<span class="status-pill tone-{badge.tone}" title={badge.label}>
						{compactBadgeLabel(badge.label)}
					</span>
				{:else}
					<RunStatusIndicator run={product.run} quiet />
				{/if}
			</div>

			<div class="card-meta">
				{#if schedule}
					<span>{formatCadenceSummary(schedule)}</span>
					<span class="dot" aria-hidden="true">·</span>
					<span>Next: <strong>{formatScheduleDate(schedule.next_issue_date)}</strong></span>
				{:else if headline}
					<span>{headline}</span>
				{/if}
			</div>
		</button>

		{#if schedule?.waiting_reason}
			<button
				type="button"
				class="compact-notice warn"
				class:expanded={expandedNotice}
				title={`${schedule.waiting_reason}${schedule.last_checked_at ? ` (Last checked ${runTime(schedule.last_checked_at)})` : ''}`}
				onclick={() => (expandedNotice = !expandedNotice)}
			>
				<span class="notice-text">
					⚠ {expandedNotice ? schedule.waiting_reason : 'Waiting for init data'}
				</span>
			</button>
		{/if}

		{#if schedule?.last_error}
			<div class="compact-notice error" role="alert">
				<span class="notice-text">⚠ {schedule.last_error}</span>
			</div>
		{/if}

		{#if feedback}
			<div class="compact-notice {feedback.tone}" role="status">
				<span class="notice-text">{feedback.message}</span>
			</div>
		{/if}

		{#if schedule}
			<div class="card-actions">
				{#if schedule.status !== 'completed'}
					<button
						type="button"
						class="action primary-subtle"
						disabled={busy || isRunning}
						onclick={handleRunNow}
					>
						{isRunning ? 'Running…' : 'Update Now'}
					</button>
				{/if}
				{#if schedule.status === 'active' || schedule.status === 'paused'}
					<button type="button" class="action" disabled={busy} onclick={handleTogglePause}>
						{schedule.status === 'paused' ? 'Resume' : 'Pause'}
					</button>
				{/if}
				<button type="button" class="action danger" disabled={busy} onclick={handleDelete}>
					Delete
				</button>
			</div>
		{/if}
	</li>
{:else}
	<li class="run" class:selected>
		<button
			type="button"
			class="open"
			title={openLabel}
			aria-current={selected ? 'true' : undefined}
			onclick={() => onOpen(product)}
		>
			<span class="title">{product.label}</span>
			{#if product.context}<span class="context">{product.context}</span>{/if}
			{#if headline}<span class="headline">{headline}</span>{/if}
		</button>
		<RunStatusIndicator run={product.run} quiet />
	</li>
{/if}

<style>
	.run {
		display: flex;
		align-items: center;
		gap: var(--space-1);
		padding: var(--space-1) var(--space-2);
		border-radius: 0.3rem;
	}
	.run:hover {
		background: var(--color-surface-muted);
	}
	.run.selected {
		background: var(--color-accent-light);
	}
	.run.selected .title,
	.open:hover .title {
		color: var(--color-accent);
	}
	.open {
		display: flex;
		flex: 1;
		flex-direction: column;
		min-width: 0;
		padding: 0;
		border: 0;
		background: none;
		color: var(--color-text);
		font: inherit;
		text-align: left;
		cursor: pointer;
	}
	/* The parts that tell runs apart come first, so two lines keep them in view. */
	.title {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		overflow: hidden;
		overflow-wrap: anywhere;
		font-size: var(--text-size-label);
		font-weight: 500;
	}
	.context,
	.headline {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
	}

	/* Detailed forecast card matching scheduled forecast items */
	.forecast-card {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		padding: 0.42rem 0.5rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-surface-raised);
		min-width: 0;
	}
	.forecast-card + :global(.forecast-card) {
		margin-top: 0.35rem;
	}
	.forecast-card:hover {
		border-color: var(--color-accent-border);
	}
	.forecast-card.selected {
		background: var(--color-accent-light);
		border-color: var(--color-accent-border);
	}
	.card-open {
		display: flex;
		flex-direction: column;
		gap: 0.18rem;
		width: 100%;
		padding: 0;
		border: 0;
		background: none;
		color: inherit;
		font: inherit;
		text-align: left;
		cursor: pointer;
		min-width: 0;
	}
	.card-head {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 0.35rem;
		min-width: 0;
	}
	.card-title {
		font-size: 0.78rem;
		font-weight: 650;
		color: var(--color-text);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
		flex: 1;
	}
	.forecast-card.selected .card-title,
	.card-open:hover .card-title {
		color: var(--color-accent);
	}
	.status-pill {
		flex-shrink: 0;
		border-radius: 999rem;
		padding: 0.1rem 0.4rem;
		font-size: 0.64rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.03em;
		white-space: nowrap;
	}
	.tone-active {
		background: var(--color-status-complete-bg);
		color: var(--color-status-complete);
	}
	.tone-waiting {
		background: var(--color-status-running-bg);
		color: var(--color-status-running);
	}
	.tone-paused,
	.tone-completed {
		background: var(--color-surface-muted);
		color: var(--color-text-muted);
	}
	.tone-failed {
		background: var(--color-status-failed-bg);
		color: var(--color-status-failed);
	}
	.card-meta {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.12rem 0.3rem;
		font-size: 0.7rem;
		line-height: 1.3;
		color: var(--color-text-muted);
	}
	.card-meta strong {
		color: var(--color-text);
		font-weight: 600;
	}
	.dot {
		color: var(--color-text-dim);
	}
	.compact-notice {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		width: 100%;
		padding: 0.18rem 0.38rem;
		border-radius: 0.3rem;
		font-size: 0.7rem;
		line-height: 1.3;
		text-align: left;
		cursor: pointer;
		min-width: 0;
	}
	.compact-notice .notice-text {
		width: 100%;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.compact-notice.expanded .notice-text {
		white-space: normal;
	}
	.compact-notice.warn {
		background: var(--color-status-running-bg);
		border: 1px solid rgba(155, 107, 43, 0.3);
		color: var(--color-status-running);
	}
	.compact-notice.error {
		background: var(--color-danger-bg);
		border: 1px solid var(--color-danger-border);
		color: var(--color-danger);
	}
	.compact-notice.info {
		background: var(--color-accent-light);
		border: 1px solid var(--color-accent-border);
		color: var(--color-accent);
	}
	.card-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem;
	}
	.action {
		padding: 0.14rem 0.35rem;
		border-radius: 0.3rem;
		border: 1px solid var(--color-border);
		background: var(--color-surface);
		color: var(--color-text);
		font-size: 0.68rem;
		font-weight: 600;
		cursor: pointer;
	}
	.action.primary-subtle {
		border-color: var(--color-accent-border);
		background: var(--color-accent-light);
		color: var(--color-accent);
	}
	.action.danger {
		color: var(--color-danger);
		border-color: var(--color-danger-border);
	}
	.action:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
