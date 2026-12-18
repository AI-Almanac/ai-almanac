<script lang="ts">
	import type { ForecastScheduleOut } from '#lib/api/index.js';
	import { modelDisplayName } from '#lib/model-names.js';
	import { runTime } from '#lib/run-status.js';
	import { ScheduleActions } from './schedule-actions.svelte';
	import {
		formatScheduleDay,
		scheduleCadenceLine,
		scheduleDisplayStatus
	} from './schedule-helpers';
	import { LOCAL_FORECAST_WARNING, useScheduling } from './scheduling-context';

	interface Props {
		schedule: ForecastScheduleOut;
		modelNames?: string[];
		/** Smaller type, short status labels and notices that expand on click, for side lists. */
		compact?: boolean;
		selected?: boolean;
		/** Makes the heading open something, e.g. the schedule's details. */
		onSelect?: () => void;
		/** Offers a link to the latest run when the heading opens nothing else. */
		onOpenJob?: (jobId: string) => void;
		onDeleted?: () => void;
		/** Opens the schedule's settings, where a heading already opens something else. */
		onEdit?: () => void;
		/** Replaces the schedule's name as the heading. */
		title?: string;
		/** False where the page already offers "Update forecast" for this schedule's run. */
		showUpdate?: boolean;
	}

	let {
		schedule,
		modelNames,
		compact = false,
		selected = false,
		onSelect,
		onOpenJob,
		onDeleted,
		onEdit,
		title,
		showUpdate = true
	}: Props = $props();

	const scheduling = useScheduling();
	const actions = new ScheduleActions(() => schedule, { onChanged: () => scheduling.refresh() });

	const status = $derived(scheduleDisplayStatus(schedule));
	const models = $derived.by(() => {
		if (compact) return [];
		if (modelNames?.length) return modelNames;
		const ids = schedule.model_source_ids ?? [];
		const names = ids.map(modelDisplayName);
		return names.every((name, index) => name !== ids[index]) ? names : [];
	});
	const isRunning = $derived(Boolean(schedule.active_job_id));
	const checkedAt = $derived(
		schedule.last_checked_at ? `Checked ${runTime(schedule.last_checked_at)}` : null
	);

	async function remove() {
		if (await actions.remove()) onDeleted?.();
	}
</script>

{#snippet summary()}
	<div class="head">
		<strong class="name" title={title ?? schedule.name}>{title ?? schedule.name}</strong>
		<span class="status-pill tone-{status.tone}" title={status.label}>
			{compact ? status.short : status.label}
		</span>
	</div>
	<div class="meta">
		<span>{scheduleCadenceLine(schedule)}</span>
		{#if schedule.next_issue_date}
			<span>
				Next issue <strong>{formatScheduleDay(schedule.next_issue_date)}</strong>
				{#if schedule.next_due_at && !compact}
					at {schedule.next_due_at.slice(11, 16)}&nbsp;UTC{/if}
			</span>
		{/if}
		{#if (!onSelect || onEdit) && schedule.last_job_id && schedule.last_run_issue_date}
			{@const lastJobId = schedule.last_job_id}
			{#if onOpenJob}
				<button type="button" class="link-btn" onclick={() => onOpenJob(lastJobId)}>
					Last run ({formatScheduleDay(schedule.last_run_issue_date)})
				</button>
			{:else}
				<span>Last issue {formatScheduleDay(schedule.last_run_issue_date)}</span>
			{/if}
		{/if}
		{#if !compact}
			<span>Starts {formatScheduleDay(schedule.start_date)}</span>
			{#if schedule.end_date}
				<span>Ends {formatScheduleDay(schedule.end_date)}</span>
			{/if}
			{#if models.length}
				<span>Models: <strong>{models.join(', ')}</strong></span>
			{:else if schedule.model_source_ids?.length}
				<span>
					{schedule.model_source_ids.length}
					{schedule.model_source_ids.length === 1 ? 'model' : 'models'}
				</span>
			{/if}
		{/if}
	</div>
{/snippet}

{#snippet notice(tone: 'warn' | 'error', heading: string, detail: string, note: string | null)}
	{#if compact && tone === 'warn'}
		<details class="notice warn">
			<summary>{heading}</summary>
			{detail}
			{#if note}<span class="note">{note}</span>{/if}
		</details>
	{:else}
		<div class="notice {tone}" role={tone === 'error' ? 'alert' : 'status'}>
			{#if !compact}<strong>{heading}</strong>{/if}
			<span>{detail}</span>
			{#if note}<span class="note">{note}</span>{/if}
		</div>
	{/if}
{/snippet}

<article class="schedule-card" class:compact class:selected>
	{#if onSelect}
		<button
			type="button"
			class="open"
			aria-current={selected ? 'true' : undefined}
			onclick={onSelect}
		>
			{@render summary()}
		</button>
	{:else}
		{@render summary()}
	{/if}

	{#if scheduling.localForecastUnsupported && schedule.status !== 'completed' && (!compact || schedule.status === 'active')}
		{@render notice('warn', 'Live forecasts unavailable', LOCAL_FORECAST_WARNING, null)}
	{/if}
	{#if schedule.waiting_reason}
		{@render notice('warn', 'Waiting for weather data', schedule.waiting_reason, checkedAt)}
	{/if}
	{#if schedule.last_error}
		{@render notice('error', 'Forecast error', schedule.last_error, null)}
	{/if}
	{#if actions.feedback}
		<div class="notice {actions.feedback.tone}" role="status">
			<span>{actions.feedback.message}</span>
		</div>
	{/if}

	<div class="actions">
		{#if showUpdate && schedule.status !== 'completed'}
			<button
				type="button"
				class="action primary-subtle"
				aria-label={compact && !isRunning && !actions.busy ? 'Update forecast' : undefined}
				disabled={actions.busy || isRunning}
				onclick={() => actions.runNow()}
			>
				{isRunning
					? 'Running…'
					: actions.busy
						? 'Checking…'
						: compact
							? 'Update'
							: 'Update forecast'}
			</button>
		{/if}
		{#if onEdit}
			<button type="button" class="action" onclick={onEdit}>
				{compact ? 'Edit' : 'Edit schedule'}
			</button>
		{/if}
		{#if schedule.status === 'active' || schedule.status === 'paused'}
			<button
				type="button"
				class="action"
				disabled={actions.busy}
				onclick={() => actions.togglePause()}
			>
				{schedule.status === 'paused' ? 'Resume' : 'Pause'}
			</button>
		{/if}
		<button type="button" class="action danger" disabled={actions.busy} onclick={remove}>
			Delete
		</button>
	</div>
</article>

<style>
	.schedule-card {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
		min-width: 0;
		padding: var(--space-2) var(--space-3);
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-surface-raised);
		font-size: var(--text-size-caption);
	}
	.schedule-card.compact {
		padding: var(--space-2);
		gap: var(--space-2);
	}
	.schedule-card.selected {
		background: var(--color-accent-light);
		border-color: var(--color-accent-border);
	}
	.open {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
		min-width: 0;
		padding: 0;
		border: 0;
		background: none;
		color: inherit;
		font: inherit;
		text-align: left;
		cursor: pointer;
	}
	.open:hover .name,
	.selected .name {
		color: var(--color-accent);
	}
	.head {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		align-items: flex-start;
		gap: var(--space-1);
		min-width: 0;
	}
	.name {
		flex: 1 1 6rem;
		min-width: 0;
		overflow-wrap: anywhere;
		text-wrap: pretty;
		line-height: 1.45;
		font-size: var(--text-size-body);
		font-weight: 650;
		color: var(--color-text);
	}
	.compact .name {
		font-size: var(--text-size-label);
	}
	.status-pill {
		flex-shrink: 0;
		padding: 0.1rem 0.4rem;
		border-radius: 999rem;
		font-size: 0.64rem;
		font-weight: 700;
		letter-spacing: 0.03em;
		text-transform: uppercase;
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
	.meta {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.2rem var(--space-3);
		overflow-wrap: anywhere;
		text-wrap: pretty;
		line-height: 1.3;
		color: var(--color-text-muted);
	}
	.schedule-card:not(.compact) .meta > span:first-child {
		flex-basis: 100%;
	}
	.meta strong {
		color: var(--color-text);
		font-weight: 600;
	}
	.compact .meta {
		flex-direction: column;
		align-items: stretch;
	}
	.link-btn {
		padding: 0;
		border: 0;
		background: none;
		color: var(--color-accent);
		font: inherit;
		font-weight: 600;
		text-decoration: underline;
		text-underline-offset: 0.15em;
		cursor: pointer;
	}
	.notice {
		display: flex;
		flex-direction: column;
		flex-wrap: wrap;
		gap: 0.15rem var(--space-1);
		min-width: 0;
		padding: var(--space-1) var(--space-2);
		border-radius: 0.3rem;
		font: inherit;
		line-height: 1.35;
		text-align: left;
		overflow-wrap: anywhere;
	}
	details.notice,
	.note {
		display: block;
	}
	summary {
		font-weight: 600;
		cursor: pointer;
	}
	.notice.warn {
		background: var(--color-status-running-bg);
		border: 1px solid var(--color-status-running-border);
		color: var(--color-status-running);
	}
	.notice.error {
		background: var(--color-danger-bg);
		border: 1px solid var(--color-danger-border);
		color: var(--color-danger);
	}
	.notice.info {
		background: var(--color-accent-light);
		border: 1px solid var(--color-accent-border);
		color: var(--color-accent);
	}
	.note {
		color: var(--color-text-muted);
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-1);
	}
	.action {
		padding: 0.25rem 0.375rem;
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		font-weight: 600;
		cursor: pointer;
	}
	.compact .action {
		flex: 1 1 auto;
		padding-inline: 0.32rem;
	}
	.compact .actions:has(> :nth-child(4)) .action {
		flex-basis: 40%;
	}
	.action.primary-subtle {
		border-color: var(--color-accent-border);
		background: var(--color-accent-light);
		color: var(--color-accent);
	}
	.action.danger {
		border-color: var(--color-danger-border);
		color: var(--color-danger);
	}
	.action:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
</style>
