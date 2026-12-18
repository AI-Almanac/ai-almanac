<script lang="ts">
	import { onDestroy } from 'svelte';
	import { failureMessage } from '#lib/api/core.js';
	import {
		checkForecast,
		createForecast,
		createForecastSchedule,
		previewForecastSchedule,
		type Blend,
		type Forecast,
		type ForecastCheck,
		type ForecastModel,
		type ForecastScheduleOut,
		type ForecastSchedulePreviewOut,
		type InitSource,
		type SeasonState
	} from '#lib/api/index.js';
	import type { FocusAreaValue } from '#lib/api/jobs.js';
	import type { SeasonWindow } from '#lib/api/workspace-settings.js';
	import SegmentedTabs from '#lib/components/SegmentedTabs.svelte';
	import {
		SEASON_YEARS,
		seasonStartYearOn,
		seasonYearChoices,
		seasonYearLabel
	} from '#lib/workspace/season-form.js';
	import { toggled } from '#lib/places.js';
	import { debouncedLoad, type Settled } from './debounced-load';
	import {
		canSubmit,
		checkSummary,
		chosenExtent,
		coverageNote,
		coverageOptions,
		defaultCoverage,
		forecastRequest,
		runnableModels,
		sharedInitSources,
		unlinkedModels,
		type ForecastBasisKind,
		type ForecastCoverage,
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
	import { LOCAL_FORECAST_WARNING, useScheduling } from './scheduling-context';

	interface Props {
		/** The blends a forecast can be run from: the finished ones. */
		blends: Blend[];
		forecastModels: ForecastModel[];
		initSources: InitSource[];
		/** The blend the form opens on, when its host has an obvious one. */
		startBlendId?: string;
		/** The models picked to begin with; ones the opening blend cannot run are dropped. */
		startModelNames?: string[];
		/** The workspace season: what a forecast runs over, and where schedule dates start. */
		defaultSeasonWindow?: SeasonWindow | null;
		/** The workspace's season year; unset, the current year. */
		startSeasonYear?: number | null;
		/** The workspace's study area, which a forecast from models alone covers by default. */
		area?: FocusAreaValue | null;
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
		startSeasonYear = null,
		area = null,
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
	// A number input binds a number, or undefined while it is empty. Left empty, the server
	// plans this year's season, and an update follows the season under way.
	// svelte-ignore state_referenced_locally
	let seasonYear = $state<number | undefined>(startSeasonYear ?? undefined);
	// svelte-ignore state_referenced_locally
	const currentSeasonYear = seasonStartYearOn(defaultSeasonWindow);
	// Typing a year the list doesn't offer; once chosen, the list shows it.
	let typingYear = $state(false);
	const seasonChoices = $derived(
		seasonYearChoices(currentSeasonYear, seasonYear).map((year) => ({
			year,
			label: seasonYearLabel(defaultSeasonWindow, year)
		}))
	);
	// Blank until someone picks a date; the server then starts where every model's init data does.
	let pickedFirstIssueDate = $state('');
	let lastIssueDate = $state('');
	let submitting = $state(false);
	let submitError = $state<string | null>(null);
	let refreshing = $state(false);

	type Mode = 'once' | 'schedule';
	const MODE_OPTIONS = [
		{ value: 'once', label: 'Run once' },
		{ value: 'schedule', label: 'Schedule automatic updates' }
	];
	const BASIS_OPTIONS = [
		{ value: 'blend', label: 'Trained blend' },
		{ value: 'standalone', label: 'Models only' }
	];

	let mode = $state<Mode>('once');
	let basis = $state<ForecastBasisKind>('blend');
	let scheduleName = $state('');
	let standaloneModelIds = $state<string[]>([]);
	// svelte-ignore state_referenced_locally
	let coverage = $state<ForecastCoverage>(defaultCoverage(area));
	let cadenceKind = $state<StandaloneCadence>('weekly');
	let cadenceWeekdays = $state<number[]>([0]);
	let leadDay = $state<number>(45);
	const openedAt = new Date();
	const dates = $derived(defaultSeasonDates(defaultSeasonWindow, openedAt, seasonYear));
	const dateKey = $derived(JSON.stringify([basis, blendId, defaultSeasonWindow, seasonYear]));
	let changes = $state<{ key: string; startDate: string; endDate: string } | null>(null);
	const editedDates = $derived(changes?.key === dateKey ? changes : null);
	let noEndDate = $state(false);

	let scheduleAnswer = $state<({ key: string } & Settled<ForecastSchedulePreviewOut>) | null>(null);

	// The latest check and the request it answered; a check of an older request is not shown.
	let answered = $state<({ key: string } & Settled<ForecastCheck>) | null>(null);
	// The season the last check planned; it bounds the issue dates.
	let checkedSeason = $state<SeasonState | null>(null);

	const schedulingMode = $derived(mode === 'schedule');
	const usesBlend = $derived(basis === 'blend');
	const extent = $derived(chosenExtent(coverage, area));
	const targetNote = $derived(
		usesBlend
			? 'Combine the member forecasts using the blend’s trained weights.'
			: 'See a separate rainfall forecast for each model you select.'
	);
	const blend = $derived(blends.find((candidate) => candidate.id === blendId) ?? null);
	const runnable = $derived(runnableModels(blend, forecastModels));
	const unlinked = $derived(unlinkedModels(blend));

	const chosenModels = $derived(
		usesBlend
			? runnable
					.filter(
						(entry) => schedulingMode || modelNames.length === 0 || modelNames.includes(entry.name)
					)
					.map((entry) => entry.model)
			: forecastModels.filter((model) => standaloneModelIds.includes(model.id))
	);
	const usableInitSources = $derived(sharedInitSources(chosenModels, initSources));
	const initSourceName = $derived(
		initSources.find((source) => source.id === initSource)?.display_name ?? initSource
	);

	const fields = $derived<ForecastFields>({
		basis,
		blendId,
		modelNames,
		standaloneModelIds,
		extent,
		initSource,
		season: defaultSeasonWindow,
		seasonYear,
		firstIssueDate: pickedFirstIssueDate,
		lastIssueDate
	});
	const scheduleFields = $derived<ScheduleFormFields>({
		targetKind: basis,
		name: scheduleName,
		blendId,
		modelNames: runnable.map((entry) => entry.name),
		standaloneModelIds,
		extent,
		initSource,
		cadenceKind,
		cadenceWeekdays,
		leadDay,
		startDate: editedDates?.startDate ?? dates.startDate,
		endDate: editedDates?.endDate ?? dates.endDate,
		noEndDate,
		seasonYear,
		workspaceId: scheduling.workspaceId,
		seasonWindow: defaultSeasonWindow
	});
	const validSchedule = $derived(canSubmitSchedule(scheduleFields, unlinked.length));
	const scheduleKey = $derived.by(() => {
		if (!schedulingMode || !validSchedule) return null;
		const request = buildSchedulePreviewRequest(scheduleFields);
		// Only the trained blend knows its first available issue date.
		if (usesBlend && !editedDates) {
			delete request.start_date;
			delete request.end_date;
		}
		return JSON.stringify(request);
	});
	const currentPreview = $derived(scheduleAnswer?.key === scheduleKey ? scheduleAnswer : null);
	const preview = $derived(currentPreview?.value);
	const displayedDates = $derived(
		editedDates ??
			(usesBlend && preview?.start_date
				? { startDate: preview.start_date, endDate: preview.end_date ?? '' }
				: usesBlend && !defaultSeasonWindow
					? { startDate: '', endDate: '' }
					: dates)
	);
	function editDates(update: Partial<typeof dates>) {
		changes = { ...displayedDates, key: dateKey, ...update };
	}
	const validOnce = $derived(canSubmit(fields, blend));
	const requestKey = $derived(JSON.stringify(forecastRequest(fields)));
	const current = $derived(answered?.key === requestKey ? answered : null);
	const currentCheck = $derived(current?.value ?? null);
	const startsForInitData = $derived(currentCheck?.starts_for_init_data ?? null);
	const summary = $derived(
		currentCheck?.can_run ? checkSummary(currentCheck, forecastModels) : null
	);
	const valid = $derived(
		schedulingMode
			? Boolean(preview?.first_issue_date && preview.resource_estimate.remaining_runs !== 0)
			: validOnce && currentCheck?.can_run !== false
	);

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

	// With no blend to follow, a forecast can only run models on their own.
	$effect(() => {
		if (blends.length === 0 && forecastModels.length > 0) {
			basis = 'standalone';
		}
	});

	// Debounced check of a one-off forecast: its season, issue dates and cost, or why it can't run.
	// It follows only the request's text, so a change that leaves the request as it was asks nothing.
	$effect(() => {
		if (schedulingMode || !validOnce || answered?.key === requestKey) return;
		const key = requestKey;
		return debouncedLoad(
			() => checkForecast(JSON.parse(key)),
			(outcome) => {
				answered = { key, ...outcome };
				if (outcome.value) checkedSeason = outcome.value.season;
			}
		);
	});

	// Live schedule preview (debounced) to surface cadence & GPU resource warnings.
	$effect(() => {
		const key = scheduleKey;
		if (!key) {
			scheduleAnswer = null;
			return;
		}
		if (scheduleAnswer?.key === key) return;
		return debouncedLoad(
			() => previewForecastSchedule(JSON.parse(key)),
			(outcome) => (scheduleAnswer = { key, ...outcome })
		);
	});

	/** Dates picked for one season mean nothing in another. */
	function seasonYearChanged() {
		pickedFirstIssueDate = '';
		lastIssueDate = '';
		checkedSeason = null;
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

	let closed = false;
	onDestroy(() => {
		closed = true;
	});

	async function createSchedule() {
		const workspace = scheduling.workspaceId;
		const created = await createForecastSchedule(
			buildScheduleCreateRequest({ ...scheduleFields, ...displayedDates })
		);
		if (workspace !== scheduling.workspaceId) return;
		await scheduling.refresh();
		if (!closed && workspace === scheduling.workspaceId) await onScheduleCreated?.(created);
	}

	async function submit() {
		if (!valid || submitting) return;
		submitting = true;
		submitError = null;
		try {
			if (schedulingMode) await createSchedule();
			else {
				const workspace = scheduling.workspaceId;
				const forecast = await createForecast(forecastRequest(fields));
				if (!closed && workspace === scheduling.workspaceId) await onSubmitted(forecast);
			}
		} catch (err) {
			submitError = failureMessage(err);
		} finally {
			submitting = false;
		}
	}
</script>

<div class="form">
	<div class="toggle-bar">
		{#if scheduling.enabled}
			<SegmentedTabs
				options={MODE_OPTIONS}
				value={mode}
				onSelect={(value) => (mode = value as Mode)}
				ariaLabel="Forecast run mode"
			/>
		{/if}
		{#if forecastModels.length > 0}
			<SegmentedTabs
				options={BASIS_OPTIONS}
				value={basis}
				onSelect={(value) => (basis = value as ForecastBasisKind)}
				ariaLabel="What to forecast with"
			/>
		{/if}
	</div>

	<p class="muted">{targetNote}</p>
	{#if scheduling.localForecastUnsupported}
		<p class="resource-warning" role="status">{LOCAL_FORECAST_WARNING}</p>
	{/if}

	{#if schedulingMode}
		<label class="field">
			<span>Schedule name <span class="optional">(optional)</span></span>
			<input
				type="text"
				bind:value={scheduleName}
				placeholder={blend?.name || 'e.g. Monday rainfall outlook'}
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
		<p class="muted">Weather data used to start each forecast.</p>
	</label>

	{#if usesBlend && blend}
		<fieldset class="field" data-tour="forecast-models">
			<legend>Forecast models</legend>
			{#if unlinked.length > 0}
				<p class="muted">
					Every model in a blend needs a live forecast model before the blend can forecast. Not
					linked yet: {unlinked.join(', ')}. Choose one for each in its
					<a href="/data-sources" target="_blank" rel="noopener noreferrer">
						data source settings
					</a>.{#if onRefresh}
						<button type="button" class="inline-refresh" disabled={refreshing} onclick={refresh}>
							{refreshing ? 'Refreshing…' : 'Refresh models'}
						</button>
					{/if}
				</p>
			{/if}
			{#if schedulingMode && runnable.length > 0 && !unlinked.length}
				<p class="muted">
					Every scheduled run uses all blend members ({runnable
						.map((entry) => entry.model.display_name)
						.join(', ')}).
				</p>
			{:else if !schedulingMode && runnable.length > 0}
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
		<fieldset class="field" data-tour="forecast-models">
			<legend>Forecast models</legend>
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
				<p class="muted">Select at least one model.</p>
			{/if}
		</fieldset>

		<div class="field">
			<span>Area covered</span>
			<SegmentedTabs
				options={coverageOptions(area)}
				value={coverage}
				onSelect={(value) => (coverage = value as ForecastCoverage)}
				ariaLabel="Area the forecast covers"
			/>
			<p class="muted">{coverageNote(coverage, area)}</p>
		</div>
	{/if}

	<label class="field">
		<span>Season</span>
		<select
			value={typingYear ? 'other' : (seasonYear ?? '')}
			onchange={(event) => {
				const picked = event.currentTarget.value;
				typingYear = picked === 'other';
				if (typingYear) return;
				seasonYear = picked ? Number(picked) : undefined;
				seasonYearChanged();
			}}
		>
			<option value="">Current season</option>
			{#each seasonChoices as { year, label } (year)}
				<option value={year}>{label}</option>
			{/each}
			<option value="other">Another year…</option>
		</select>
		{#if typingYear}
			<input
				type="number"
				aria-label="Year the season starts"
				min={SEASON_YEARS.min}
				max={SEASON_YEARS.max}
				bind:value={seasonYear}
				onchange={seasonYearChanged}
			/>
		{/if}
		<p class="muted">
			{schedulingMode
				? 'Choose the season to schedule. For a past season, use Run once.'
				: (checkedSeason?.summary ?? 'Choose an earlier season to forecast it again.')}
		</p>
	</label>

	{#if !schedulingMode}
		<fieldset class="field">
			<legend>Issue dates</legend>
			<div class="date-range">
				<label class="field">
					<span>From</span>
					<input
						type="date"
						value={pickedFirstIssueDate || startsForInitData?.date || ''}
						min={checkedSeason?.first_issue_date}
						max={lastIssueDate || checkedSeason?.last_issue_date}
						oninput={(event) => (pickedFirstIssueDate = event.currentTarget.value)}
					/>
				</label>
				<label class="field">
					<span>To</span>
					<input
						type="date"
						bind:value={lastIssueDate}
						min={pickedFirstIssueDate || checkedSeason?.first_issue_date}
						max={checkedSeason?.last_issue_date}
					/>
				</label>
			</div>
			<p class="muted">
				{#if startsForInitData}
					{startsForInitData.model} has {initSourceName} data from
					{formatScheduleDay(startsForInitData.date)}, so the forecast starts there.
				{:else}
					Leave blank to cover the season so far.
				{/if}
			</p>
		</fieldset>
	{/if}

	{#if schedulingMode}
		<ScheduleCadenceFields
			bind:cadenceKind
			bind:cadenceWeekdays
			bind:leadDay
			bind:endDate={() => displayedDates.endDate, (endDate) => editDates({ endDate })}
			bind:noEndDate
			bind:startDate={() => displayedDates.startDate, (startDate) => editDates({ startDate })}
			startEditable
			locked={basis === 'blend'}
		/>

		{#if scheduleKey && !currentPreview}
			<p class="muted">Estimating forecast dates and GPU time…</p>
		{:else if preview && !valid}
			<p class="error" role="alert">
				No issue dates match this schedule. Change the dates or frequency.
			</p>
		{:else if preview}
			{@const estimate = preview.resource_estimate}
			<div class="preview">
				<div class="preview-summary">
					<strong>{preview.cadence_description}</strong>
					{#if preview.first_issue_date}<span>
							{#if preview.starts_immediately}
								On save, check for {formatScheduleDay(preview.first_issue_date)} data and run immediately
								if available.
							{:else}
								First issue: {formatScheduleDay(preview.first_issue_date)}
								{#if preview.first_due_at}
									at {preview.first_due_at.slice(11, 16)}&nbsp;UTC{/if}
							{/if}
						</span>{/if}
					{#if estimate.remaining_runs != null}<span>
							{estimate.remaining_runs}
							{estimate.remaining_runs === 1 ? 'planned run' : 'planned runs'}
						</span>{/if}
					<span>
						About {estimate.gpu_minutes_per_run.toFixed(0)} min per run ({estimate.gpu_hours_per_week.toFixed(
							1
						)} GPU hours per week)
					</span>
				</div>
				{#if preview.is_blend && preview.end_date && (preview.start_date !== displayedDates.startDate || preview.end_date !== displayedDates.endDate)}
					<p class="muted">
						The blend limits this schedule to {formatScheduleDay(preview.start_date)} through
						{formatScheduleDay(preview.end_date)}.
					</p>
				{/if}
				{#if estimate.warning}
					<div class="resource-warning" role="alert">{estimate.warning}</div>
				{/if}
			</div>
		{:else if currentPreview?.error}
			<p class="error" role="alert">
				{currentPreview.error}
				<button type="button" class="inline-refresh" onclick={() => (scheduleAnswer = null)}>
					Retry preview
				</button>
			</p>
		{/if}
	{:else if validOnce}
		{#if currentCheck && !currentCheck.can_run}
			<p class="error" role="alert">{currentCheck.reason}</p>
		{:else if summary}
			<div class="preview" aria-label="Before you run">
				<div class="preview-summary">
					<strong>{summary.issueDates} issue dates</strong>
					{#each summary.models as model (model.name)}
						<span>
							{model.name}: {model.ready ? 'already generated' : `${model.toGenerate} to generate`}
						</span>
					{/each}
					{#if summary.gpuMinutes > 0}<span>~{summary.gpuMinutes} GPU-min</span>{/if}
				</div>
			</div>
		{:else if current?.error}
			<p class="muted">{current.error}</p>
		{:else}
			<p class="muted">Checking the forecast…</p>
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
		min-width: 0;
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
		min-width: 0;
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
	.date-range {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-2) var(--space-3);
	}
	.date-range .field {
		flex: 1 1 12rem;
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
		flex-basis: 100%;
		color: var(--color-text);
	}
	.resource-warning {
		font-size: var(--text-size-label);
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
