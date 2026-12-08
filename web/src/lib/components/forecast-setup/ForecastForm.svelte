<script lang="ts">
	import { failureMessage } from '$lib/api/core';
	import {
		createForecast,
		createForecastSchedule,
		previewForecastSchedule,
		type Blend,
		type Forecast,
		type ForecastModel,
		type ForecastScheduleOut,
		type ForecastSchedulePreviewOut,
		type InitSource
	} from '$lib/api';
	import type { SeasonWindow } from '$lib/api/workspace-settings';
	import SegmentedTabs from '$lib/components/SegmentedTabs.svelte';
	import {
		canSubmit,
		forecastRequest,
		runnableModels,
		sharedInitSources,
		unlinkedModels,
		type ForecastFields
	} from './forecast-form';
	import ScheduleCadenceFields from './ScheduleCadenceFields.svelte';
	import {
		buildScheduleCreateRequest,
		buildSchedulePreviewRequest,
		canSubmitSchedule,
		defaultSeasonDates,
		formatScheduleDay,
		type ScheduleFormFields,
		type StandaloneCadence
	} from './schedule-helpers';
	import { useScheduling } from './scheduling-context';

	interface Props {
		/** The blends a forecast can be run from: the finished ones. */
		blends: Blend[];
		forecastModels: ForecastModel[];
		initSources: InitSource[];
		/** The blend the form opens on, when its host has an obvious one. */
		startBlendId?: string;
		/** The models picked to begin with; ones the opening blend cannot run are dropped. */
		startModelNames?: string[];
		/** Season window used to default schedule start and end dates. */
		defaultSeasonWindow?: SeasonWindow | null;
		onSubmitted: (forecast: Forecast) => void | Promise<void>;
		onScheduleCreated?: (schedule: ForecastScheduleOut) => void | Promise<void>;
		onCancel: () => void;
		/** Re-fetches blend and live-model links in place after linking in data source settings. */
		onRefresh?: () => void | Promise<void>;
	}

	let {
		blends,
		forecastModels,
		initSources,
		startBlendId = '',
		startModelNames = [],
		defaultSeasonWindow = null,
		onSubmitted,
		onScheduleCreated,
		onCancel,
		onRefresh
	}: Props = $props();

	const scheduling = useScheduling();

	// Where the form opens is only a starting point, so later changes to it are not followed.
	// svelte-ignore state_referenced_locally
	let blendId = $state(startBlendId);
	// svelte-ignore state_referenced_locally
	let modelNames = $state<string[]>(startModelNames);
	let initSource = $state('gfs');
	let initTime = $state('');
	// A number input binds a number, or undefined while it is empty.
	let maxIssueDates = $state<number | undefined>(undefined);
	let seasonYear = $state<number | undefined>(undefined);
	let submitting = $state(false);
	let submitError = $state<string | null>(null);
	let refreshing = $state(false);

	type Mode = 'once' | 'schedule';
	type TargetKind = ScheduleFormFields['targetKind'];
	const MODE_OPTIONS = [
		{ value: 'once', label: 'Run once' },
		{ value: 'schedule', label: 'Schedule automatic updates' }
	];
	const TARGET_OPTIONS = [
		{ value: 'blend', label: 'Trained blend' },
		{ value: 'standalone', label: 'Standalone models' }
	];

	let mode = $state<Mode>('once');
	let targetKind = $state<TargetKind>('blend');
	let scheduleName = $state('');
	let standaloneModelIds = $state<string[]>([]);
	let cadenceKind = $state<StandaloneCadence>('weekly');
	let cadenceWeekdays = $state<number[]>([0]);
	let leadDay = $state<number>(45);
	// svelte-ignore state_referenced_locally
	const initialDates = defaultSeasonDates(defaultSeasonWindow);
	let startDate = $state(initialDates.startDate);
	let endDate = $state(initialDates.endDate);
	let noEndDate = $state(false);

	let preview = $state<ForecastSchedulePreviewOut | null>(null);
	let previewLoading = $state(false);
	let previewError = $state<string | null>(null);

	const schedulingMode = $derived(mode === 'schedule');
	const usesBlend = $derived(!schedulingMode || targetKind === 'blend');
	const targetNote = $derived(
		usesBlend
			? 'Runs a finished blend’s models forward from the latest conditions and applies the blend’s trained weights.'
			: 'Runs each chosen model forward from the latest conditions on its own, without blending.'
	);
	const blend = $derived(blends.find((candidate) => candidate.id === blendId) ?? null);
	const runnable = $derived(runnableModels(blend, forecastModels));
	const unlinked = $derived(unlinkedModels(blend));
	const fields = $derived<ForecastFields>({
		blendId,
		modelNames,
		initSource,
		initTime,
		maxIssueDates,
		seasonYear
	});
	const scheduleFields = $derived<ScheduleFormFields>({
		targetKind,
		name: scheduleName,
		blendId,
		modelNames,
		standaloneModelIds,
		initSource,
		cadenceKind,
		cadenceWeekdays,
		leadDay,
		startDate,
		endDate,
		noEndDate,
		seasonYear,
		workspaceId: scheduling.workspaceId,
		seasonWindow: defaultSeasonWindow
	});
	const validSchedule = $derived(canSubmitSchedule(scheduleFields, unlinked.length));
	const valid = $derived(schedulingMode ? validSchedule : canSubmit(fields, blend));

	const chosenModels = $derived(
		usesBlend
			? runnable
					.filter((entry) => modelNames.length === 0 || modelNames.includes(entry.name))
					.map((entry) => entry.model)
			: forecastModels.filter((model) => standaloneModelIds.includes(model.id))
	);
	const usableInitSources = $derived(sharedInitSources(chosenModels, initSources));

	// Some models can't start from every source (AIFS needs IFS), so the pick
	// moves to one every chosen model can use.
	$effect(() => {
		const usable = usableInitSources.map((source) => source.id);
		if (usable.length > 0 && !usable.includes(initSource)) {
			initSource = usable[0];
		}
	});

	// A model picked for one blend is dropped when the blend chosen next does not have it.
	$effect(() => {
		const names = new Set(runnable.map((entry) => entry.name));
		if (modelNames.some((name) => !names.has(name))) {
			modelNames = modelNames.filter((name) => names.has(name));
		}
	});

	// With no blend to follow, a schedule can only run standalone models.
	$effect(() => {
		if (schedulingMode && blends.length === 0 && forecastModels.length > 0) {
			targetKind = 'standalone';
		}
	});

	// Live schedule preview (debounced) to surface cadence & GPU resource warnings.
	$effect(() => {
		if (!schedulingMode || !validSchedule) {
			preview = null;
			previewError = null;
			previewLoading = false;
			return;
		}
		const req = buildSchedulePreviewRequest(scheduleFields);
		let cancelled = false;
		previewLoading = true;
		const timer = setTimeout(async () => {
			try {
				const res = await previewForecastSchedule(req);
				if (cancelled) return;
				preview = res;
				previewError = null;
			} catch (err) {
				if (cancelled) return;
				preview = null;
				previewError = failureMessage(err);
			} finally {
				if (!cancelled) previewLoading = false;
			}
		}, 250);
		return () => {
			cancelled = true;
			clearTimeout(timer);
		};
	});

	function toggled(picked: string[], value: string): string[] {
		return picked.includes(value) ? picked.filter((p) => p !== value) : [...picked, value];
	}

	async function refresh() {
		if (!onRefresh || refreshing) return;
		refreshing = true;
		submitError = null;
		try {
			await onRefresh();
		} catch (err) {
			submitError = failureMessage(err);
		} finally {
			refreshing = false;
		}
	}

	async function createSchedule() {
		const created = await createForecastSchedule(buildScheduleCreateRequest(scheduleFields));
		await scheduling.refresh();
		await onScheduleCreated?.(created);
	}

	async function submit() {
		if (!valid || submitting) return;
		submitting = true;
		submitError = null;
		try {
			if (schedulingMode) await createSchedule();
			else await onSubmitted(await createForecast(forecastRequest(fields)));
		} catch (err) {
			submitError = failureMessage(err);
		} finally {
			submitting = false;
		}
	}
</script>

<div class="form">
	{#if scheduling.enabled}
		<div class="toggle-bar">
			<SegmentedTabs
				options={MODE_OPTIONS}
				value={mode}
				onSelect={(value) => (mode = value as Mode)}
				ariaLabel="Forecast run mode"
			/>
			{#if schedulingMode && forecastModels.length > 0}
				<SegmentedTabs
					options={TARGET_OPTIONS}
					value={targetKind}
					onSelect={(value) => (targetKind = value as TargetKind)}
					ariaLabel="Schedule target"
				/>
			{/if}
		</div>
	{/if}

	<p class="muted">{targetNote}</p>

	{#if schedulingMode}
		<label class="field">
			<span>Schedule name <span class="optional">(optional)</span></span>
			<input
				type="text"
				bind:value={scheduleName}
				placeholder={blend?.name || 'e.g. Kiremt 2026 Auto-Update'}
			/>
		</label>
	{/if}

	{#if usesBlend}
		<label class="field" data-tour="forecast-blend">
			<span>Blend</span>
			<select bind:value={blendId}>
				<option value="" disabled>Select a completed blend…</option>
				{#each blends as candidate (candidate.id)}
					<option value={candidate.id}>{candidate.name || 'Untitled blend'}</option>
				{/each}
			</select>
			{#if blendId === '' && blends.length === 0}
				<p class="muted">No completed blends yet. Train one first.</p>
			{/if}
		</label>
	{/if}

	<label class="field" data-tour="forecast-init">
		<span>Initialization data source</span>
		<select bind:value={initSource}>
			{#each initSources as source (source.id)}
				<option value={source.id} disabled={!usableInitSources.includes(source)}>
					{source.display_name}
				</option>
			{/each}
		</select>
		<p class="muted">The conditions each live rollout is initialized from.</p>
	</label>

	{#if usesBlend && blend}
		<fieldset class="field" data-tour="forecast-models">
			<legend>Forecast models</legend>
			{#if unlinked.length > 0}
				<p class="muted">
					Every model in a blend needs a live forecast model before the blend can forecast. Not
					linked yet: {unlinked.join(', ')}. Choose one for each in its
					<a href="/data-sources" target="_blank" rel="noopener noreferrer">data source settings</a
					>.{#if onRefresh}
						<button type="button" class="inline-refresh" disabled={refreshing} onclick={refresh}>
							{refreshing ? 'Refreshing…' : 'Refresh models'}
						</button>
					{/if}
				</p>
			{/if}
			{#if runnable.length > 0}
				<div class="model-grid">
					{#each runnable as entry (entry.name)}
						<label class="checkbox">
							<input
								type="checkbox"
								checked={modelNames.includes(entry.name)}
								onchange={() => (modelNames = toggled(modelNames, entry.name))}
							/>
							<span>{entry.model.display_name}</span>
						</label>
					{/each}
				</div>
			{/if}
		</fieldset>
	{:else if !usesBlend}
		<fieldset class="field">
			<legend>Standalone forecast models</legend>
			<div class="model-grid">
				{#each forecastModels as model (model.id)}
					<label class="checkbox">
						<input
							type="checkbox"
							checked={standaloneModelIds.includes(model.id)}
							onchange={() => (standaloneModelIds = toggled(standaloneModelIds, model.id))}
						/>
						<span>{model.display_name}</span>
					</label>
				{/each}
			</div>
			{#if standaloneModelIds.length === 0}
				<p class="muted">Select at least one model to schedule.</p>
			{/if}
		</fieldset>
	{/if}

	{#if !schedulingMode && blend}
		<details class="advanced">
			<summary>Advanced</summary>
			<label class="field">
				<span>Init time (UTC)</span>
				<input type="text" bind:value={initTime} placeholder="defaults to latest available" />
			</label>
			<label class="field">
				<span>Max season issue dates</span>
				<input
					type="number"
					min="1"
					bind:value={maxIssueDates}
					placeholder="defaults to the whole season-to-date"
				/>
			</label>
			<label class="field">
				<span>Season year</span>
				<input
					type="number"
					min="1900"
					max="2200"
					bind:value={seasonYear}
					placeholder="defaults to this year's season"
				/>
				<p class="muted">Choose a past year to forecast a season that has ended again.</p>
			</label>
		</details>
	{/if}

	{#if schedulingMode}
		<ScheduleCadenceFields
			bind:cadenceKind
			bind:cadenceWeekdays
			bind:leadDay
			bind:endDate
			bind:noEndDate
			bind:startDate
			startEditable
			locked={targetKind === 'blend'}
		/>

		{#if previewLoading}
			<p class="muted">Estimating schedule &amp; GPU load…</p>
		{:else if preview}
			{@const estimate = preview.resource_estimate}
			<div class="preview">
				<div class="preview-summary">
					<strong>{preview.cadence_description}</strong>
					{#if preview.first_issue_date}<span
							>First issue: {formatScheduleDay(preview.first_issue_date)}</span
						>{/if}
					{#if estimate.remaining_runs != null}<span>Est. runs: {estimate.remaining_runs}</span
						>{/if}
					<span>
						~{estimate.gpu_minutes_per_run.toFixed(0)} min/run · {estimate.gpu_hours_per_week.toFixed(
							1
						)} GPU-hrs/wk
					</span>
				</div>
				{#if estimate.warning}
					<div class="resource-warning" role="alert">
						<strong>GPU load notice:</strong>
						<span>{estimate.warning}</span>
					</div>
				{/if}
			</div>
		{:else if previewError}
			<p class="muted">{previewError}</p>
		{/if}
	{/if}

	{#if submitError}
		<p class="error" role="alert">{submitError}</p>
	{/if}

	<div class="form-actions">
		<button type="button" class="ghost" onclick={onCancel}>Cancel</button>
		<button
			type="button"
			class="primary"
			data-tour="forecast-run"
			disabled={!valid || submitting}
			onclick={submit}
		>
			{#if schedulingMode}
				{submitting ? 'Creating schedule…' : 'Create schedule'}
			{:else}
				{submitting ? 'Submitting…' : 'Run forecast'}
			{/if}
		</button>
	</div>
</div>

<style>
	.form {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}
	.muted {
		margin: 0;
		color: var(--color-text-muted);
		font-size: 0.9rem;
	}
	.muted a {
		color: var(--color-accent);
		text-decoration: underline;
	}
	.muted a:hover {
		color: var(--color-accent-hover);
	}
	.inline-refresh {
		margin-left: 0.4rem;
		padding: 0.15rem 0.55rem;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		font-size: 0.8rem;
		font-weight: 650;
		cursor: pointer;
	}
	.inline-refresh:hover:not(:disabled) {
		border-color: var(--color-accent-border);
		color: var(--color-accent);
	}
	.inline-refresh:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
	}
	.field > span,
	.field legend {
		font-size: 0.8rem;
		font-weight: 700;
		color: var(--color-text);
	}
	.field input,
	.field select {
		padding: 0.55rem 0.65rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-bg);
		color: var(--color-text);
		font: inherit;
	}
	fieldset.field {
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.45rem;
		padding: 0.75rem;
	}
	.model-grid {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem 1.25rem;
	}
	.checkbox {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		font-size: 0.9rem;
		color: var(--color-text);
	}
	.advanced summary {
		cursor: pointer;
		font-weight: 700;
		font-size: 0.85rem;
		color: var(--color-text);
	}
	.advanced[open] {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		margin-top: 0.5rem;
	}
	.form-actions {
		display: flex;
		justify-content: flex-end;
		gap: 0.6rem;
	}
	button.primary,
	button.ghost {
		border-radius: 0.4rem;
		padding: 0.55rem 0.9rem;
		font-weight: 750;
		cursor: pointer;
		border: 1px solid var(--color-border);
	}
	button.primary {
		background: var(--color-accent);
		border-color: var(--color-accent);
		color: white;
	}
	button.primary:disabled {
		opacity: 0.55;
		cursor: not-allowed;
	}
	button.ghost {
		background: var(--color-surface);
		color: var(--color-text);
	}
	.error {
		margin: 0;
		color: var(--color-danger);
		font-size: 0.85rem;
	}
	.toggle-bar {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-2);
	}
	.optional {
		font-weight: 400;
		color: var(--color-text-muted);
	}
	.preview {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
		padding: var(--space-2) var(--space-3);
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.35rem;
		background: var(--color-bg);
		font-size: var(--text-size-caption);
	}
	.preview-summary {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-1) var(--space-3);
		color: var(--color-text-muted);
	}
	.preview-summary strong {
		color: var(--color-text);
	}
	.resource-warning {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-1);
		padding: var(--space-1) var(--space-2);
		border: 1px solid var(--color-status-running-border);
		border-radius: 0.3rem;
		background: var(--color-status-running-bg);
		color: var(--color-status-running);
		line-height: 1.35;
	}
</style>
