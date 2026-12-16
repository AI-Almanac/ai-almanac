<script lang="ts">
	import { failureOf, settled } from '#lib/api/core.js';
	import { listDataSources, type DataSource } from '#lib/api/data-sources.js';
	import {
		failureMessage,
		getForecastModels,
		getInitSources,
		listBlends,
		type Blend,
		updateForecastSchedule,
		type ForecastModel,
		type ForecastScheduleOut,
		type InitSource
	} from '#lib/api/index.js';
	import type { FocusAreaValue } from '#lib/api/jobs.js';
	import ScheduleCadenceFields from '#lib/components/forecast-setup/ScheduleCadenceFields.svelte';
	import ScheduleCard from '#lib/components/forecast-setup/ScheduleCard.svelte';
	import ScheduleForecastFields from '#lib/components/forecast-setup/ScheduleForecastFields.svelte';
	import {
		buildScheduleUpdate,
		registeredModelsOf,
		scheduleExtent,
		scheduleSettingsOf,
		scheduleSettingsValid
	} from '#lib/components/forecast-setup/schedule-helpers.js';
	import { useScheduling } from '#lib/components/forecast-setup/scheduling-context.js';

	interface Props {
		/** The host keys this view by schedule, so the form starts from it once and keeps edits. */
		schedule: ForecastScheduleOut;
		/** The workspace's study area, which a schedule covering the world can switch to. */
		area?: FocusAreaValue | null;
		onDeleted?: () => void;
	}

	let { schedule, area = null, onDeleted }: Props = $props();

	const scheduling = useScheduling();
	const isBlend = $derived(Boolean(schedule.blend_id));
	const coveredArea = $derived.by(() => {
		const extent = scheduleExtent(schedule);
		return extent && extent !== 'global' ? extent : area;
	});

	// svelte-ignore state_referenced_locally
	let settings = $state(scheduleSettingsOf(schedule));
	let saving = $state(false);
	let feedback = $state<{ tone: 'info' | 'error'; text: string } | null>(null);
	type Choices = {
		models: ForecastModel[];
		sources: InitSource[];
		archives: DataSource[];
		blend?: Blend;
	};
	let choices = $state<Choices | null>(null);
	let choicesFailure = $state<string | null>(null);
	let loadingChoices = $state(false);

	const canSave = $derived(scheduleSettingsValid(settings, schedule.start_date, isBlend));
	const registeredModels = $derived(
		choices
			? registeredModelsOf(schedule.model_source_ids ?? [], choices.models, choices.archives)
			: []
	);

	const members = $derived.by(() => {
		const blend = choices?.blend;
		if (!blend) return [];
		const saved = schedule.params.forecast_model_ids;
		return blend.model_names.filter(
			(name) => !Array.isArray(saved) || !saved.length || saved.includes(name)
		);
	});
	const blendIds = $derived(
		members.flatMap((name) => choices?.blend?.forecast_models?.[name] ?? [])
	);
	const modelNames = $derived.by(() => {
		if (!choices) return [];
		if (isBlend)
			return members.map((name) => {
				const linked = choices?.blend?.forecast_models?.[name];
				return choices?.models.find((model) => model.id === linked)?.display_name ?? name;
			});
		return (schedule.model_source_ids ?? []).map(
			(id) =>
				choices?.models.find((model) => model.id === id)?.display_name ??
				registeredModels.find((entry) => entry.id === id)?.name ??
				'Registered model'
		);
	});

	/** The model and source lists the fields need; archive names only label older schedules. */
	async function loadChoices() {
		loadingChoices = true;
		const [models, sources, archives, blends] = await Promise.allSettled([
			getForecastModels(),
			getInitSources(),
			isBlend ? [] : listDataSources('model'),
			isBlend ? listBlends() : []
		]);
		const blend = settled(blends, []).find((entry) => entry.id === schedule.blend_id);
		choicesFailure =
			failureOf(models, sources, blends) ??
			(isBlend && !blend ? 'The trained blend is unavailable.' : null);
		choices = choicesFailure
			? null
			: {
					models: settled(models, []),
					sources: settled(sources, []),
					archives: settled(archives, []),
					blend
				};
		loadingChoices = false;
	}
	void loadChoices();

	async function save() {
		if (!canSave || saving) return;
		saving = true;
		feedback = null;
		try {
			await updateForecastSchedule(
				schedule.id,
				buildScheduleUpdate(settings, schedule, coveredArea)
			);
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
	<ScheduleCard
		{schedule}
		{modelNames}
		{onDeleted}
		title={schedule.season_window && schedule.season_year
			? `${schedule.season_window.name} ${schedule.season_year}`
			: 'Automatic updates'}
	/>
	{#if choices?.blend}<p class="note">
			Uses the models and study area of <strong>{choices.blend.name}</strong>.
		</p>{/if}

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

		{#if choices}
			<ScheduleForecastFields
				bind:modelIds={settings.modelIds}
				bind:initSource={settings.initSource}
				bind:coverage={settings.coverage}
				forecastModels={choices.models}
				{registeredModels}
				{blendIds}
				initSources={choices.sources}
				area={coveredArea}
				{isBlend}
			/>
			<p class="note">Changes apply to future forecasts.</p>
		{:else if choicesFailure}
			<p class="error" role="alert">
				Couldn’t load the models and data sources: {choicesFailure}
				<button type="button" class="retry" disabled={loadingChoices} onclick={loadChoices}>
					{loadingChoices ? 'Retrying…' : 'Retry'}
				</button>
			</p>
		{/if}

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
	.retry {
		margin-left: var(--space-1);
		padding: 0 var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		cursor: pointer;
	}
	.note {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-label);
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
