<script lang="ts">
	import type { ForecastModel, InitSource } from '#lib/api/index.js';
	import type { FocusAreaValue } from '#lib/api/jobs.js';
	import SegmentedTabs from '#lib/components/SegmentedTabs.svelte';
	import { toggled } from '#lib/places.js';
	import {
		coverageNote,
		coverageOptions,
		sharedInitSources,
		type ForecastCoverage
	} from './forecast-form';
	import type { RegisteredModel } from './schedule-helpers';

	interface Props {
		modelIds: string[];
		initSource: string;
		/** Null while the schedule keeps each model archive's own area. */
		coverage: ForecastCoverage | null;
		forecastModels: ForecastModel[];
		/** The schedule's models that are registered archives rather than live models. */
		registeredModels?: RegisteredModel[];
		initSources: InitSource[];
		/** The study area the schedule covers, else the workspace's; none offers only the world. */
		area: FocusAreaValue | null;
		/** A blend schedule runs its blend's models over the blend's area. */
		isBlend: boolean;
		blendIds?: string[];
	}

	let {
		modelIds = $bindable(),
		initSource = $bindable(),
		coverage = $bindable(),
		forecastModels,
		registeredModels = [],
		initSources,
		area,
		blendIds = [],
		isBlend
	}: Props = $props();

	const chosenModels = $derived(
		forecastModels.filter(
			(model) =>
				(isBlend ? blendIds : modelIds).includes(model.id) ||
				registeredModels.some((entry) => modelIds.includes(entry.id) && entry.modelId === model.id)
		)
	);
	const usableInitSources = $derived(sharedInitSources(chosenModels, initSources));

	// Some models can't start from every source (AIFS needs IFS), so the pick
	// moves to one every chosen model can use, as it does when creating a schedule.
	$effect(() => {
		const usable = usableInitSources.map((source) => source.id);
		if (usable.length > 0 && !usable.includes(initSource)) initSource = usable[0];
	});
</script>

<label class="field">
	<span>Initialization data source</span>
	<select bind:value={initSource}>
		{#each initSources as source (source.id)}
			<option value={source.id} disabled={!usableInitSources.includes(source)}>
				{source.display_name}
			</option>
		{/each}
	</select>
	<p class="muted">The conditions each later run starts from.</p>
</label>

{#if !isBlend}
	<fieldset class="field">
		<legend>Forecast models</legend>
		<div class="model-grid">
			{#each registeredModels as entry (entry.id)}
				<label class="checkbox">
					<input
						type="checkbox"
						checked={modelIds.includes(entry.id)}
						onchange={() => (modelIds = toggled(modelIds, entry.id))}
					/>
					<span>{entry.name}</span>
				</label>
			{/each}
			{#each forecastModels as model (model.id)}
				<label class="checkbox">
					<input
						type="checkbox"
						checked={modelIds.includes(model.id)}
						onchange={() => (modelIds = toggled(modelIds, model.id))}
					/>
					<span>{model.display_name}</span>
				</label>
			{/each}
		</div>
		{#if modelIds.length === 0}
			<p class="muted">Select at least one model.</p>
		{/if}
	</fieldset>

	<div class="field">
		<span>Area covered</span>
		<SegmentedTabs
			options={coverageOptions(area)}
			value={coverage ?? ''}
			onSelect={(value) => (coverage = value as ForecastCoverage)}
			ariaLabel="Area the forecast covers"
		/>
		<p class="muted">
			{coverage
				? coverageNote(coverage, area)
				: 'Covers each model archive’s own area. Choose an area to change it.'}
		</p>
	</div>
{/if}

<style>
	.field {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
	}
	.field > span,
	.field legend {
		font-size: var(--text-size-caption);
		font-weight: 700;
		color: var(--color-text);
	}
	.field select {
		padding: var(--space-1) var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-bg);
		color: var(--color-text);
		font: inherit;
		font-size: var(--text-size-label);
	}
	fieldset.field {
		margin: 0;
		padding: var(--space-2) var(--space-3);
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.45rem;
	}
	.model-grid {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-1) var(--space-4);
	}
	.checkbox {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		font-size: var(--text-size-label);
		color: var(--color-text);
	}
	.muted {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-label);
	}
</style>
