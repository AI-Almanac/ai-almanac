<!-- A colour-class legend: one swatch per class, each labelled by the amount it starts at. -->
<script lang="ts">
	import type { ColourBands } from '#lib/map-fields/colourBands.js';

	type Props = { bands: ColourBands; units: string };
	let { bands, units }: Props = $props();
</script>

<div class="band-legend">
	<div class="classes">
		{#each bands.colours as colour, k (k)}
			<div class="class">
				<span class="swatch" style:background={colour}></span>
				<span class="edge">{bands.edges[k]}{k === bands.edges.length - 1 ? '+' : ''}</span>
			</div>
		{/each}
	</div>
	<span class="units">{units}</span>
</div>

<style>
	.band-legend {
		display: flex;
		flex: 1 1 12rem;
		align-items: flex-end;
		flex-wrap: wrap;
		gap: 0.35rem;
		min-width: 0;
	}

	.classes {
		display: flex;
		flex: 1 1 12.6rem;
		min-width: 0;
	}

	.class {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		flex: 1 1 0;
		min-width: 0;
		gap: 0.1rem;
	}

	.swatch {
		align-self: stretch;
		height: 0.45rem;
	}

	.class:first-child .swatch {
		border-radius: 999px 0 0 999px;
	}

	.class:last-child .swatch {
		border-radius: 0 999px 999px 0;
	}

	.edge,
	.units {
		font-size: 0.62rem;
		font-variant-numeric: tabular-nums;
		line-height: 1;
	}

	.units {
		margin-left: auto;
		opacity: 0.75;
	}
</style>
