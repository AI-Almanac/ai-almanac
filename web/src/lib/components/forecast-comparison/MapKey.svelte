<script lang="ts">
	import { overlay } from '#lib/workspace/overlay.js';
	import type { Measure } from './diagnostics';

	type Props = {
		measure: Measure;
		rain: boolean;
		count: number;
		cutoff: number;
		units: string;
		anomaly: boolean;
		sampled: boolean;
	};
	let { measure, rain, count, cutoff, units, anomaly, sampled }: Props = $props();
	let open = $state(false);
	let opener = $state<HTMLButtonElement>();
	const forecasts = $derived(rain ? 'models' : 'blends');
	const title = $derived('How to read the ' + measure.toLowerCase() + ' map');
</script>

<button
	type="button"
	{title}
	aria-label={title}
	aria-haspopup="dialog"
	aria-expanded={open}
	bind:this={opener}
	onclick={() => (open = !open)}
>
	<svg
		width="1.3em"
		height="1.3em"
		viewBox="0 0 20 20"
		stroke="currentColor"
		fill="none"
		stroke-width="1.6"
		aria-hidden="true"
	>
		<circle cx="10" cy="10" r="8" />
		<path d="M10 9v5m0-9v2" />
	</svg>
	<strong>{measure}</strong>
	<span>
		{#if measure === 'Range'}
			{rain
				? 'Wettest model − driest model (mm).'
				: 'Higher onset chance − lower onset chance (percentage points).'}
		{:else if measure === 'Agreement'}
			How many {forecasts} reach the threshold?
		{:else}
			Lines enclose areas that reach the threshold.
		{/if}
	</span>
</button>
{#if open}
	<div
		role="dialog"
		aria-label={title}
		use:overlay={{ opener, onClose: () => (open = false), closeOnOutsideClick: true }}
	>
		<strong>{title}</strong>
		{#if measure === 'Range'}
			{#if rain}
				<p>
					At each location, subtract the driest model’s rainfall from the wettest for the selected
					period. A range of 0 mm means all {count} models show the same amount. The range is blank if
					any reading is missing or marked ≥ because the exact total is unknown.
				</p>
			{:else}
				<p>
					At each location, subtract the lower onset probability from the higher one for the
					selected period. If one blend gives 40% and the other 25%, the gap is 15 percentage points
					(pp).
				</p>
				<p>
					Climatology is excluded. {anomaly
						? 'Only the two blend maps show differences from climatology.'
						: 'Brighter areas show larger disagreements. Dark areas mean the blends give similar chances.'}
				</p>
			{/if}
		{:else if measure === 'Agreement'}
			<p>
				Each color shows how many of the {count}
				{forecasts} predict at least {cutoff}{units} for the selected period. Zero means all fall below
				the threshold. {rain ? '' : 'Climatology is excluded.'}
			</p>
		{:else}
			<p>
				Each line follows the edge of the area where that forecast reaches at least {cutoff}{units}.
				Select a name below to isolate its line. Select it again to see them all.
			</p>
			{#if !rain}<p>Climatology has its own line. The count includes only the blends.</p>{/if}
		{/if}
		{#if sampled}
			<p>
				Models use different grids. The map and its cell reading use the center of each cell on the
				finest grid. The side panel samples each model at your pin.
			</p>
		{/if}
	</div>
{/if}

<style>
	button {
		display: flex;
		align-items: center;
		gap: 0.27rem;
		color: var(--color-accent);
		font: inherit;
		padding: 0.22rem 0;
		cursor: pointer;
	}
	button:is(:hover, [aria-expanded='true']) strong {
		text-decoration: underline;
	}
	span {
		color: var(--color-text-muted);
		text-align: left;
		margin-left: 0.16rem;
	}
	div {
		position: absolute;
		bottom: 100%;
		left: 0.46rem;
		width: min(23rem, 96%);
		padding: 0.82rem;
		color: var(--color-text);
		background: var(--color-surface);
		font-size: 0.78rem;
		line-height: 1.4;
		border-radius: 0.45rem;
		border: 0.0625rem solid var(--color-border);
		box-shadow: var(--shadow-soft);
		z-index: 2;
	}
	p {
		margin-top: 0.38rem;
	}
	@container map-key (max-width:33rem) {
		span {
			display: none;
		}
	}
	@container map-key (max-width:18rem) {
		strong {
			display: none;
		}
		div strong {
			display: inline;
		}
		button {
			padding-inline: 0.18rem;
		}
	}
</style>
