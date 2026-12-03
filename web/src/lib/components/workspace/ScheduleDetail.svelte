<script lang="ts">
	import {
		deleteForecastSchedule,
		failureMessage,
		runForecastScheduleNow,
		updateForecastSchedule,
		type CadenceKind,
		type ForecastScheduleOut,
		type ForecastScheduleUpdate
	} from '$lib/api';
	import {
		formatCadenceSummary,
		formatScheduleDate,
		ROLLOUT_DAY_OPTIONS,
		scheduleDisplayStatus,
		WEEKDAY_OPTIONS
	} from '$lib/components/forecast-setup/schedule-helpers';
	import { runTime } from '$lib/run-status';

	interface Props {
		schedule: ForecastScheduleOut;
		onChanged?: () => void | Promise<void>;
		onDeleted?: () => void;
	}

	let { schedule, onChanged, onDeleted }: Props = $props();

	const isBlend = $derived(Boolean(schedule.blend_id));
	const badge = $derived(scheduleDisplayStatus(schedule));
	const isRunning = $derived(Boolean(schedule.active_job_id));

	let name = $state('');
	let cadenceKind = $state<Exclude<CadenceKind, 'blend'>>('weekly');
	let cadenceWeekdays = $state<number[]>([0]);
	let leadDay = $state<number>(45);
	let endDate = $state('');
	let noEndDate = $state(false);

	let saving = $state(false);
	let busyAction = $state(false);
	let feedback = $state<{ tone: 'info' | 'warn' | 'error'; text: string } | null>(null);

	$effect(() => {
		name = schedule.name;
		cadenceKind = schedule.cadence_kind === 'blend' ? 'weekly' : schedule.cadence_kind;
		cadenceWeekdays =
			schedule.cadence_weekdays && schedule.cadence_weekdays.length > 0
				? [...schedule.cadence_weekdays]
				: [0];
		leadDay = schedule.lead_day;
		endDate = schedule.end_date ?? '';
		noEndDate = !schedule.end_date;
		feedback = null;
	});

	function setCadenceKind(next: Exclude<CadenceKind, 'blend'>) {
		cadenceKind = next;
		if (next === 'weekly') {
			cadenceWeekdays = [cadenceWeekdays[0] ?? 0];
		} else if (next === 'weekdays' && cadenceWeekdays.length === 0) {
			cadenceWeekdays = [0, 3];
		}
	}

	function toggleWeekday(day: number) {
		if (cadenceKind === 'weekly') {
			cadenceWeekdays = [day];
			return;
		}
		cadenceWeekdays = cadenceWeekdays.includes(day)
			? cadenceWeekdays.filter((d) => d !== day)
			: [...cadenceWeekdays, day].sort((a, b) => a - b);
	}

	const canSave = $derived.by(() => {
		if (!name.trim()) return false;
		if (
			!isBlend &&
			(cadenceKind === 'weekly' || cadenceKind === 'weekdays') &&
			cadenceWeekdays.length === 0
		) {
			return false;
		}
		if (!noEndDate && endDate && endDate < schedule.start_date) return false;
		return true;
	});

	async function handleSave() {
		if (!canSave || saving) return;
		saving = true;
		feedback = null;
		try {
			const payload: ForecastScheduleUpdate = {
				name: name.trim()
			};
			if (!isBlend) {
				payload.cadence_kind = cadenceKind;
				payload.cadence_weekdays = cadenceKind === 'daily' ? null : [...cadenceWeekdays];
				payload.lead_day = leadDay;
				if (noEndDate) {
					payload.clear_end_date = true;
				} else if (endDate) {
					payload.end_date = endDate;
				}
			} else if (endDate) {
				payload.end_date = endDate;
			}
			await updateForecastSchedule(schedule.id, payload);
			feedback = { tone: 'info', text: 'Schedule updated.' };
			await onChanged?.();
		} catch (err) {
			feedback = { tone: 'error', text: failureMessage(err) };
		} finally {
			saving = false;
		}
	}

	async function handleRunNow() {
		if (busyAction || isRunning) return;
		busyAction = true;
		feedback = null;
		try {
			const res = await runForecastScheduleNow(schedule.id, false);
			feedback = {
				tone: 'info',
				text: `Forecast update started (${res.forecast.id.slice(0, 8)}).`
			};
			await onChanged?.();
		} catch (err) {
			feedback = { tone: 'warn', text: failureMessage(err) };
		} finally {
			busyAction = false;
		}
	}

	async function handleTogglePause() {
		if (busyAction) return;
		busyAction = true;
		feedback = null;
		try {
			await updateForecastSchedule(schedule.id, {
				status: schedule.status === 'paused' ? 'active' : 'paused'
			});
			await onChanged?.();
		} catch (err) {
			feedback = { tone: 'error', text: failureMessage(err) };
		} finally {
			busyAction = false;
		}
	}

	async function handleDelete() {
		if (busyAction) return;
		if (
			typeof confirm === 'function' &&
			!confirm(
				`Delete schedule "${schedule.name}"? Existing forecast runs will be kept, and no further automatic updates will run.`
			)
		) {
			return;
		}
		busyAction = true;
		try {
			await deleteForecastSchedule(schedule.id);
			await onChanged?.();
			onDeleted?.();
		} catch (err) {
			feedback = { tone: 'error', text: failureMessage(err) };
		} finally {
			busyAction = false;
		}
	}
</script>

<div class="schedule-detail">
	<section class="summary-card">
		<div class="summary-top">
			<div class="summary-meta">
				<span class="status-pill tone-{badge.tone}">{badge.label}</span>
				<span>{formatCadenceSummary(schedule)}</span>
				<span class="dot" aria-hidden="true">·</span>
				<span>Next issue: <strong>{formatScheduleDate(schedule.next_issue_date)}</strong></span>
				<span class="dot" aria-hidden="true">·</span>
				<span>Starts {formatScheduleDate(schedule.start_date)}</span>
				{#if schedule.model_source_ids?.length}
					<span class="dot" aria-hidden="true">·</span>
					<span>Models: <strong>{schedule.model_source_ids.join(', ')}</strong></span>
				{/if}
			</div>

			<div class="actions">
				{#if schedule.status !== 'completed'}
					<button
						type="button"
						class="action primary-subtle"
						disabled={busyAction || isRunning}
						onclick={handleRunNow}
					>
						{isRunning ? 'Running…' : 'Update Now'}
					</button>
				{/if}
				{#if schedule.status === 'active' || schedule.status === 'paused'}
					<button type="button" class="action" disabled={busyAction} onclick={handleTogglePause}>
						{schedule.status === 'paused' ? 'Resume' : 'Pause'}
					</button>
				{/if}
				<button type="button" class="action danger" disabled={busyAction} onclick={handleDelete}>
					Delete
				</button>
			</div>
		</div>

		{#if schedule.waiting_reason}
			<div class="banner warn" role="status">
				<strong>Waiting for initialization data:</strong>
				<span>{schedule.waiting_reason}</span>
				{#if schedule.last_checked_at}
					<span class="checked-at">· Last checked {runTime(schedule.last_checked_at)}</span>
				{/if}
			</div>
		{/if}

		{#if schedule.last_error}
			<div class="banner error" role="alert">
				<strong>Error:</strong>
				<span>{schedule.last_error}</span>
			</div>
		{/if}

		{#if feedback}
			<div class="banner {feedback.tone}" role="status">
				<span>{feedback.text}</span>
			</div>
		{/if}
	</section>

	<section class="edit-card">
		<h3>Schedule settings</h3>
		<div class="row">
			<label class="field">
				<span>Name</span>
				<input type="text" bind:value={name} />
			</label>

			{#if !isBlend}
				<label class="field field-sm">
					<span>Cadence</span>
					<select
						value={cadenceKind}
						onchange={(e) =>
							setCadenceKind(
								(e.currentTarget as HTMLSelectElement).value as Exclude<CadenceKind, 'blend'>
							)}
					>
						<option value="daily">Daily</option>
						<option value="weekly">Weekly</option>
						<option value="weekdays">Custom weekdays</option>
					</select>
				</label>

				<label class="field field-xs">
					<span>Rollout</span>
					<select bind:value={leadDay}>
						{#each ROLLOUT_DAY_OPTIONS as days (days)}
							<option value={days}>{days} days</option>
						{/each}
					</select>
				</label>
			{/if}
		</div>

		{#if !isBlend && (cadenceKind === 'weekly' || cadenceKind === 'weekdays')}
			<div class="weekday-row">
				<span class="weekday-label">{cadenceKind === 'weekly' ? 'Day:' : 'Days:'}</span>
				<div class="weekday-grid">
					{#each WEEKDAY_OPTIONS as day (day.value)}
						<button
							type="button"
							class="weekday-pill"
							class:selected={cadenceWeekdays.includes(day.value)}
							aria-pressed={cadenceWeekdays.includes(day.value)}
							onclick={() => toggleWeekday(day.value)}
						>
							{day.short}
						</button>
					{/each}
				</div>
			</div>
		{/if}

		<div class="row">
			{#if isBlend || !noEndDate}
				<label class="field field-sm">
					<span>End date</span>
					<input type="date" bind:value={endDate} min={schedule.start_date} />
				</label>
			{/if}

			{#if !isBlend}
				<label class="checkbox inline-check">
					<input type="checkbox" bind:checked={noEndDate} />
					<span>No end date (run until paused)</span>
				</label>
			{/if}

			<div class="save-wrap">
				<button type="button" class="primary" disabled={!canSave || saving} onclick={handleSave}>
					{saving ? 'Saving…' : 'Save changes'}
				</button>
			</div>
		</div>
	</section>
</div>

<style>
	.schedule-detail {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
	}
	.summary-card,
	.edit-card {
		display: flex;
		flex-direction: column;
		gap: 0.55rem;
		padding: 0.75rem 0.9rem;
		border: 1px solid var(--color-border);
		border-radius: 0.45rem;
		background: var(--color-surface-raised);
	}
	.summary-top {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		align-items: center;
		gap: 0.5rem;
	}
	.summary-meta {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.25rem 0.4rem;
		font-size: 0.8rem;
		color: var(--color-text-muted);
	}
	.summary-meta strong {
		color: var(--color-text);
		font-weight: 600;
	}
	.dot {
		color: var(--color-text-dim);
	}
	.status-pill {
		border-radius: 999rem;
		padding: 0.12rem 0.45rem;
		font-size: 0.66rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.03em;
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
	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.action {
		padding: 0.25rem 0.55rem;
		border-radius: 0.35rem;
		border: 1px solid var(--color-border);
		background: var(--color-surface);
		color: var(--color-text);
		font-size: 0.76rem;
		font-weight: 650;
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
	.banner {
		display: flex;
		flex-wrap: wrap;
		gap: 0.2rem 0.35rem;
		padding: 0.4rem 0.6rem;
		border-radius: 0.35rem;
		font-size: 0.78rem;
		line-height: 1.4;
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
	h3 {
		margin: 0;
		font-size: 0.78rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--color-text-muted);
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.55rem;
		align-items: flex-end;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 0.2rem;
		min-width: 0;
		flex: 1 1 11rem;
	}
	.field-sm {
		flex: 1 1 8rem;
	}
	.field-xs {
		flex: 0 1 6.5rem;
	}
	.field > span {
		font-size: 0.74rem;
		font-weight: 700;
		color: var(--color-text);
	}
	.field input,
	.field select {
		padding: 0.34rem 0.5rem;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-bg);
		color: var(--color-text);
		font-size: 0.82rem;
		font-family: inherit;
	}
	.weekday-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.4rem;
	}
	.weekday-label {
		font-size: 0.74rem;
		font-weight: 700;
		color: var(--color-text);
	}
	.weekday-grid {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem;
	}
	.weekday-pill {
		padding: 0.2rem 0.45rem;
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-bg);
		color: var(--color-text);
		font-size: 0.74rem;
		font-weight: 600;
		cursor: pointer;
	}
	.weekday-pill.selected {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: white;
	}
	.checkbox {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		font-size: 0.8rem;
		color: var(--color-text);
	}
	.inline-check {
		padding-bottom: 0.35rem;
	}
	.save-wrap {
		margin-left: auto;
	}
	button.primary {
		border-radius: 0.35rem;
		padding: 0.38rem 0.75rem;
		font-size: 0.8rem;
		font-weight: 700;
		cursor: pointer;
		border: 1px solid var(--color-accent);
		background: var(--color-accent);
		color: white;
	}
	button.primary:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}
</style>
