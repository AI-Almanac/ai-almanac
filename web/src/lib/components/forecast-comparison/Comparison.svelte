<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import { formatLatLon } from '#lib/geo/coordinates.js';
	import type { Plane } from './fields';
	import MapPlane from './MapPlane.svelte';
	import { LinkedMaps } from './linkedMaps';
	import { gridLayout, stackPerspective, type Place, type Viewport } from './viewport';

	type Props = {
		planes: Plane[];
		home: Viewport | null;
		title: string;
		close: () => void;
		choices: Snippet;
		legend: Snippet;
		message: string;
	};
	let { planes, home, title, close, choices, legend, message }: Props = $props();
	const rem =
		typeof document === 'undefined'
			? 16
			: parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
	let stack = $state(true);
	let pinMode = $state<'free' | 'placing' | 'pinned'>('free');
	const pinned = $derived(pinMode === 'pinned');
	const placing = $derived(pinMode === 'placing');
	let cursor = $state<Place>();
	let center = $state.raw<Place>();
	let zoom = $state(1);
	let width = $state(0);
	let height = $state(0);
	let tilt = $state(30);
	const maps = new LinkedMaps((factor, location) => {
		zoom = factor;
		center = { ...location };
	});
	const perspective = $derived(stackPerspective(stack ? tilt / 100 : 0));
	const place = $derived(cursor ?? center ?? home);
	const marker = $derived.by(() => {
		if (!center || !place) return null;
		return maps.marker(place, perspective.inset);
	});
	const aspect = $derived(home ? home.width / home.height : 2);
	const grid = $derived(gridLayout(width / rem, height / rem, planes.length, aspect));
	const rows = $derived(Math.max(1, planes.length));
	const stackWidth = $derived(width - Math.min(10.5 * rem, width * 0.29));
	const stackHeight = $derived((height - rem * (rows + 0.25)) / rows);
	const ratio = $derived(stack ? Math.max(2, aspect * (width < 36 * rem ? 1.55 : 2.25)) : aspect);
	const w = $derived(
		Math.max(
			1,
			stack ? Math.min(stackWidth, Math.max(5 * rem, stackHeight) * ratio) : grid.width * rem
		)
	);
	const h = $derived(Math.max(1, w / ratio));

	// Give Mercator room for high latitudes, even on a shallow stack.
	const scale = $derived(Math.min(1, h / (home?.width === 360 ? w * 0.7 : w / aspect)));
	$effect(() => {
		const pitch = perspective.pitch;
		const bounds = home;
		if (bounds && w > 1 && h > 1) untrack(() => maps.layout(bounds, pitch));
	});

	function reset() {
		cursor = undefined;
		pinMode = 'free';
		maps.reset();
	}

	function select(location: Place, click: boolean) {
		if (pinned) return;
		cursor = location;
		if (click && placing) pinMode = 'pinned';
	}

	function key(event: KeyboardEvent) {
		if (!place || event.ctrlKey || event.metaKey) return;
		if (event.key === 'Enter' || event.key === ' ') {
			event.preventDefault();
			cursor = place;
			pinMode = pinned ? 'free' : 'pinned';
			return;
		}
		if (['+', '=', '-'].includes(event.key)) {
			event.preventDefault();
			maps.zoomBy(event.key === '-' ? -1 : 1, marker ? place : undefined);
			return;
		}
		if (pinned) return;
		const offsets: Record<string, number[]> = {
			ArrowLeft: [-1, 0],
			ArrowRight: [1, 0],
			ArrowDown: [0, 1],
			ArrowUp: [0, -1]
		};
		const step = offsets[event.key];
		if (!step) return;
		event.preventDefault();
		const next = maps.offset(place, step[0], step[1]);
		if (next && maps.marker(next, perspective.inset)) cursor = next;
	}
</script>

<section aria-label="Forecast comparison">
	<header>
		<button onclick={close} aria-label="Back to single map">← Map</button>
		<div class="modes">
			<button aria-pressed={stack} onclick={() => (stack = true)}>Stack</button>
			<button aria-pressed={!stack} onclick={() => (stack = false)}>Grid</button>
		</div>
		{@render choices()}
		{#if stack}
			<label>
				Tilt <input
					type="range"
					min="0"
					max="65"
					bind:value={tilt}
					aria-label="Stack perspective"
				/>
			</label>
		{/if}
	</header>
	<div class="tools">
		<strong>{title}</strong>
		{#if home && place}
			<span class="coords">{formatLatLon(place.lat, place.lon)}</span>
			<button
				class="pin"
				aria-label={pinned ? 'Unpin location' : placing ? 'Cancel pin' : 'Pin location'}
				aria-pressed={pinned || placing}
				onclick={() => (pinMode = pinMode === 'free' ? 'placing' : 'free')}
			>
				{pinned ? 'Unpin' : placing ? 'Cancel pin' : 'Pin location'}
			</button>
			<div class="zoom">
				<button
					class="touch-zoom"
					aria-label="Zoom out"
					disabled={zoom === 1}
					onclick={() => maps.zoomBy(-1, marker ? place : undefined)}
				>
					−
				</button>
				<span>{Number(zoom.toFixed(2))}×</span>
				<button
					class="touch-zoom"
					aria-label="Zoom in"
					onclick={() => maps.zoomBy(1, marker ? place : undefined)}
				>
					+
				</button>
				<button onclick={reset}>{home?.width === 360 ? 'World' : 'Reset'}</button>
			</div>
		{/if}
	</div>
	<div class="scroll" bind:clientWidth={width} bind:clientHeight={height}>
		{#if home && place && planes.length}
			<div
				class="planes"
				class:stack
				style:--columns={grid.columns}
				style:--w="{w / rem}rem"
				style:--h="{h / rem}rem"
			>
				{#each planes as plane, i (i)}
					<MapPlane
						{plane}
						{maps}
						{place}
						{marker}
						inset={perspective.inset}
						{scale}
						{placing}
						{pinned}
						linked={stack && i < planes.length - 1}
						{select}
						{key}
					/>
				{/each}
			</div>
		{:else}
			<p role="status">{message}</p>
		{/if}
	</div>
	<footer>
		{@render legend()}
		<span class="hint" class:important={placing || (pinned && !marker)} role="status">
			{placing
				? 'Select a location on any map'
				: pinned && !marker
					? 'Pin outside view'
					: 'Drag to pan · Scroll to zoom'}
		</span>
		<span>Natural Earth</span>
	</footer>
</section>

<style>
	section {
		position: absolute;
		inset: 0;
		display: flex;
		flex-direction: column;
		background: var(--color-surface);
		color: var(--color-text);
		font-size: 0.79rem;
		font-variant-numeric: tabular-nums;
	}
	header,
	.tools,
	footer,
	.modes,
	.zoom,
	label {
		display: flex;
		align-items: center;
		gap: 0.55rem;
		flex-wrap: wrap;
	}
	header,
	.tools,
	footer {
		padding: 0.5rem 0.85rem;
	}
	header {
		padding-right: calc(3.4rem + var(--exit-space, 0rem));
		border-bottom: 0.0625rem solid var(--color-border-subtle);
	}
	.tools {
		color: var(--color-text-muted);
		font-size: 0.75rem;
	}
	strong {
		margin-right: auto;
		color: var(--color-text);
	}
	label {
		margin-left: auto;
		color: var(--color-text-muted);
	}
	input {
		width: 6rem;
		accent-color: var(--color-accent);
	}
	button {
		font: inherit;
		cursor: pointer;
		border-radius: 0.35rem;
		padding: 0.32rem 0.56rem;
		background: var(--color-surface-muted);
		font-weight: 600;
	}
	button[aria-pressed='true'] {
		background: var(--color-accent);
		color: white;
	}
	button:hover:not(:disabled, [aria-pressed='true']) {
		background: var(--color-accent-soft);
	}
	button:disabled {
		opacity: 0.45;
		cursor: default;
	}
	.modes,
	.zoom {
		gap: 0.2rem;
		flex-wrap: nowrap;
	}
	.touch-zoom {
		display: none;
	}
	@media (pointer: coarse) {
		.touch-zoom {
			display: block;
		}
	}
	.zoom span {
		min-width: 3.6rem;
		text-align: center;
	}
	.scroll {
		flex: 1;
		overflow: auto;
		display: flex;
		min-height: 0;
		margin: 0 0.6rem;
		background:
			radial-gradient(var(--color-border-subtle) 0.035rem, transparent 0.05rem) center / 0.85rem
				0.85rem,
			var(--color-bg);
		border-radius: 0.55rem;
	}
	.planes {
		display: flex;
		flex-wrap: wrap;
		justify-content: center;
		width: calc(var(--columns) * (var(--w) + 1rem) - 1rem);
		flex: none;
		gap: 1rem;
		margin: auto;
		padding-block: 0.5rem;
	}
	.planes.stack {
		width: auto;
		flex-direction: column;
		flex-wrap: nowrap;
	}
	.important {
		color: var(--color-text);
		font-weight: 700;
	}
	footer {
		color: var(--color-text-muted);
		font-size: 0.68rem;
		justify-content: space-between;
	}
	p {
		margin: auto;
	}
	@container map-area (max-width:36rem) {
		header,
		.tools,
		footer {
			padding-block: 0.28rem;
			gap: 0.3rem;
		}
		label,
		.hint:not(.important) {
			display: none;
		}
		strong {
			flex-basis: 100%;
		}
		.coords {
			margin-right: auto;
			font-size: 0.7rem;
		}
	}
</style>
