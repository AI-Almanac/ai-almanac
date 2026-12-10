<script lang="ts">
	import {
		failureMessage,
		updateForecastSchedule,
		type ForecastScheduleOut
	} from '#lib/api/index.js';
	import ScheduleCadenceFields from '#lib/components/forecast-setup/ScheduleCadenceFields.svelte';
	import ScheduleCard from '#lib/components/forecast-setup/ScheduleCard.svelte';
	import {
		buildScheduleUpdate,
		cadenceValid,
		scheduleSettingsOf
	} from '#lib/components/forecast-setup/schedule-helpers.js';
	import { useScheduling } from '#lib/components/forecast-setup/scheduling-context.js';

	interface Props {
		/** The host keys this view by schedule, so the form starts from it once and keeps edits. */
		schedule: ForecastScheduleOut;
		onDeleted?: () => void;
	}

	let { schedule, onDeleted }: Props = $props();

	const scheduling = useScheduling();
	const isBlend = $derived(Boolean(schedule.blend_id));

	// svelte-ignore state_referenced_locally
	let settings = $state(scheduleSettingsOf(schedule));
	let saving = $state(false);
	let feedback = $state<{ tone: 'info' | 'error'; text: string } | null>(null);

	const canSave = $derived(
		settings.name.trim() !== '' && cadenceValid(settings, schedule.start_date, isBlend)
	);

	async function save() {
		if (!canSave || saving) return;
		saving = true;
		feedback = null;
		try {
			await updateForecastSchedule(schedule.id, buildScheduleUpdate(settings, isBlend));
			feedback = { tone: 'info', text: 'Schedule updated.' };
			await scheduling.refresh();
		} catch (err) {
			feedback = { tone: 'error', text: failureMessage(err) };
		} finally {
			saving = false;
		}
	}
</script>

<div class="schedule-detail">
	<ScheduleCard {schedule} {onDeleted} />

	<section class="edit-card">
		<h3>Schedule settings</h3>
		<label class="field">
			<span>Name</span>
			<input type="text" bind:value={settings.name} />
		</label>

		<ScheduleCadenceFields
			bind:cadenceKind={settings.cadenceKind}
			bind:cadenceWeekdays={settings.cadenceWeekdays}
			bind:leadDay={settings.leadDay}
			bind:endDate={settings.endDate}
			bind:noEndDate={settings.noEndDate}
			startDate={schedule.start_date}
			locked={isBlend}
		/>

		<div class="save">
			{#if feedback}
				<span class={feedback.tone} role="status">{feedback.text}</span>
			{/if}
			<button type="button" class="primary" disabled={!canSave || saving} onclick={save}>
				{saving ? 'Saving…' : 'Save changes'}
			</button>
		</div>
	</section>
</div>

<style>
	.schedule-detail {
		display: flex;
		flex-direction: column;
		gap: var(--space-3);
	}
	.edit-card {
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		padding: var(--space-3) var(--space-4);
		border: 1px solid var(--color-border);
		border-radius: 0.45rem;
		background: var(--color-surface-raised);
	}
	h3 {
		margin: 0;
		font-size: var(--text-size-caption);
		font-weight: 700;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
	}
	.field > span {
		font-size: var(--text-size-caption);
		font-weight: 700;
		color: var(--color-text);
	}
	.field input {
		padding: var(--space-1) var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-bg);
		color: var(--color-text);
		font: inherit;
		font-size: var(--text-size-label);
	}
	.save {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		align-items: center;
		gap: var(--space-2);
		font-size: var(--text-size-label);
	}
	.info {
		color: var(--color-accent);
	}
	.error {
		color: var(--color-danger);
	}
	button.primary {
		padding: var(--space-1) var(--space-3);
		border: 1px solid var(--color-accent);
		border-radius: 0.35rem;
		background: var(--color-accent);
		color: white;
		font: inherit;
		font-weight: 700;
		cursor: pointer;
	}
	button.primary:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}
</style>
