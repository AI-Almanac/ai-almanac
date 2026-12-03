<script lang="ts">
	import { failureMessage } from '$lib/api/core';
	import {
		createForecast,
		createForecastSchedule,
		previewForecastSchedule,
		type Blend,
		type CadenceKind,
		type Forecast,
		type ForecastModel,
		type ForecastScheduleOut,
		type ForecastSchedulePreviewOut,
		type InitSource
	} from '$lib/api';
	import type { SeasonWindow } from '$lib/api/workspace-settings';
	import {
		canSubmit,
		forecastRequest,
		runnableModels,
		unlinkedModels,
		type ForecastFields
	} from './forecast-form';
	import {
		buildScheduleCreateRequest,
		buildSchedulePreviewRequest,
		canSubmitSchedule,
		defaultSeasonDates,
		ROLLOUT_DAY_OPTIONS,
		WEEKDAY_OPTIONS,
		type ScheduleFormFields
	} from './schedule-helpers';

	interface Props {
		/** The blends a forecast can be run from: the finished ones. */
		blends: Blend[];
		forecastModels: ForecastModel[];
		initSources: InitSource[];
		/** The blend the form opens on, when its host has an obvious one. */
		startBlendId?: string;
		/** The models picked to begin with; ones the opening blend cannot run are dropped. */
		startModelNames?: string[];
		/** Whether the current user can create automatic forecast schedules. */
		forecastSchedulingEnabled?: boolean;
		/** Workspace to attach newly created schedules to, when inside a workspace. */
		workspaceId?: string | null;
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
		forecastSchedulingEnabled = false,
		workspaceId = null,
		defaultSeasonWindow = null,
		onSubmitted,
		onScheduleCreated,
		onCancel,
		onRefresh
	}: Props = $props();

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

	// Schedule mode state
	let mode = $state<'once' | 'schedule'>('once');
	let targetKind = $state<'blend' | 'standalone'>('blend');
	let scheduleName = $state('');
	let standaloneModelIds = $state<string[]>([]);
	let scheduleInitTime = $state<'00' | '12'>('00');
	let cadenceKind = $state<Exclude<CadenceKind, 'blend'>>('weekly');
	let cadenceWeekdays = $state<number[]>([0]); // Default Monday
	let leadDay = $state<number>(45);
	// svelte-ignore state_referenced_locally
	const initialDates = defaultSeasonDates(defaultSeasonWindow);
	let startDate = $state(initialDates.startDate);
	let endDate = $state(initialDates.endDate);
	let runUntilPaused = $state(false);

	let preview = $state<ForecastSchedulePreviewOut | null>(null);
	let previewLoading = $state(false);
	let previewError = $state<string | null>(null);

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
		initTime: scheduleInitTime,
		cadenceKind,
		cadenceWeekdays,
		leadDay,
		startDate,
		endDate,
		runUntilPaused,
		seasonYear,
		workspaceId,
		seasonWindow: defaultSeasonWindow
	});
	const validOnce = $derived(canSubmit(fields, blend));
	const validSchedule = $derived(canSubmitSchedule(scheduleFields, unlinked.length));
	const valid = $derived(mode === 'schedule' ? validSchedule : validOnce);

	// A model picked for one blend is dropped when the blend chosen next does not have it.
	$effect(() => {
		const names = new Set(runnable.map((entry) => entry.name));
		if (modelNames.some((name) => !names.has(name))) {
			modelNames = modelNames.filter((name) => names.has(name));
		}
	});

	// If switching to schedule mode when no blends exist but standalone models do, default to standalone.
	$effect(() => {
		if (mode === 'schedule' && blends.length === 0 && forecastModels.length > 0) {
			targetKind = 'standalone';
		}
	});

	// Live schedule preview (debounced) to surface cadence & GPU resource warnings.
	$effect(() => {
		if (mode !== 'schedule' || !validSchedule) {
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

	function toggleModel(name: string) {
		modelNames = modelNames.includes(name)
			? modelNames.filter((picked) => picked !== name)
			: [...modelNames, name];
	}

	function toggleStandaloneModel(id: string) {
		standaloneModelIds = standaloneModelIds.includes(id)
			? standaloneModelIds.filter((picked) => picked !== id)
			: [...standaloneModelIds, id];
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

	function setCadenceKind(next: Exclude<CadenceKind, 'blend'>) {
		cadenceKind = next;
		if (next === 'weekly' && cadenceWeekdays.length !== 1) {
			cadenceWeekdays = [cadenceWeekdays[0] ?? 0];
		} else if (next === 'weekdays' && cadenceWeekdays.length === 0) {
			cadenceWeekdays = [0, 3];
		}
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

	async function submit() {
		if (!valid || submitting) return;
		submitting = true;
		submitError = null;
		try {
			if (mode === 'schedule') {
				const created = await createForecastSchedule(buildScheduleCreateRequest(scheduleFields));
				await onScheduleCreated?.(created);
			} else {
				await onSubmitted(await createForecast(forecastRequest(fields)));
			}
		} catch (err) {
			submitError = failureMessage(err);
		} finally {
			submitting = false;
		}
	}
</script>

<div class="form">
	{#if forecastSchedulingEnabled}
		<div class="toggle-bar">
			<div class="mode-toggle" role="radiogroup" aria-label="Forecast run mode">
				<button
					type="button"
					role="radio"
					aria-checked={mode === 'once'}
					class="mode-option"
					class:active={mode === 'once'}
					onclick={() => (mode = 'once')}
				>
					Run once
				</button>
				<button
					type="button"
					role="radio"
					aria-checked={mode === 'schedule'}
					class="mode-option"
					class:active={mode === 'schedule'}
					onclick={() => (mode = 'schedule')}
				>
					Schedule automatic updates
				</button>
			</div>

			{#if mode === 'schedule' && forecastModels.length > 0}
				<div class="target-toggle" role="radiogroup" aria-label="Schedule target">
					<button
						type="button"
						role="radio"
						aria-checked={targetKind === 'blend'}
						class="mode-option"
						class:active={targetKind === 'blend'}
						onclick={() => (targetKind = 'blend')}
					>
						Trained Blend
					</button>
					<button
						type="button"
						role="radio"
						aria-checked={targetKind === 'standalone'}
						class="mode-option"
						class:active={targetKind === 'standalone'}
						onclick={() => (targetKind = 'standalone')}
					>
						Standalone models
					</button>
				</div>
			{/if}
		</div>
	{/if}

	{#if mode === 'once'}
		<div class="schedule-row">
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

			<label class="field" data-tour="forecast-init">
				<span>Init source</span>
				<select bind:value={initSource}>
					{#each initSources as source (source.id)}
						<option value={source.id}>{source.display_name}</option>
					{/each}
				</select>
			</label>
		</div>
	{:else}
		<div class="schedule-row">
			<label class="field">
				<span>Schedule name <span class="optional">(optional)</span></span>
				<input
					type="text"
					bind:value={scheduleName}
					placeholder={blend?.name || 'e.g. Kiremt 2026 Auto-Update'}
				/>
			</label>

			{#if targetKind === 'blend'}
				<label class="field" data-tour="forecast-blend">
					<span>Blend</span>
					<select bind:value={blendId}>
						<option value="" disabled>Select a completed blend…</option>
						{#each blends as candidate (candidate.id)}
							<option value={candidate.id}>{candidate.name || 'Untitled blend'}</option>
						{/each}
					</select>
				</label>
			{/if}

			<label class="field field-sm" data-tour="forecast-init">
				<span>Init source</span>
				<select bind:value={initSource}>
					{#each initSources as source (source.id)}
						<option value={source.id}>{source.display_name}</option>
					{/each}
				</select>
			</label>

			<label class="field field-xs">
				<span>Init (UTC)</span>
				<select bind:value={scheduleInitTime}>
					<option value="00">00Z</option>
					<option value="12">12Z</option>
				</select>
			</label>
		</div>

		{#if targetKind === 'standalone'}
			<fieldset class="field compact-fieldset">
				<legend>Standalone forecast models</legend>
				<div class="model-grid">
					{#each forecastModels as model (model.id)}
						<label class="checkbox">
							<input
								type="checkbox"
								checked={standaloneModelIds.includes(model.id)}
								onchange={() => toggleStandaloneModel(model.id)}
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
	{/if}

	{#if mode === 'once' && blend}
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
								onchange={() => toggleModel(entry.name)}
							/>
							<span>{entry.model.display_name}</span>
						</label>
					{/each}
				</div>
			{/if}
		</fieldset>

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

	{#if mode === 'schedule'}
		{#if targetKind === 'blend' && blend}
			{#if unlinked.length > 0 || runnable.length > 0}
				<fieldset class="field compact-fieldset" data-tour="forecast-models">
					<legend>Forecast models</legend>
					{#if unlinked.length > 0}
						<p class="muted">
							Not linked to a live model yet: {unlinked.join(', ')}.
						</p>
					{/if}
					{#if runnable.length > 0}
						<div class="model-grid">
							{#each runnable as entry (entry.name)}
								<label class="checkbox">
									<input
										type="checkbox"
										checked={modelNames.includes(entry.name)}
										onchange={() => toggleModel(entry.name)}
									/>
									<span>{entry.model.display_name}</span>
								</label>
							{/each}
						</div>
					{/if}
				</fieldset>
			{/if}

			<p class="locked-notice">
				<strong>Blend cadence locked:</strong> follows trained issue-date cadence (45-day rollout).
			</p>
		{/if}

		<div class="schedule-row">
			{#if targetKind === 'standalone'}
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

			<label class="field field-sm">
				<span>Start date</span>
				<input type="date" bind:value={startDate} required />
			</label>

			{#if targetKind === 'blend' || !runUntilPaused}
				<label class="field field-sm">
					<span>End date</span>
					<input type="date" bind:value={endDate} min={startDate} />
				</label>
			{/if}

			{#if targetKind === 'standalone'}
				<label class="checkbox inline-check">
					<input type="checkbox" bind:checked={runUntilPaused} />
					<span>No end date</span>
				</label>
			{/if}
		</div>

		{#if targetKind === 'standalone' && (cadenceKind === 'weekly' || cadenceKind === 'weekdays')}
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

		{#if previewLoading}
			<p class="muted preview-status">Estimating schedule &amp; GPU load…</p>
		{:else if preview}
			<div class="preview-box">
				<div class="preview-summary">
					<span><strong>{preview.cadence_description}</strong></span>
					{#if preview.first_issue_date}
						<span>First issue: {preview.first_issue_date}</span>
					{/if}
					{#if preview.resource_estimate.remaining_runs != null}
						<span>Est. runs: {preview.resource_estimate.remaining_runs}</span>
					{/if}
					<span>
						~{preview.resource_estimate.gpu_minutes_per_run.toFixed(0)} min/run · {preview.resource_estimate.gpu_hours_per_week.toFixed(
							1
						)}
						GPU-hrs/wk
					</span>
				</div>
				{#if preview.resource_estimate.warning}
					<div class="resource-warning" role="alert">
						<strong>GPU load notice:</strong>
						<span>{preview.resource_estimate.warning}</span>
					</div>
				{/if}
			</div>
		{:else if previewError}
			<p class="muted preview-status">{previewError}</p>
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
			{#if mode === 'schedule'}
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
		gap: 0.55rem;
	}
	.toggle-bar {
		display: flex;
		flex-wrap: wrap;
		gap: 0.45rem;
		align-items: center;
	}
	.mode-toggle,
	.target-toggle {
		display: flex;
		flex-wrap: wrap;
		flex: 1 1 12rem;
		gap: 0.2rem;
		padding: 0.18rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-bg);
	}
	.mode-option {
		flex: 1 1 auto;
		padding: 0.28rem 0.55rem;
		border: 1px solid transparent;
		border-radius: 0.3rem;
		background: transparent;
		color: var(--color-text-muted);
		font-size: 0.78rem;
		font-weight: 650;
		cursor: pointer;
	}
	.mode-option.active {
		background: var(--color-surface);
		border-color: var(--color-border);
		color: var(--color-text);
		box-shadow: 0 1px 2px rgba(36, 33, 29, 0.06);
	}
	.optional {
		font-weight: 400;
		color: var(--color-text-muted);
	}
	.muted {
		margin: 0;
		color: var(--color-text-muted);
		font-size: 0.78rem;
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
		gap: 0.2rem;
		min-width: 0;
	}
	.schedule-row > .field {
		flex: 1 1 10rem;
	}
	.schedule-row > .field-sm {
		flex: 1 1 7.5rem;
	}
	.schedule-row > .field-xs {
		flex: 0 1 6rem;
	}
	.field > span,
	.field legend {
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
	fieldset.field {
		flex: 0 0 auto;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.4rem;
		padding: 0.45rem 0.6rem;
		margin: 0;
	}
	.model-grid {
		display: flex;
		flex-wrap: wrap;
		gap: 0.25rem 0.9rem;
	}
	.checkbox {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		font-size: 0.8rem;
		color: var(--color-text);
	}
	.inline-check {
		align-self: flex-end;
		padding-bottom: 0.35rem;
		white-space: nowrap;
	}
	.schedule-row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.5rem;
		align-items: flex-end;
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
	.locked-notice {
		margin: 0;
		font-size: 0.76rem;
		color: var(--color-text-muted);
	}
	.locked-notice strong {
		color: var(--color-text);
	}
	.preview-box {
		display: flex;
		flex-direction: column;
		gap: 0.3rem;
		padding: 0.42rem 0.6rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.35rem;
		background: var(--color-bg);
		font-size: 0.78rem;
	}
	.preview-summary {
		display: flex;
		flex-wrap: wrap;
		gap: 0.2rem 0.65rem;
		color: var(--color-text-muted);
	}
	.preview-summary strong {
		color: var(--color-text);
	}
	.resource-warning {
		display: flex;
		flex-wrap: wrap;
		gap: 0.2rem;
		padding: 0.3rem 0.5rem;
		border-radius: 0.3rem;
		border: 1px solid rgba(155, 107, 43, 0.35);
		background: var(--color-status-running-bg);
		color: var(--color-status-running);
		font-size: 0.76rem;
		line-height: 1.35;
	}
	.preview-status {
		font-size: 0.76rem;
	}
	.advanced summary {
		cursor: pointer;
		font-weight: 700;
		font-size: 0.8rem;
		color: var(--color-text);
	}
	.advanced[open] {
		display: flex;
		flex-direction: column;
		gap: 0.55rem;
		margin-top: 0.35rem;
	}
	.form-actions {
		display: flex;
		justify-content: flex-end;
		gap: 0.45rem;
		padding-top: 0.15rem;
	}
	button.primary,
	button.ghost {
		border-radius: 0.35rem;
		padding: 0.38rem 0.75rem;
		font-size: 0.82rem;
		font-weight: 700;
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
		font-size: 0.8rem;
	}
</style>
