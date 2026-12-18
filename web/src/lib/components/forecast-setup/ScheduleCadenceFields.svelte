<script lang="ts">
	import {
		ROLLOUT_DAY_OPTIONS,
		toggleWeekday,
		WEEKDAY_OPTIONS,
		weekdaysForCadence,
		type StandaloneCadence
	} from './schedule-helpers';

	interface Props {
		cadenceKind: StandaloneCadence;
		cadenceWeekdays: number[];
		leadDay: number;
		endDate: string;
		noEndDate: boolean;
		/** The first issue date; the end date cannot come before it. */
		startDate?: string;
		/** Whether the start date is chosen here or is already fixed. */
		startEditable?: boolean;
		/** A blend schedule follows the blend's trained cadence, so only its end date can change. */
		locked?: boolean;
	}

	let {
		cadenceKind = $bindable(),
		cadenceWeekdays = $bindable(),
		leadDay = $bindable(),
		endDate = $bindable(),
		noEndDate = $bindable(),
		startDate = $bindable(''),
		startEditable = false,
		locked = false
	}: Props = $props();

	const picksWeekdays = $derived(
		!locked && (cadenceKind === 'weekly' || cadenceKind === 'weekdays')
	);

	function chooseCadence(next: StandaloneCadence) {
		cadenceKind = next;
		cadenceWeekdays = weekdaysForCadence(next, cadenceWeekdays);
	}
</script>

{#if locked}
	<p class="locked-notice">The blend sets the issue dates. Each forecast covers 45 days.</p>
{/if}

<div class="row">
	{#if !locked}
		<label class="field">
			<span>Frequency</span>
			<select
				value={cadenceKind}
				onchange={(e) => chooseCadence(e.currentTarget.value as StandaloneCadence)}
			>
				<option value="daily">Daily</option>
				<option value="weekly">Weekly</option>
				<option value="weekdays">Selected days</option>
			</select>
		</label>

		<label class="field narrow">
			<span>Forecast length</span>
			<select bind:value={leadDay}>
				{#each ROLLOUT_DAY_OPTIONS as days (days)}
					<option value={days}>{days} days</option>
				{/each}
			</select>
		</label>
	{/if}

	{#if startEditable}
		<label class="field">
			<span>Start date</span>
			<input type="date" bind:value={startDate} required />
		</label>
	{/if}

	{#if locked || !noEndDate}
		<label class="field">
			<span>End date</span>
			<input type="date" bind:value={endDate} min={startDate || undefined} />
		</label>
	{/if}

	{#if !locked}
		<label class="checkbox">
			<input type="checkbox" bind:checked={noEndDate} />
			<span>No end date (run until paused)</span>
		</label>
	{/if}
</div>

{#if picksWeekdays}
	<div class="weekdays" role="group" aria-label="Issue days">
		<span class="label">{cadenceKind === 'weekly' ? 'Issue day' : 'Issue days'}</span>
		<div class="days">
			{#each WEEKDAY_OPTIONS as day (day.value)}
				<button
					type="button"
					class="weekday-pill"
					class:selected={cadenceWeekdays.includes(day.value)}
					aria-pressed={cadenceWeekdays.includes(day.value)}
					title={day.label}
					onclick={() => (cadenceWeekdays = toggleWeekday(cadenceKind, cadenceWeekdays, day.value))}
				>
					{day.short}
				</button>
			{/each}
		</div>
	</div>
{/if}

<style>
	.locked-notice {
		margin: 0;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		gap: var(--space-2);
	}
	.field {
		display: flex;
		flex: 1 1 8rem;
		flex-direction: column;
		gap: var(--space-1);
		min-width: 0;
	}
	.field.narrow {
		flex: 1 1 7rem;
	}
	.field > span,
	.label {
		font-size: var(--text-size-caption);
		font-weight: 700;
		color: var(--color-text);
	}
	.field input,
	.field select {
		padding: var(--space-1) var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-bg);
		color: var(--color-text);
		font: inherit;
		font-size: var(--text-size-label);
	}
	.checkbox {
		display: flex;
		align-items: center;
		gap: var(--space-1);
		padding-bottom: var(--space-1);
		font-size: var(--text-size-label);
		color: var(--color-text);
	}
	.weekdays {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-1);
	}
	.days {
		display: flex;
		flex: 1 1 18rem;
		min-width: 0;
		max-width: 22rem;
		gap: 0.16rem;
	}
	.weekday-pill {
		flex: 1 1 0;
		min-width: 0;
		padding: 0.35rem 0;
		border: 1px solid var(--color-border);
		border-radius: 0.3rem;
		background: var(--color-bg);
		color: var(--color-text);
		font-size: var(--text-size-caption);
		font-weight: 600;
		cursor: pointer;
	}
	.weekday-pill.selected {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: white;
	}
</style>
