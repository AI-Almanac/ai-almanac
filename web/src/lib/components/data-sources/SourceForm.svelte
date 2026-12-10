<script lang="ts">
	import { untrack } from 'svelte';
	import { failureMessage } from '$lib/api/core';
	import {
		validateDataSource,
		createDataSource,
		updateDataSource,
		type DataSource,
		type DataSourceCreate,
		type DataSourceValidation,
		type ForecastModel,
		type Region
	} from '$lib/api';
	import FilePicker from '$lib/FilePicker.svelte';
	import ValidationProblems from '$lib/components/ValidationProblems.svelte';
	import { describeDataExtent, missingYears } from '$lib/source-coverage';
	import { account } from '$lib/account.svelte';
	import { WEEKDAY_OPTIONS } from '$lib/components/forecast-setup/schedule-helpers';

	type Kind = 'obs' | 'model';

	interface Props {
		/** A saved source to edit; a new source is added when absent. */
		editing?: DataSource | null;
		/** Offer only this kind of source, e.g. model forecasts when adding a model to a benchmark. */
		kind?: Kind;
		regions: Region[];
		forecastModels: ForecastModel[];
		onSaved: (source: DataSource) => void;
		onCancel?: () => void;
		/** Shown above the form; leave out where the surrounding page already names it. */
		heading?: string;
		/** Whether the folder picker is open, so a surrounding dialog leaves Escape to it. */
		picking?: boolean;
	}

	let {
		editing = null,
		kind,
		regions,
		forecastModels,
		onSaved,
		onCancel,
		heading,
		picking = $bindable(false)
	}: Props = $props();

	// The page remounts the form for each source it edits, so the props are read once.
	const start = untrack(() => ({ editing, kind }));
	const editingId = start.editing?.id ?? null;
	const initialKind: Kind = start.editing?.kind ?? start.kind ?? 'obs';
	const defaultVariable = (k: Kind) => (k === 'obs' ? 'RAINFALL' : 'tp');
	const patternKey = (k: Kind) => (k === 'obs' ? 'obs_file_pattern' : 'file_pattern');
	const variableKey = (k: Kind) => (k === 'obs' ? 'obs_var' : 'model_var');

	let error = $state<string | null>(null);
	let formKind = $state<Kind>(initialKind);
	let formName = $state(start.editing?.name ?? '');
	let formPath = $state(start.editing?.path ?? '');
	let formRegion = $state(start.editing?.region ?? '');
	let formFilePattern = $state(String(start.editing?.metadata[patternKey(initialKind)] ?? '{}.nc'));
	let formVar = $state(
		String(start.editing?.metadata[variableKey(initialKind)] ?? defaultVariable(initialKind))
	);
	let formModelType = $state(String(start.editing?.metadata.model_type ?? 'AIWP'));
	let formInitDays = $state(String(start.editing?.metadata.init_days ?? ''));
	let formInitDaysSource = $state(String(start.editing?.metadata.init_days_source ?? ''));
	let formForecastModelId = $state(String(start.editing?.metadata.forecast_model_id ?? ''));
	let submitting = $state(false);
	let validationDraft = $state<DataSourceValidation | null>(null);
	let validatedSignature = $state('');

	function formMetadata(): Record<string, unknown> {
		if (formKind === 'obs') {
			return {
				...(formFilePattern && { obs_file_pattern: formFilePattern }),
				...(formVar && { obs_var: formVar })
			};
		}
		return {
			...(formVar && { model_var: formVar }),
			...(formModelType && { model_type: formModelType }),
			...(formFilePattern && { file_pattern: formFilePattern }),
			...(formInitDays && { init_days: formInitDays }),
			...(formInitDaysSource && { init_days_source: formInitDaysSource }),
			...(formForecastModelId && { forecast_model_id: formForecastModelId })
		};
	}

	function formBody(): DataSourceCreate {
		return {
			kind: formKind,
			name: formName.trim(),
			path: formPath.trim(),
			region: formRegion || null,
			metadata: formMetadata()
		};
	}

	function formSignature(): string {
		const body = formBody();
		const metadata = { ...body.metadata };
		delete metadata.init_days;
		delete metadata.init_days_source;
		delete metadata.forecast_model_id;
		return JSON.stringify({ ...body, metadata });
	}

	const validationIsCurrent = $derived(
		validationDraft !== null && validatedSignature === formSignature()
	);

	async function onSubmit(event: Event) {
		event.preventDefault();
		if (editingId) {
			await saveEdit();
			return;
		}
		await validateDraft();
	}

	async function validateDraft() {
		submitting = true;
		error = null;
		try {
			const draft = await validateDataSource(formBody());
			validationDraft = draft;
			formPath = draft.path;
			if (formKind === 'model') {
				formInitDays = String(draft.metadata.init_days ?? '');
				formInitDaysSource = String(draft.metadata.init_days_source ?? '');
			}
			validatedSignature = formSignature();
		} catch (e) {
			error = failureMessage(e);
		} finally {
			submitting = false;
		}
	}

	async function confirmAdd() {
		if (!validationDraft || !validationIsCurrent || validationDraft.status !== 'ready') return;
		submitting = true;
		error = null;
		try {
			const metadata = { ...validationDraft.metadata };
			if (formKind === 'model') {
				const inferredDays = String(validationDraft.metadata.init_days ?? '');
				metadata.init_days = formInitDays;
				if (formInitDaysSource === 'configured' || formInitDays !== inferredDays) {
					metadata.init_days_source = 'configured';
					delete metadata.init_time_coordinate;
					delete metadata.init_time_sample_count;
				}
				if (formForecastModelId) metadata.forecast_model_id = formForecastModelId;
				else delete metadata.forecast_model_id;
			}
			const created = await createDataSource({ ...formBody(), metadata });
			resetForm();
			onSaved(created);
		} catch (e) {
			error = failureMessage(e);
		} finally {
			submitting = false;
		}
	}

	async function saveEdit() {
		if (!editingId) return;
		submitting = true;
		error = null;
		try {
			const { kind: _kind, ...body } = formBody();
			onSaved(await updateDataSource(editingId, body));
		} catch (e) {
			error = failureMessage(e);
		} finally {
			submitting = false;
		}
	}

	function resetForm() {
		formKind = kind ?? 'obs';
		formName = '';
		formPath = '';
		formRegion = '';
		formFilePattern = '{}.nc';
		formVar = defaultVariable(formKind);
		formModelType = 'AIWP';
		formInitDays = '';
		formInitDaysSource = '';
		formForecastModelId = '';
		validationDraft = null;
		validatedSignature = '';
	}

	function onKindChange() {
		formVar = defaultVariable(formKind);
		formInitDays = '';
		formInitDaysSource = '';
		formForecastModelId = '';
		validationDraft = null;
	}

	function toggleInitializationDay(day: number, checked: boolean) {
		const days = new Set(
			formInitDays
				.split(',')
				.map((value) => Number(value.trim()))
				.filter((value) => Number.isInteger(value) && value >= 0 && value <= 6)
		);
		if (checked) days.add(day);
		else days.delete(day);
		formInitDays = [...days].sort((left, right) => left - right).join(',');
		formInitDaysSource = 'configured';
	}

	function initializationDaySelected(day: number): boolean {
		return formInitDays.split(',').some((value) => Number(value.trim()) === day);
	}

	// The archive's grid, once known, narrows the choices to models that run on
	// it; the server rejects any other link. A saved link always stays listed.
	const archiveGridStep = $derived(
		(editing
			? editing.metadata.grid_step_deg
			: validationIsCurrent
				? validationDraft?.metadata.grid_step_deg
				: undefined) as number | undefined
	);
	const linkableModels = $derived(
		forecastModels.filter(
			(model) =>
				model.id === formForecastModelId ||
				typeof archiveGridStep !== 'number' ||
				Math.abs(model.resolution_deg - archiveGridStep) < 1e-6
		)
	);
	const weekdayNames = WEEKDAY_OPTIONS.map((option) => option.label);
	const dataExtent = describeDataExtent;
</script>

{#if error}
	<div class="banner err">{error}</div>
{/if}

<section class="add">
	{#if heading}
		<h2>{heading}</h2>
	{/if}
	<form onsubmit={onSubmit}>
		<div class="row">
			{#if !kind}
				<label>
					<span>Kind</span>
					<select bind:value={formKind} disabled={editingId !== null} onchange={onKindChange}>
						<option value="obs">Observations</option>
						<option value="model">Model forecasts</option>
					</select>
				</label>
			{/if}
			<label class="grow">
				<span>Name</span>
				<input
					type="text"
					bind:value={formName}
					placeholder={formKind === 'obs' ? 'e.g. ERA5 Ethiopia' : 'e.g. FuXi Ethiopia 2018-2022'}
					required
				/>
			</label>
		</div>
		<div class="path-row">
			<label class="grow">
				<span>Folder, gs:// or s3:// URL</span>
				<input
					type="text"
					bind:value={formPath}
					placeholder="s3://my-bucket/forecasts/fuxi or /data/era5/ethiopia"
					required
				/>
			</label>
			{#if account.canBrowseFs}
				<button type="button" class="browse" onclick={() => (picking = true)}>Browse</button>
			{/if}
		</div>
		<div class="row">
			<label class="grow">
				<span>Region <em>(optional)</em></span>
				<select bind:value={formRegion}>
					<option value="">No region</option>
					{#if formRegion && !regions.some((region) => region.id === formRegion)}
						<option value={formRegion}>{formRegion} (no longer configured)</option>
					{/if}
					{#each regions as region}
						<option value={region.id}>{region.display_name}</option>
					{/each}
				</select>
				<small>
					Where this source has data is detected during validation, and decides what it can be
					scored with.
				</small>
			</label>
			<label class="grow">
				<span>File pattern</span>
				<input type="text" bind:value={formFilePattern} placeholder={`{}.nc`} />
			</label>
		</div>
		<div class="row">
			<label class="grow">
				<span>NetCDF variable</span>
				<input type="text" bind:value={formVar} placeholder="tp" required />
			</label>
			{#if formKind === 'model'}
				<label class="grow">
					<span>Model type</span>
					<select bind:value={formModelType}>
						<option value="AIWP">AIWP (AI weather prediction)</option>
						<option value="NWP">NWP (numerical)</option>
						<option value="climatology">Climatology</option>
					</select>
				</label>
				<label class="grow">
					<span>Live forecast model</span>
					<select bind:value={formForecastModelId}>
						<option value="">None (past seasons only)</option>
						{#each linkableModels as model (model.id)}
							<option value={model.id}>{model.display_name} · {model.resolution_deg}°</option>
						{/each}
					</select>
					<small
						>The model that produced this data. Blends trained on it can then run live forecasts.</small
					>
				</label>
				{#if editingId}
					<label class="grow">
						<span>Initialization days</span>
						<input
							type="text"
							bind:value={formInitDays}
							oninput={() => (formInitDaysSource = 'configured')}
							placeholder="e.g. 0,3 for Monday and Thursday"
							required
						/>
						<small>Use weekday numbers from 0 (Monday) through 6 (Sunday).</small>
					</label>
				{/if}
			{/if}
		</div>
		{#if !editingId && validationDraft && validationIsCurrent}
			<div class:invalid={validationDraft.status === 'invalid'} class="validation-review">
				<div class="review-heading">
					<div>
						<span class="review-kicker">
							{validationDraft.status === 'ready' ? 'Validation complete' : 'Validation failed'}
						</span>
						<strong>
							{validationDraft.status === 'ready'
								? 'Review before adding'
								: 'Update the source details and try again'}
						</strong>
					</div>
					<span class:warn={validationDraft.status === 'invalid'} class="tag">
						{validationDraft.status}
					</span>
				</div>

				{#if validationDraft.status === 'ready'}
					<div class="review-facts">
						<div>
							<span>Files</span>
							<strong>{formFilePattern}</strong>
						</div>
						<div>
							<span>Variable</span>
							<strong>{formVar}</strong>
						</div>
						{#if validationDraft.metadata.start_year && validationDraft.metadata.end_year}
							<div>
								<span>Detected years</span>
								<strong>
									{String(validationDraft.metadata.start_year)}–{String(
										validationDraft.metadata.end_year
									)}
								</strong>
							</div>
						{/if}
						{#if missingYears(validationDraft).length}
							<div class="wide">
								<span>Missing years</span>
								<strong class="gap-warning">
									No files for {missingYears(validationDraft).join(', ')}. The source can still be
									saved; those years will be unavailable.
								</strong>
							</div>
						{/if}
						{#if dataExtent(validationDraft.metadata)}
							<div class="wide">
								<span>Detected coverage</span>
								<strong>{dataExtent(validationDraft.metadata)}</strong>
							</div>
						{/if}
					</div>

					{#if formKind === 'model'}
						<fieldset class="weekday-fieldset">
							<legend>Forecast initialization days</legend>
							<p>
								Confirm the days this model initializes. Benchmarks will use this schedule by
								default.
							</p>
							<div class="weekday-options">
								{#each weekdayNames as weekday, day}
									<label class="weekday-option">
										<input
											type="checkbox"
											checked={initializationDaySelected(day)}
											onchange={(event) =>
												toggleInitializationDay(day, (event.target as HTMLInputElement).checked)}
										/>
										<span>{weekday.slice(0, 3)}</span>
									</label>
								{/each}
							</div>
							<small>
								{formInitDaysSource === 'inferred'
									? 'Inferred from the NetCDF initialization-time coordinate.'
									: 'Using your configured schedule.'}
							</small>
						</fieldset>
					{/if}
				{:else}
					<ValidationProblems problems={validationDraft.validation_problems} />
				{/if}
			</div>
		{/if}
		{#if !editingId && validationDraft && !validationIsCurrent}
			<p class="draft-stale">Source details changed. Validate again to refresh the review.</p>
		{/if}
		<div class="actions">
			{#if onCancel}
				<button type="button" class="secondary" onclick={onCancel}>Cancel</button>
			{/if}
			{#if !editingId && validationDraft?.status === 'ready' && validationIsCurrent}
				<button type="button" class="secondary" onclick={validateDraft} disabled={submitting}>
					Validate again
				</button>
				<button
					type="button"
					onclick={confirmAdd}
					disabled={submitting || (formKind === 'model' && !formInitDays)}
				>
					{submitting ? 'Adding…' : 'Add data source'}
				</button>
			{:else}
				<button type="submit" disabled={submitting || !formName.trim() || !formPath.trim()}>
					{submitting
						? editingId
							? 'Saving…'
							: 'Validating…'
						: editingId
							? 'Save and validate'
							: 'Validate directory'}
				</button>
			{/if}
		</div>
	</form>
</section>

<FilePicker
	bind:open={picking}
	mode="directory"
	initialPath={formPath}
	title="Choose data source directory"
	onclose={() => (picking = false)}
	onselect={(p) => (formPath = p)}
/>

<style>
	.banner.err {
		padding: 0.75rem 1rem;
		border-radius: 0.5rem;
		background: color-mix(in oklab, var(--color-danger, #c33) 12%, transparent);
		color: var(--color-danger, #c33);
		border: 1px solid color-mix(in oklab, var(--color-danger, #c33) 30%, transparent);
	}
	section {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}
	section h2 {
		margin: 0;
		font-size: 1.15rem;
	}
	.add form {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		padding: 1.25rem;
		border: 1px solid var(--color-border);
		border-radius: 0.7rem;
		background: var(--color-surface-raised);
	}
	.row {
		display: flex;
		gap: 1rem;
		flex-wrap: wrap;
	}
	.path-row {
		display: flex;
		gap: 0.6rem;
		align-items: flex-end;
		width: 100%;
	}
	.browse {
		background: transparent;
		color: var(--color-text);
		border-color: var(--color-border);
		font-weight: 500;
		padding: 0.5rem 0.85rem;
		flex-shrink: 0;
		align-self: flex-end;
		margin-bottom: 0;
	}
	label {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
		font-size: 0.9rem;
	}
	label.grow {
		flex: 1;
		min-width: 12rem;
	}
	label > span {
		color: var(--color-text-muted);
	}
	label small {
		color: var(--color-text-muted);
		line-height: 1.35;
	}
	label em {
		color: var(--color-danger, #c33);
		font-style: normal;
		font-size: 0.8rem;
	}
	input,
	select {
		padding: 0.5rem 0.65rem;
		border-radius: 0.45rem;
		border: 1px solid var(--color-border);
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
	}
	.actions {
		display: flex;
		justify-content: flex-end;
		gap: 0.65rem;
	}
	button {
		padding: 0.55rem 1.1rem;
		border-radius: 0.45rem;
		border: 1px solid var(--color-border);
		background: var(--color-text);
		color: var(--color-bg);
		font: inherit;
		font-weight: 600;
		cursor: pointer;
	}
	button:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
	.tag {
		font-size: 0.75rem;
		padding: 0.15rem 0.5rem;
		border-radius: 999px;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font-weight: 400;
	}
	.tag.warn {
		background: color-mix(in oklab, var(--color-danger, #c33) 18%, transparent);
		color: var(--color-danger, #c33);
	}
	.secondary {
		background: transparent;
		color: var(--color-text);
	}
	.validation-review {
		display: flex;
		flex-direction: column;
		gap: 1rem;
		padding: 1rem;
		border: 1px solid color-mix(in oklab, var(--color-accent) 35%, var(--color-border));
		border-radius: 0.55rem;
		background: color-mix(in oklab, var(--color-accent) 4%, var(--color-surface));
	}
	.validation-review.invalid {
		border-color: color-mix(in oklab, var(--color-danger, #c33) 35%, var(--color-border));
		background: color-mix(in oklab, var(--color-danger, #c33) 4%, var(--color-surface));
	}
	.review-heading {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 1rem;
	}
	.review-heading > div {
		display: flex;
		flex-direction: column;
		gap: 0.2rem;
	}
	.review-kicker {
		color: var(--color-accent);
		font-size: 0.72rem;
		font-weight: 700;
		letter-spacing: 0.08em;
		text-transform: uppercase;
	}
	.review-facts {
		display: flex;
		flex-wrap: wrap;
		gap: 1rem 2rem;
	}
	.review-facts > div {
		display: flex;
		flex-direction: column;
		gap: 0.2rem;
		min-width: 10rem;
	}
	.review-facts .wide {
		flex: 1 1 100%;
	}
	.review-facts span {
		color: var(--color-text-muted);
		font-size: 0.78rem;
	}
	.review-facts strong {
		font-size: 0.9rem;
		font-weight: 600;
	}
	.weekday-fieldset {
		display: flex;
		flex-direction: column;
		gap: 0.7rem;
		margin: 0;
		padding: 0.9rem;
		border: 1px solid var(--color-border);
		border-radius: 0.5rem;
	}
	.weekday-fieldset legend {
		padding: 0 0.35rem;
		font-size: 0.9rem;
		font-weight: 600;
	}
	.weekday-fieldset p,
	.weekday-fieldset small {
		margin: 0;
		color: var(--color-text-muted);
		line-height: 1.4;
	}
	.weekday-options {
		display: flex;
		flex-wrap: wrap;
		gap: 0.45rem;
	}
	.weekday-option {
		display: flex;
		flex-direction: row;
		align-items: center;
		gap: 0.35rem;
		padding: 0.4rem 0.55rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-surface-raised);
		cursor: pointer;
	}
	.weekday-option:has(input:checked) {
		border-color: var(--color-accent);
		background: color-mix(in oklab, var(--color-accent) 9%, var(--color-surface-raised));
	}
	.weekday-option input {
		margin: 0;
	}
	.draft-stale {
		margin: 0;
		color: var(--color-text-muted);
		font-size: 0.85rem;
	}
	.gap-warning {
		color: var(--color-status-running);
	}
</style>
