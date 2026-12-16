<script lang="ts">
	import type { Snippet } from 'svelte';

	// Shared floating tooltip shell for the map surfaces: fixed dark-glass chrome
	// positioned at the cursor, with a standard coordinate header. Each map fills
	// the body via the children snippet, so the shell stays the single source of
	// truth for tooltip look-and-feel.
	type Props = {
		x: number;
		y: number;
		mapWidth: number;
		coords?: string;
		children?: Snippet;
	};
	let { x, y, mapWidth, coords, children }: Props = $props();
	let width = $state(0);
	let height = $state(0);
	const gap = 16;
	const left = $derived(x + gap + width <= mapWidth ? x + gap : x - gap - width);
</script>

<div
	class="map-tooltip"
	role="tooltip"
	bind:offsetWidth={width}
	bind:offsetHeight={height}
	style:left="{Math.max(0, left)}px"
	style:top="clamp(0%, {y}px, 100% - {height}px)"
>
	{#if coords}<span class="tt-coords">{coords}</span>{/if}
	{#if children}{@render children()}{/if}
</div>

<style>
	.map-tooltip {
		position: absolute;
		width: max-content;
		z-index: 10;
		pointer-events: none;
		border: 1px solid rgba(31, 43, 52, 0.14);
		border-radius: 0.4rem;
		background: rgba(255, 255, 255, 0.95);
		backdrop-filter: blur(6px);
		padding: 0.35rem 0.6rem;
		display: flex;
		flex-direction: column;
		gap: 0.2rem;
		white-space: nowrap;
		color: #1f2b34;
		box-shadow: 0 2px 8px rgba(3, 14, 25, 0.18);
	}

	.tt-coords {
		font-size: 0.72rem;
		font-weight: 700;
		color: #627174;
		letter-spacing: 0.02em;
	}
</style>
