<script lang="ts">
	import InfoTip from '#lib/components/InfoTip.svelte';
	import OnsetRuleEditor from './OnsetRuleEditor.svelte';
	import PerModelConfig from './PerModelConfig.svelte';
	import OtherGridModels from './OtherGridModels.svelte';
	import AddSourceDialog from './AddSourceDialog.svelte';
	import { account } from '#lib/account.svelte.js';
	import { VERIFICATION_PRESETS, type VerificationPresetId } from '#lib/onset-rules.js';
	import { regionName } from '#lib/places.js';
	import type { BenchmarkSetupForm } from './setup-form.svelte';

	interface Props {
		open: boolean;
		form: BenchmarkSetupForm;
		onClose: () => void;
		focusSection?: 'plan' | 'models' | null;
	}

	const { open, form, onClose, focusSection = null }: Props = $props();

	let panelBody = $state<HTMLElement | null>(null);
	let addingSource = $state<'model' | 'obs' | null>(null);
	$effect(() => {
		if (open) void form.ensureOnsetRules();
	});
	$effect(() => {
		if (!open || !focusSection) return;
		panelBody
			?.querySelector(`[data-section="${focusSection}"]`)
			?.scrollIntoView({ block: 'start' });
	});

	const activePreset = $derived(
		VERIFICATION_PRESETS.find((preset) => preset.id === form.verificationPreset) ?? null
	);

	function handleScheduleChange(value: string) {
		if (value === 'custom') return;
		form.applyVerificationPreset(value as Exclude<VerificationPresetId, 'custom'>);
	}

	function isSelected(modelId: string) {
		return form.selectedModelIds.includes(modelId);
	}

	function closeOnEscape(event: KeyboardEvent) {
		if (open && event.key === 'Escape' && !addingSource) onClose();
	}

	function defaultValue(value: string | number | null | undefined, fallback = 'None') {
		if (value === null || value === undefined || value === '') return fallback;
		return String(value);
	}
</script>

<svelte:window onkeydown={closeOnEscape} />

{#if open}
	<div class="panel-layer" role="presentation">
		<button class="scrim" type="button" aria-label="Close benchmark settings" onclick={onClose}
		></button>
		<div class="config-panel" aria-modal="true" role="dialog" aria-labelledby="advanced-title">
			<header class="panel-header">
				<div>
					<p class="eyebrow">Benchmark setup</p>
					<h2 id="advanced-title">Benchmark settings</h2>
					<p class="panel-subtitle">
						{form.selectedRegion?.display_name ?? 'No region'} · {form.selectedDataset?.name ??
							'No ground truth'}
					</p>
				</div>
				<button
					class="icon-button"
					type="button"
					aria-label="Close benchmark settings"
					onclick={onClose}
				>
					×
				</button>
			</header>

			<div class="panel-body" bind:this={panelBody}>
				<div class="settings-form">
					<section
						class="form-section plan-section"
						aria-label="Core benchmark settings"
						data-section="plan"
						data-tour="config-plan"
					>
						<div class="section-kicker">1</div>
						<div class="section-content">
							<div class="section-heading">
								<div>
									<h3>
										What to score against <span class="section-badge required">Required</span>
									</h3>
									<p>
										Models are scored on how well they predicted the onset dates observed in this
										record, over this coverage, at these lead times.
									</p>
									{#if account.canManageData}
										<button type="button" class="add-source" onclick={() => (addingSource = 'obs')}>
											Add observations
										</button>
									{/if}
								</div>
							</div>

							<div class="settings-columns basic-settings">
								<fieldset>
									<legend>Benchmark inputs</legend>
									<label>
										<span>Ground truth</span>
										<select
											value={form.selectedDatasetId}
											disabled={!form.dataLoaded || form.datasets.length === 0}
											onchange={(e) => form.setDatasetId((e.target as HTMLSelectElement).value)}
										>
											{#if form.datasets.length === 0}
												<option value="">
													{form.dataLoaded
														? 'No observation datasets available'
														: 'Loading datasets...'}
												</option>
											{:else}
												<option value="">Choose an observation dataset</option>
												{#each form.datasets as dataset}
													<option value={dataset.id}>
														{dataset.name}{#if regionName(form.regions, dataset.region)}
															· {regionName(form.regions, dataset.region)}{/if}
													</option>
												{/each}
											{/if}
										</select>
										<small>
											Observation data may cover a broader area; the benchmark clips it to the
											selected coverage.
										</small>
									</label>

									<label>
										<span>Benchmark coverage</span>
										<select
											value={form.selectedRegionId}
											disabled={!form.selectedDatasetId}
											onchange={(e) => form.setRegionId((e.target as HTMLSelectElement).value)}
										>
											<option value="">
												{form.selectedDatasetId
													? 'Wherever the data is'
													: 'Select ground truth first'}
											</option>
											{#each form.regions as region}
												<option value={region.id}>{region.display_name}</option>
											{/each}
										</select>
										<small>
											Defaults from the selected dataset. Change it when the observations cover more
											than one region.
										</small>
									</label>

									<label>
										<span class="label-with-help">
											Verification schedule
											<InfoTip
												text="Sets the forecast horizon, scoring windows, tolerances, and lead-time bins."
											/>
										</span>
										<select
											value={form.verificationPreset}
											onchange={(e) => handleScheduleChange((e.target as HTMLSelectElement).value)}
										>
											{#each VERIFICATION_PRESETS as preset (preset.id)}
												<option value={preset.id}>{preset.label}</option>
											{/each}
											{#if form.verificationPreset === 'custom'}
												<option value="custom">
													Custom ({form.forecastWindowDays
														? `Days 1–${form.forecastWindowDays}`
														: 'custom windows'})
												</option>
											{/if}
										</select>
										<small>
											{activePreset
												? activePreset.summary
												: 'Custom verification windows or bins configured for this run.'}
										</small>
									</label>
								</fieldset>
							</div>
						</div>
					</section>

					<section
						class="form-section"
						aria-label="Model selection"
						data-section="models"
						data-tour="config-models"
					>
						<div class="section-kicker">2</div>
						<div class="section-content">
							<div class="section-heading">
								<div>
									<h3>Which models to test <span class="section-badge required">Required</span></h3>
									<p>Only models with data where the chosen observations have it appear here.</p>
									{#if account.canManageData}
										<button
											type="button"
											class="add-source"
											onclick={() => (addingSource = 'model')}
										>
											Add your model
										</button>
									{/if}
								</div>
								<strong>{form.selectedModelIds.length} selected</strong>
							</div>

							{#if !form.selectedDatasetId}
								<p class="empty">Select ground truth to see available models.</p>
							{:else}
								{#if form.availableModels.length === 0}
									<p class="empty">
										No models have data where the selected ground truth does, on the same grid.
									</p>
								{:else}
									<div class="model-table">
										<div class="model-row header" aria-hidden="true">
											<span>Use</span>
											<span>Model</span>
											<span>Type</span>
											<span>Coverage</span>
										</div>
										{#each form.availableModels as model}
											<label class="model-row" class:selected={isSelected(model.id)}>
												<span>
													<input
														type="checkbox"
														checked={isSelected(model.id)}
														onchange={() => form.toggleModel(model.id)}
													/>
												</span>
												<span>
													<strong>{model.display_name}</strong>
													{#if model.forecast_model_id}
														<span
															class="forecast-badge"
															title="This model can also generate live forecasts."
														>
															Live forecast
														</span>
													{/if}
													{#if model.probabilistic}
														<small>Ensemble forecast</small>
													{/if}
												</span>
												<span>{model.model_type}</span>
												<span>{model.start_date.slice(0, 7)} to {model.end_date.slice(0, 7)}</span>
											</label>
										{/each}
									</div>
								{/if}
								<OtherGridModels
									models={form.otherGridModels}
									observationStep={form.selectedDataset?.grid_step_deg}
								/>
								{#if form.availableModels.length}
									<p class="forecast-legend">
										<span class="forecast-badge">Live forecast</span> models can be extended into the
										current season. Any model can be blended and benchmarked — those without the badge
										cover past seasons only.
									</p>
								{/if}
							{/if}
						</div>
					</section>

					<section
						class="form-section"
						aria-label="Per-model benchmark settings"
						data-tour="config-windows"
					>
						<div class="section-kicker">3</div>
						<div class="section-content">
							<details class="section-details">
								<summary>
									<div class="section-heading">
										<div>
											<h3>
												Which years count <span class="section-badge">
													{form.yearsCustomised ? 'Customised' : 'Defaults applied'}
												</span>
											</h3>
											<p>
												More evaluation years give more trustworthy scores — but years that overlap
												a model's training look better than they should, and pre-satellite years
												(before 1979) look worse. Defaults use each model's full available range.
											</p>
										</div>
										<strong>
											{form.selectedModels.length} model{form.selectedModels.length === 1
												? ''
												: 's'}
											<span class="chevron" aria-hidden="true"></span>
										</strong>
									</div>
								</summary>

								<div class="details-body">
									{#if form.selectedModels.length === 0}
										<p class="empty">
											Select at least one model before editing model-specific settings.
										</p>
									{:else}
										<div class="model-config-list">
											{#each form.selectedModelIds as modelId}
												<PerModelConfig
													{modelId}
													cfg={form.availableModels.find((model) => model.id === modelId)}
													getOverride={form.getOverride}
													setOverride={form.setOverride}
													guardrails={form.guardrails}
												/>
											{/each}
										</div>
									{/if}
								</div>
							</details>
						</div>
					</section>

					<section
						class="form-section"
						aria-label="Shared benchmark settings"
						data-tour="config-shared"
					>
						<div class="section-kicker">4</div>
						<div class="section-content">
							<details class="section-details">
								<summary>
									<div class="section-heading">
										<div>
											<h3>
												How onset is detected <span class="section-badge">
													{form.onsetCustomised ? 'Customised' : 'Defaults applied'}
												</span>
											</h3>
											<p>
												These define what counts as a monsoon onset and the baseline skill is
												measured against. The defaults follow the standard wet-spell definition —
												most benchmarks should keep them.
											</p>
										</div>
										<strong>Optional <span class="chevron" aria-hidden="true"></span></strong>
									</div>
								</summary>

								<div class="details-body settings-columns">
									<OnsetRuleEditor {form} />

									<fieldset>
										<legend>Masks and baseline</legend>
										<label>
											<span class="label-with-help">
												Area mask file
												<InfoTip
													text="Optional NetCDF mask limiting which grid cells contribute to benchmark metrics."
												/>
											</span>
											<input
												placeholder={defaultValue(form.parameterDefaults?.nc_mask, 'No mask')}
												value={form.sharedAdvancedParams.nc_mask ?? ''}
												oninput={(e) =>
													form.setSharedParam('nc_mask', (e.target as HTMLInputElement).value)}
											/>
											<small>
												Default: {defaultValue(form.parameterDefaults?.nc_mask, 'No mask')}
											</small>
										</label>
										<label>
											<span class="label-with-help">
												Baseline forecast
												<InfoTip
													text="Reference forecast used for skill comparisons. Climatology is the standard baseline, or choose another compatible model."
												/>
											</span>
											<select
												value={String(form.sharedAdvancedParams.ref_model_source_id ?? '')}
												onchange={(e) =>
													form.setReferenceModelSourceId((e.target as HTMLSelectElement).value)}
											>
												<option value="">Climatology (default)</option>
												{#each form.availableModels as model (model.id)}
													<option value={model.id}>{model.display_name}</option>
												{/each}
											</select>
											<small>
												Default: Climatology. Compatible models on the same grid appear here once
												ground truth is selected.
											</small>
										</label>
									</fieldset>
								</div>
							</details>
						</div>
					</section>
				</div>
			</div>

			<footer class="panel-footer">
				<button class="secondary-button" type="button" onclick={onClose}>Done</button>
			</footer>
		</div>
	</div>
{/if}

{#if addingSource}
	<AddSourceDialog
		kind={addingSource}
		regions={form.regions}
		onClose={() => (addingSource = null)}
		onAdded={(source) =>
			source.kind === 'obs' ? form.observationsAdded(source.id) : form.modelAdded(source.id)}
	/>
{/if}

<style>
	.panel-layer {
		position: fixed;
		inset: 0;
		z-index: 60;
		display: flex;
		justify-content: flex-end;
	}

	.scrim {
		position: absolute;
		inset: 0;
		border: 0;
		background: rgba(30, 27, 23, 0.34);
		cursor: pointer;
	}

	.config-panel {
		position: relative;
		display: flex;
		flex-direction: column;
		width: min(86vw, 74rem);
		height: 100%;
		background: var(--color-surface-raised);
		border-left: 1px solid var(--color-border);
		box-shadow: -1rem 0 3rem rgba(30, 27, 23, 0.18);
	}

	.panel-header {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 1rem;
		padding: clamp(1rem, 2vw, 1.5rem);
		border-bottom: 1px solid var(--color-border-subtle);
	}

	.eyebrow {
		margin: 0 0 0.35rem;
		color: var(--color-accent);
		font-size: 0.72rem;
		font-weight: 800;
		letter-spacing: 0.04em;
		text-transform: uppercase;
	}

	h2,
	h3,
	p {
		margin: 0;
	}

	h2 {
		font-family: var(--font-display);
		font-size: clamp(1.5rem, 3vw, 2.2rem);
		line-height: 1.05;
		color: var(--color-text);
	}

	.panel-subtitle,
	.section-heading p,
	.empty {
		margin-top: 0.35rem;
		color: var(--color-text-muted);
	}

	.forecast-badge {
		font-size: 0.62rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		padding: 0.05rem 0.35rem;
		border-radius: 0.2rem;
		background: rgba(52, 211, 153, 0.15);
		color: var(--color-status-complete);
		white-space: nowrap;
	}

	.forecast-legend {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.4rem;
		margin-top: 0.5rem;
		font-size: 0.8rem;
		color: var(--color-text-muted);
	}

	.icon-button {
		width: 2.25rem;
		height: 2.25rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-bg);
		color: var(--color-text);
		font-size: 1.5rem;
		line-height: 1;
		cursor: pointer;
	}

	.panel-body {
		flex: 1;
		min-height: 0;
		overflow: auto;
		padding: clamp(1rem, 2vw, 1.5rem);
	}

	.settings-form {
		display: flex;
		flex-direction: column;
		gap: 1.25rem;
		max-width: 72rem;
	}

	.form-section {
		display: grid;
		grid-template-columns: 2.25rem minmax(0, 1fr);
		gap: 0.9rem;
		align-items: start;
	}

	.section-kicker {
		display: grid;
		place-items: center;
		width: 2rem;
		height: 2rem;
		border: 1px solid var(--color-accent-border);
		border-radius: 999px;
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-size: 0.75rem;
		font-weight: 900;
	}

	.section-content {
		display: flex;
		flex-direction: column;
		gap: 0.9rem;
		min-width: 0;
	}

	.section-heading {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 1rem;
	}

	.add-source {
		margin-top: 0.5rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: transparent;
		padding: 0.35rem 0.7rem;
		color: var(--color-text);
		font: inherit;
		font-size: 0.85rem;
		font-weight: 600;
		cursor: pointer;
	}

	.add-source:hover {
		border-color: var(--color-accent);
	}

	.section-heading h3 {
		font-size: 1rem;
		font-weight: 850;
		color: var(--color-text);
	}

	.section-heading strong {
		color: var(--color-text-muted);
		white-space: nowrap;
	}

	.section-badge {
		margin-left: 0.4rem;
		vertical-align: middle;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-bg);
		color: var(--color-text-muted);
		padding: 0.12rem 0.5rem;
		font-size: 0.66rem;
		font-weight: 750;
		letter-spacing: 0.04em;
		text-transform: uppercase;
		white-space: nowrap;
	}

	.section-badge.required {
		border-color: var(--color-accent-border);
		background: var(--color-accent-light);
		color: var(--color-accent);
	}

	.section-details summary {
		cursor: pointer;
		list-style: none;
	}

	.section-details summary::-webkit-details-marker {
		display: none;
	}

	.section-details summary:hover h3 {
		color: var(--color-accent);
	}

	.chevron::after {
		content: '▸';
	}

	.section-details[open] .chevron::after {
		content: '▾';
	}

	.details-body {
		margin-top: 0.9rem;
	}

	.model-table {
		display: flex;
		flex-direction: column;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.5rem;
		overflow: hidden;
	}

	.model-row {
		display: grid;
		grid-template-columns: minmax(2.5rem, 0.2fr) minmax(12rem, 1.5fr) minmax(7rem, 0.6fr) minmax(
				11rem,
				0.8fr
			);
		gap: 0.75rem;
		align-items: center;
		padding: 0.7rem 0.85rem;
		border-bottom: 1px solid var(--color-border-subtle);
		color: var(--color-text-muted);
	}

	.model-row:last-child {
		border-bottom: 0;
	}

	.model-row.header {
		background: var(--color-surface);
		font-size: 0.72rem;
		font-weight: 850;
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}

	label.model-row {
		cursor: pointer;
	}

	.model-row.selected {
		background: var(--color-accent-light);
	}

	.model-row strong {
		display: block;
		color: var(--color-text);
	}

	.model-row small {
		display: block;
		margin-top: 0.1rem;
		color: var(--color-accent);
		font-weight: 750;
	}

	.settings-columns {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr));
		gap: 1rem;
		align-items: start;
	}

	.plan-section .settings-columns {
		grid-template-columns: minmax(min(100%, 22rem), 42rem);
	}

	fieldset {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		margin: 0;
		padding: 1rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.5rem;
	}

	legend {
		padding: 0 0.3rem;
		color: var(--color-accent);
		font-size: 0.72rem;
		font-weight: 850;
		letter-spacing: 0.04em;
		text-transform: uppercase;
	}

	label {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
		color: var(--color-text-muted);
		font-size: 0.82rem;
		font-weight: 750;
	}

	label small {
		color: var(--color-text-dim);
		font-size: 0.72rem;
		font-weight: 650;
	}

	.label-with-help {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
	}

	input:not([type]),
	select {
		width: 100%;
		box-sizing: border-box;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-bg);
		color: var(--color-text);
		padding: 0.55rem 0.6rem;
		font: inherit;
	}

	input:focus {
		outline: none;
		border-color: var(--color-accent);
		box-shadow: 0 0 0 3px var(--color-accent-light);
	}

	select:focus {
		outline: none;
		border-color: var(--color-accent);
		box-shadow: 0 0 0 3px var(--color-accent-light);
	}

	.model-config-list {
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.5rem;
		overflow: visible;
	}

	.panel-footer {
		display: flex;
		justify-content: flex-end;
		padding: 0.9rem clamp(1rem, 2vw, 1.5rem);
		border-top: 1px solid var(--color-border-subtle);
		background: var(--color-surface);
	}

	.secondary-button {
		border: 1px solid var(--color-border);
		border-radius: 0.45rem;
		background: var(--color-bg);
		color: var(--color-text);
		padding: 0.65rem 1rem;
		font: inherit;
		font-weight: 850;
		cursor: pointer;
	}

	@media (max-width: 44rem) {
		.config-panel {
			width: 100%;
		}

		.form-section {
			grid-template-columns: 1fr;
		}

		.section-kicker {
			display: none;
		}

		.model-row,
		.model-row.header {
			grid-template-columns: minmax(2.5rem, 0.2fr) minmax(0, 1fr);
		}

		.model-row > span:nth-child(3),
		.model-row > span:nth-child(4) {
			display: none;
		}
	}
</style>
