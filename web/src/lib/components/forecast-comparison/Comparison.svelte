<script lang="ts">
	import { onMount, type Snippet } from 'svelte';
	import { feature } from 'topojson-client';
	import type { Topology, GeometryCollection } from 'topojson-specification';
	import { outlineRings } from '#lib/map-fields/areaMask.js';
	import { formatLatLon } from '#lib/geo/coordinates.js';
	import { paintPlane, pathOf, type Plane } from './fields';
	import { locate, project, wrap, zoomTo, type Place, type Viewport } from './viewport';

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
	let borders = $state.raw<Path2D>();
	let borderError = $state(false);
	let rem = $state(16);
	onMount(() => {
		rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
		import('world-atlas/countries-50m.json?raw')
			.then(({ default: raw }) => {
				const atlas: Topology<{ countries: GeometryCollection }> = JSON.parse(raw);
				borders = pathOf(outlineRings(feature(atlas, atlas.objects.countries)));
			})
			.catch(() => (borderError = true));
	});

	let stack = $state(true);
	let pinned = $state(false);
	let cursor = $state<Place>();
	let focus = $state<Place>();
	let zoom = $state(1);
	let width = $state(0);
	let height = $state(0);
	let tilt = $state(30);
	const depth = $derived(stack ? tilt / 100 : 0);
	const view = $derived(home && zoomTo(home, focus ?? home, zoom));
	const place = $derived(cursor ?? view);
	const marker = $derived(view && place && project(view, place, depth));

	const columns = $derived(
		stack || width < 32 * rem
			? 1
			: (planes.length === 3 || planes.length > 4) && width >= 52 * rem
				? 3
				: 2
	);
	const rows = $derived(Math.max(1, Math.ceil(planes.length / columns)));
	const aspect = $derived(view ? view.width / view.height : 2);
	const maxWidth = $derived(
		(width - (columns - 1) * rem) / columns - (stack ? Math.min(10.5 * rem, width * 0.29) : 0)
	);
	const maxHeight = $derived((height - rem * (rows + 0.25)) / rows - (stack ? 0 : 2 * rem));
	const ratio = $derived(stack ? Math.max(2, aspect * (width < 36 * rem ? 1.55 : 2.25)) : aspect);
	const w = $derived(
		Math.max(1, Math.min(maxWidth, Math.max(stack ? 5 * rem : 8 * rem, maxHeight) * ratio))
	);
	const h = $derived(Math.max(1, w / ratio));

	function draw(canvas: HTMLCanvasElement, plane: Plane) {
		if (!view) return;
		const pixelRatio = Math.min(2, window.devicePixelRatio || 1);
		canvas.width = Math.ceil(w * pixelRatio);
		canvas.height = Math.ceil(h * pixelRatio);
		paintPlane(canvas, view, plane, borders);
	}

	function reset() {
		zoom = 1;
		focus = undefined;
		cursor = undefined;
		pinned = false;
	}
	function changeZoom(next: number) {
		if (!view) return;
		focus = marker && place ? place : view;
		zoom = next;
	}
	function point(event: PointerEvent, camera = view) {
		if (!camera) return null;
		const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
		return locate(
			camera,
			{ x: (event.clientX - rect.left) / rect.width, y: (event.clientY - rect.top) / rect.height },
			depth
		);
	}
	let drag:
		{ view: Viewport; start: Place; id: number; x: number; y: number; moved: boolean } | undefined;
	function down(event: PointerEvent) {
		const start = point(event);
		if (!view || !start || event.button !== 0 || !event.isPrimary) return;
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		drag = { start, view, id: event.pointerId, x: event.clientX, y: event.clientY, moved: false };
	}
	function move(event: PointerEvent) {
		if (!drag) {
			const next = point(event);
			if (!pinned && next) cursor = next;
			return;
		}
		if (event.pointerId !== drag.id) return;
		if (!drag.moved && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 4) return;
		drag.moved = true;
		const end = point(event, drag.view);
		if (end)
			focus = {
				lon: wrap(drag.view.lon + drag.start.lon - end.lon),
				lat: drag.view.lat + drag.start.lat - end.lat
			};
	}
	function up(event: PointerEvent) {
		if (!drag || event.pointerId !== drag.id) return;
		if (!drag.moved) {
			cursor = drag.start;
			pinned = !pinned;
		}
		drag = undefined;
	}
	function key(event: KeyboardEvent) {
		if (!view || !place) return;
		const offsets: Record<string, number[]> = {
			ArrowLeft: [-1, 0],
			ArrowRight: [1, 0],
			ArrowDown: [0, -1],
			ArrowUp: [0, 1]
		};
		const step = offsets[event.key];
		if (!step) return;
		event.preventDefault();
		const next = {
			lon: wrap(place.lon + (view.width * step[0]) / 60),
			lat: place.lat + (view.height * step[1]) / 60
		};
		if (project(view, next, depth)) cursor = next;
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
		{#if view && place}
			<button
				class="coords"
				aria-label="Pin location"
				aria-pressed={pinned}
				onclick={() => {
					cursor = place;
					pinned = !pinned;
				}}
			>
				{formatLatLon(place.lat, place.lon)} · {pinned ? 'Unpin' : 'Pin'}
			</button>
			<div class="zoom">
				<button aria-label="Zoom out" disabled={zoom === 1} onclick={() => changeZoom(zoom / 2)}>
					−
				</button>
				<span>{zoom}×</span>
				<button aria-label="Zoom in" disabled={zoom === 32} onclick={() => changeZoom(zoom * 2)}>
					+
				</button>
				<button onclick={reset}>{home?.width === 360 ? 'World' : 'Reset'}</button>
			</div>
		{/if}
	</div>
	<div class="scroll" bind:clientWidth={width} bind:clientHeight={height}>
		{#if view && place && planes.length}
			<div
				class="planes"
				class:stack
				style:--columns={columns}
				style:--w="{w / rem}rem"
				style:--h="{h / rem}rem"
			>
				{#each planes as plane, i (plane.label)}
					<div class="plane" class:selected={plane.selected}>
						<div class="caption">
							<span>{plane.label}</span>
							<b>{plane.notice ?? plane.read?.(place) ?? '—'}</b>
						</div>
						<button
							class="surface"
							aria-label="{plane.label} map. {plane.notice ??
								plane.read?.(place) ??
								'No data'}. Use arrows to move and Enter to pin or release."
							onpointerdown={down}
							onpointermove={move}
							onpointerup={up}
							onpointercancel={() => (drag = undefined)}
							onkeydown={key}
							onclick={(e) => {
								if (e.detail === 0) {
									cursor = place;
									pinned = !pinned;
								}
							}}
						>
							<canvas
								{@attach (node) => draw(node, plane)}
								style:transform="matrix3d(1,0,0,0,0,{1 + depth},0,{-depth / h},0,0,1,0,0,0,0,1)"
							></canvas>
							{#if marker}
								<span
									class="marker"
									class:linked={stack && i < planes.length - 1}
									class:pinned
									style:left="{marker.x * 100}%"
									style:top="{marker.y * 100}%"
								></span>
							{/if}
						</button>
					</div>
				{/each}
			</div>
		{:else}
			<p role="status">{message}</p>
		{/if}
	</div>
	<footer>
		{@render legend()}
		<span class="hint">
			{pinned && !marker ? 'Pin outside view' : 'Drag to pan · Click to pin'}
		</span>
		<span>{borderError ? 'Borders unavailable' : 'Natural Earth'}</span>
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
	label,
	.caption {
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
		padding-right: 3.4rem;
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
	button:hover:not(:disabled, .surface, [aria-pressed='true']) {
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
	.zoom span {
		min-width: 2rem;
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
		display: grid;
		grid-template-columns: repeat(var(--columns), min-content);
		gap: 1rem;
		margin: auto;
		padding-block: 0.5rem;
	}
	.plane {
		display: flex;
		flex-direction: column;
	}
	.stack .plane {
		flex-direction: row-reverse;
		align-items: center;
	}
	.caption {
		width: var(--w);
		justify-content: space-between;
		min-height: 2rem;
		gap: 0.15rem;
		font-weight: 600;
		color: var(--color-text-muted);
	}
	.caption b {
		color: var(--color-text);
		font-size: 1rem;
		line-height: 1.15;
	}
	.stack .caption {
		width: min(10rem, 27cqw);
		padding-left: 1rem;
		flex-direction: column;
		align-items: flex-start;
		line-height: 1.3;
		overflow-wrap: anywhere;
	}
	.selected .caption span {
		color: var(--color-accent);
		font-weight: 750;
	}
	.surface {
		position: relative;
		width: var(--w);
		height: var(--h);
		padding: 0;
		cursor: crosshair;
		touch-action: none;
		background: transparent;
		flex-shrink: 0;
	}
	canvas {
		width: 100%;
		height: 100%;
		transform-origin: center bottom;
		border-radius: 0.3rem;
		box-shadow:
			0 0.12rem #698193,
			0 0.24rem #182c3d,
			0 0.45rem 0.6rem #0c19242b;
	}
	.marker {
		position: absolute;
		transform: translate(-50%, -50%);
		z-index: 1;
		width: 0.82rem;
		height: 0.82rem;
		border: 0.15rem solid white;
		border-radius: 100%;
		box-shadow:
			0 0 0 0.12rem #142233,
			inset 0 0 0 0.1rem #142233;
		background: #ffe290;
		pointer-events: none;
	}
	.pinned {
		background: #ff925e;
	}
	.linked::after {
		position: absolute;
		content: '';
		top: 100%;
		left: 50%;
		height: calc(var(--h) + 0.45rem);
		border-left: 0.11rem dashed white;
		filter: drop-shadow(0 0 0.07rem black);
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
		.hint {
			display: none;
		}
		strong {
			flex-basis: 100%;
		}
		.coords {
			margin-right: auto;
			font-size: 0.7rem;
		}
		.stack .caption {
			padding-left: 0.55rem;
			font-size: 0.7rem;
		}
		.stack .caption b {
			font-size: 0.84rem;
		}
	}
</style>
