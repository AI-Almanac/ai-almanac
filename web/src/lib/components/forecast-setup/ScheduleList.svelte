<script lang="ts">
	import {
		deleteForecastSchedule,
		failureMessage,
		runForecastScheduleNow,
		updateForecastSchedule,
		type ForecastScheduleOut
	} from '$lib/api';
	import { runTime } from '$lib/run-status';
	import {
		formatCadenceSummary,
		formatScheduleDate,
		scheduleDisplayStatus
	} from './schedule-helpers';

	interface Props {
		schedules: ForecastScheduleOut[];
		compact?: boolean;
		selectedScheduleId?: string | null;
		emptyText?: string;
		onChanged?: () => void | Promise<void>;
		onOpenJob?: (jobId: string) => void;
		onSelectSchedule?: (schedule: ForecastScheduleOut) => void;
	}

	let {
		schedules,
		compact = false,
		selectedScheduleId = null,
		emptyText = 'No scheduled forecasts yet.',
		onChanged,
		onOpenJob,
		onSelectSchedule
	}: Props = $props();

	let busyIds = $state<Record<string, boolean>>({});
	let feedbackById = $state<Record<string, { tone: 'warn' | 'error' | 'info'; message: string }>>(
		{}
	);
	let expandedNoticeIds = $state<Record<string, boolean>>({});

	function toggleNotice(id: string) {
		expandedNoticeIds = { ...expandedNoticeIds, [id]: !expandedNoticeIds[id] };
	}

	function compactBadgeLabel(label: string): string {
		if (label === 'Waiting for data') return 'Waiting';
		if (label === 'Completed') return 'Done';
		return label;
	}

	function setBusy(id: string, busy: boolean) {
		busyIds = { ...busyIds, [id]: busy };
	}

	function setFeedback(id: string, tone: 'warn' | 'error' | 'info', message: string) {
		feedbackById = { ...feedbackById, [id]: { tone, message } };
	}

	function clearFeedback(id: string) {
		if (!(id in feedbackById)) return;
		const next = { ...feedbackById };
		delete next[id];
		feedbackById = next;
	}

	async function handleRunNow(schedule: ForecastScheduleOut, force = false) {
		if (busyIds[schedule.id] || schedule.active_job_id) return;
		setBusy(schedule.id, true);
		clearFeedback(schedule.id);
		try {
			const res = await runForecastScheduleNow(schedule.id, force);
			setFeedback(schedule.id, 'info', `Forecast update started (${res.forecast.id.slice(0, 8)}).`);
			await onChanged?.();
		} catch (err) {
			const message = failureMessage(err);
			setFeedback(schedule.id, 'warn', message);
		} finally {
			setBusy(schedule.id, false);
		}
	}

	async function handleTogglePause(schedule: ForecastScheduleOut) {
		if (busyIds[schedule.id]) return;
		const nextStatus = schedule.status === 'paused' ? 'active' : 'paused';
		setBusy(schedule.id, true);
		clearFeedback(schedule.id);
		try {
			await updateForecastSchedule(schedule.id, { status: nextStatus });
			await onChanged?.();
		} catch (err) {
			setFeedback(schedule.id, 'error', failureMessage(err));
		} finally {
			setBusy(schedule.id, false);
		}
	}

	async function handleDelete(schedule: ForecastScheduleOut) {
		if (busyIds[schedule.id]) return;
		if (
			!confirm(
				`Delete schedule "${schedule.name}"? Existing forecast runs will be kept, and no further automatic updates will run.`
			)
		) {
			return;
		}
		setBusy(schedule.id, true);
		clearFeedback(schedule.id);
		try {
			await deleteForecastSchedule(schedule.id);
			await onChanged?.();
		} catch (err) {
			setFeedback(schedule.id, 'error', failureMessage(err));
		} finally {
			setBusy(schedule.id, false);
		}
	}
</script>

{#if schedules.length === 0}
	<p class="empty-note">{emptyText}</p>
{:else}
	<ul class="schedule-list" class:compact>
		{#each schedules as schedule (schedule.id)}
			{@const badge = scheduleDisplayStatus(schedule)}
			{@const isBusy = Boolean(busyIds[schedule.id])}
			{@const isRunning = Boolean(schedule.active_job_id)}
			{@const feedback = feedbackById[schedule.id]}
			<li class="schedule-item" class:selected={selectedScheduleId === schedule.id}>
				{#if onSelectSchedule}
					<button
						type="button"
						class="schedule-open"
						aria-current={selectedScheduleId === schedule.id ? 'true' : undefined}
						onclick={() => onSelectSchedule(schedule)}
					>
						<div class="schedule-head">
							<strong class="schedule-name" title={schedule.name}>{schedule.name}</strong>
							<span class="status-pill tone-{badge.tone}" title={badge.label}>
								{compact ? compactBadgeLabel(badge.label) : badge.label}
							</span>
						</div>

						<div class="schedule-meta">
							<span class="schedule-cadence">{formatCadenceSummary(schedule)}</span>
							<span class="dot" aria-hidden="true">·</span>
							<span>
								Next: <strong>{formatScheduleDate(schedule.next_issue_date)}</strong>
							</span>
						</div>
					</button>
				{:else}
					<div class="schedule-head">
						<strong class="schedule-name" title={schedule.name}>{schedule.name}</strong>
						<span class="status-pill tone-{badge.tone}" title={badge.label}>
							{compact ? compactBadgeLabel(badge.label) : badge.label}
						</span>
					</div>

					<div class="schedule-meta">
						<span class="schedule-cadence">{formatCadenceSummary(schedule)}</span>
						<span class="dot" aria-hidden="true">·</span>
						<span>
							Next: <strong>{formatScheduleDate(schedule.next_issue_date)}</strong>
						</span>
						{#if schedule.last_job_id}
							<span class="dot" aria-hidden="true">·</span>
							{#if onOpenJob}
								<button
									type="button"
									class="link-btn"
									onclick={() => onOpenJob(schedule.last_job_id!)}
								>
									Last run{schedule.last_run_issue_date ? ` (${schedule.last_run_issue_date})` : ''}
								</button>
							{:else}
								<span>
									Last: {schedule.last_run_issue_date ?? schedule.last_job_id.slice(0, 8)}
								</span>
							{/if}
						{/if}
						{#if schedule.end_date && !compact}
							<span class="dot" aria-hidden="true">·</span>
							<span>Ends {formatScheduleDate(schedule.end_date)}</span>
						{/if}
					</div>
				{/if}

				{#if schedule.waiting_reason}
					{#if compact}
						{@const expanded = Boolean(expandedNoticeIds[schedule.id])}
						<button
							type="button"
							class="compact-notice warn"
							class:expanded
							title={`${schedule.waiting_reason}${schedule.last_checked_at ? ` (Last checked ${runTime(schedule.last_checked_at)})` : ''}`}
							onclick={() => toggleNotice(schedule.id)}
						>
							<span class="notice-text">
								⚠ {expanded ? schedule.waiting_reason : 'Waiting for init data'}
							</span>
							{#if expanded && schedule.last_checked_at}
								<span class="checked-at">Checked {runTime(schedule.last_checked_at)}</span>
							{/if}
						</button>
					{:else}
						<div class="banner warn" role="status">
							<strong>Waiting for init data:</strong>
							<span>{schedule.waiting_reason}</span>
							{#if schedule.last_checked_at}
								<span class="checked-at">· Checked {runTime(schedule.last_checked_at)}</span>
							{/if}
						</div>
					{/if}
				{/if}

				{#if schedule.last_error}
					{#if compact}
						{@const expanded = Boolean(expandedNoticeIds[`err-${schedule.id}`])}
						<button
							type="button"
							class="compact-notice error"
							class:expanded
							title={schedule.last_error}
							onclick={() => toggleNotice(`err-${schedule.id}`)}
						>
							<span class="notice-text">
								⚠ {expanded ? schedule.last_error : schedule.last_error}
							</span>
						</button>
					{:else}
						<div class="banner error" role="alert">
							<strong>Error:</strong>
							<span>{schedule.last_error}</span>
						</div>
					{/if}
				{/if}

				{#if feedback}
					<div class="banner {feedback.tone}" role="status">
						<span>{feedback.message}</span>
					</div>
				{/if}

				<div class="schedule-actions">
					{#if schedule.status !== 'completed'}
						<button
							type="button"
							class="action primary-subtle"
							disabled={isBusy || isRunning}
							onclick={() => handleRunNow(schedule)}
						>
							{isRunning ? 'Running…' : 'Update Now'}
						</button>
					{/if}
					{#if schedule.status === 'active' || schedule.status === 'paused'}
						<button
							type="button"
							class="action"
							disabled={isBusy}
							onclick={() => handleTogglePause(schedule)}
						>
							{schedule.status === 'paused' ? 'Resume' : 'Pause'}
						</button>
					{/if}
					<button
						type="button"
						class="action danger"
						disabled={isBusy}
						onclick={() => handleDelete(schedule)}
					>
						Delete
					</button>
				</div>
			</li>
		{/each}
	</ul>
{/if}

<style>
	.empty-note {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
	}
	.schedule-list {
		display: flex;
		flex-direction: column;
		gap: 0.45rem;
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.schedule-list.compact {
		gap: 0.35rem;
	}
	.schedule-item {
		display: flex;
		flex-direction: column;
		gap: 0.3rem;
		padding: 0.5rem 0.65rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-bg);
		min-width: 0;
	}
	.compact .schedule-item {
		padding: 0.38rem 0.48rem;
		gap: 0.22rem;
		background: var(--color-surface-raised);
	}
	.schedule-item.selected {
		background: var(--color-accent-light);
		border-color: var(--color-accent-border);
	}
	.schedule-open {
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
	.schedule-open:hover .schedule-name,
	.schedule-item.selected .schedule-name {
		color: var(--color-accent);
	}
	.schedule-head {
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 0.35rem;
		min-width: 0;
	}
	.schedule-name {
		font-size: 0.85rem;
		font-weight: 650;
		color: var(--color-text);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
		flex: 1;
	}
	.compact .schedule-name {
		font-size: 0.78rem;
	}
	.schedule-cadence {
		color: var(--color-text-muted);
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
	.schedule-meta {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0.12rem 0.32rem;
		font-size: 0.74rem;
		line-height: 1.3;
		color: var(--color-text-muted);
	}
	.compact .schedule-meta {
		font-size: 0.7rem;
	}
	.schedule-meta strong {
		color: var(--color-text);
		font-weight: 600;
	}
	.dot {
		color: var(--color-text-dim);
	}
	.link-btn {
		padding: 0;
		border: 0;
		background: none;
		color: var(--color-accent);
		font: inherit;
		font-weight: 600;
		cursor: pointer;
		text-decoration: underline;
		text-underline-offset: 2px;
	}
	.compact-notice {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 0.1rem;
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
	.banner {
		display: flex;
		flex-wrap: wrap;
		gap: 0.15rem 0.35rem;
		padding: 0.3rem 0.5rem;
		border-radius: 0.3rem;
		font-size: 0.75rem;
		line-height: 1.35;
	}
	.banner.warn {
		background: var(--color-status-running-bg);
		border: 1px solid rgba(155, 107, 43, 0.32);
		color: var(--color-status-running);
	}
	.banner.error {
		background: var(--color-danger-bg);
		border: 1px solid var(--color-danger-border);
		color: var(--color-danger);
	}
	.banner.info {
		background: var(--color-accent-light);
		border: 1px solid var(--color-accent-border);
		color: var(--color-accent);
	}
	.checked-at {
		color: var(--color-text-muted);
	}
	.schedule-actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem;
	}
	.action {
		padding: 0.18rem 0.42rem;
		border-radius: 0.3rem;
		border: 1px solid var(--color-border);
		background: var(--color-surface);
		color: var(--color-text);
		font-size: 0.72rem;
		font-weight: 600;
		cursor: pointer;
	}
	.compact .action {
		padding: 0.14rem 0.35rem;
		font-size: 0.68rem;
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
