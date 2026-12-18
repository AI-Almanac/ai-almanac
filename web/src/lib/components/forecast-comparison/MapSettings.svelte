<script lang="ts">
	import type { RegionBoundaryResponse } from '#lib/api/regions.js';
	import { overlay } from '#lib/workspace/overlay.js';
	import type { BoundaryLevel } from '../metric-map/types';

	type Props = {
		region?: string | null;
		area?: RegionBoundaryResponse | null;
		level: BoundaryLevel;
		borders: boolean;
		labels: boolean;
	};
	let {
		region,
		area,
		level = $bindable(),
		borders = $bindable(),
		labels = $bindable()
	}: Props = $props();
	let open = $state(false);
	let opener = $state<HTMLButtonElement>();
</script>

<button
	type="button"
	class="trigger"
	aria-label="Map layers"
	aria-haspopup="dialog"
	aria-expanded={open}
	title="Map layers"
	bind:this={opener}
	onclick={() => (open = !open)}
>
	<svg
		viewBox="0 0 24 24"
		width="1.2em"
		height="1.2em"
		fill="none"
		stroke="currentColor"
		stroke-width="1.9"
		aria-hidden="true"
	>
		<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5" />
	</svg>
	<span>Map layers</span>
</button>
{#if open}
	<div
		class="settings"
		role="dialog"
		aria-label="Map layers"
		use:overlay={{ opener, onClose: () => (open = false), closeOnOutsideClick: true }}
	>
		<label><input type="checkbox" bind:checked={labels} />Place names</label>
		{#if region}
			<label><input type="checkbox" bind:checked={borders} />Administrative boundaries</label>
			<select aria-label="Administrative level" bind:value={level}>
				<option value="adm1">States and provinces</option>
				<option value="adm2">Districts</option>
			</select>
			{#if area === undefined}<small role="status">Loading boundaries…</small>
			{:else if area === null}<small role="status">
					Boundaries unavailable for this area.
				</small>{/if}
		{/if}
		<small>
			Natural Earth {#if area && (labels || borders)}
				· geoBoundaries<br />{area.metadata.boundarySource}
				{area.metadata.boundaryLicense ?? ''}{/if}
		</small>
	</div>
{/if}

<style>
	.trigger,
	label,
	.settings {
		display: flex;
		align-items: center;
		gap: 0.36rem;
	}
	.trigger {
		margin-left: auto;
		color: var(--color-text);
		padding: 0.32rem 0.5rem;
		font: inherit;
		font-weight: 600;
		cursor: pointer;
		border-radius: 0.35rem;
	}
	.trigger:is(:hover, [aria-expanded='true']) {
		background: var(--color-accent-soft);
		color: var(--color-accent-hover);
	}
	.settings {
		position: absolute;
		top: 100%;
		right: 0.5rem;
		flex-direction: column;
		align-items: stretch;
		padding: 0.8rem;
		gap: 0.55rem;
		width: min(16rem, 95%);
		border: 0.0625rem solid var(--color-border);
		border-radius: 0.45rem;
		background: var(--color-surface);
		box-shadow: var(--shadow-soft);
	}
	label,
	select,
	input {
		cursor: pointer;
	}
	select {
		padding: 0.28rem;
		background: var(--color-surface);
		border: 0.0625rem solid var(--color-border);
		border-radius: 0.34rem;
	}
	input {
		accent-color: var(--color-accent);
	}
	small {
		font-size: 0.67rem;
		color: var(--color-text-muted);
		line-height: 1.4;
	}
	@container comparison (max-width:44rem) {
		.trigger span {
			display: none;
		}
	}
</style>
