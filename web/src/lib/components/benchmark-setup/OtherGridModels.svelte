<script lang="ts">
	import type { ModelConfig } from '#lib/api/jobs.js';
	import { formatDegrees } from '#lib/source-coverage.js';

	type GriddedModel = Pick<ModelConfig, 'display_name' | 'grid_step_deg'>;

	let { models, observationStep }: { models: GriddedModel[]; observationStep?: number | null } =
		$props();

	function label(model: GriddedModel): string {
		return model.grid_step_deg == null
			? model.display_name
			: `${model.display_name} (${formatDegrees(model.grid_step_deg)})`;
	}
</script>

{#if models.length}
	<p class="other-grid">
		<strong>Not offered on this grid:</strong>
		{models.map(label).join(', ')}.
		{#if observationStep != null}
			These observations are on a {formatDegrees(observationStep)} grid.
		{/if}
		To compare a model, regrid it to the observations' grid first.
		<a href="/guide/forecast-files#grids" target="_blank" rel="noopener noreferrer">
			How to regrid
		</a>
	</p>
{/if}

<style>
	.other-grid {
		margin: 0.6rem 0 0;
		color: var(--color-text-muted);
		font-size: 0.82rem;
		line-height: 1.45;
	}
</style>
