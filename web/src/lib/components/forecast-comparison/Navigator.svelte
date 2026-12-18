<script lang="ts">
	import { onMount } from 'svelte';
	import { countries } from './mapLayers';
	import type { LinkedMaps } from './linkedMaps';
	import { wrap, type Place, type Viewport } from './viewport';

	type Props = {
		home: Viewport;
		place: Place;
		bounds: ReturnType<LinkedMaps['bounds']>;
		maps: LinkedMaps;
		zoom: number;
		reset: () => void;
	};
	let { home, place, bounds, maps, zoom, reset }: Props = $props();
	let canvas: HTMLCanvasElement;
	let atlas = $state.raw<Awaited<ReturnType<typeof countries>>>();
	let width = $state(0),
		height = $state(0);
	const extent = $derived(Math.min(360, Math.max(home.width, home.height * 2) * 1.18));
	const left = $derived(home.lon - extent / 2);
	const top = $derived(Math.min(90, Math.max(home.lat + extent / 4, -90 + extent / 2)));
	const mapX = (lon: number) => ((lon - left) / extent) * width;
	const mapY = (lat: number) => (((top - lat) * 2) / extent) * height;
	const box = $derived.by(() => {
		if (!bounds) return null;
		const w = Math.min(360, bounds.east - bounds.west);
		const mid = home.lon + wrap((bounds.east + bounds.west) / 2 - home.lon);
		return {
			x: mapX(mid - w / 2),
			y: mapY(bounds.north),
			width: (w / extent) * width,
			height: (((bounds.north - bounds.south) * 2) / extent) * height
		};
	});
	onMount(() => {
		void countries()
			.then((data) => (atlas = data))
			.catch(() => {});
	});
	$effect(() => {
		if (!atlas || !width || !height) return;
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		canvas.width = Math.round(width * 2);
		canvas.height = Math.round(height * 2);
		ctx.scale(2, 2);
		ctx.fillStyle = '#77929b';
		ctx.lineWidth = 0.35;
		ctx.strokeStyle = '#375464';
		for (const { geometry } of atlas.features) {
			const polygons =
				geometry.type === 'MultiPolygon'
					? geometry.coordinates
					: geometry.type === 'Polygon'
						? [geometry.coordinates]
						: [];
			for (const polygon of polygons) {
				const shift = 360 * Math.round((home.lon - polygon[0][0][0]) / 360);
				for (const offset of [shift - 360, shift, shift + 360]) {
					const first = polygon[0][0][0] + offset;
					if (Math.abs(first - home.lon) > 180 + extent / 2) continue;
					ctx.beginPath();
					for (const ring of polygon) {
						ring.forEach(([lon, lat], i) => {
							const x = mapX(lon + offset),
								y = mapY(lat);
							if (i === 0) ctx.moveTo(x, y);
							else ctx.lineTo(x, y);
						});
						ctx.closePath();
					}
					ctx.fill('evenodd');
					ctx.stroke();
				}
			}
		}
	});
	function position(e: PointerEvent & { currentTarget: HTMLButtonElement }) {
		const rect = e.currentTarget.getBoundingClientRect();
		return {
			lon: left + ((e.clientX - rect.left) * extent) / rect.width,
			lat: top - ((e.clientY - rect.top) * extent) / (2 * rect.height)
		};
	}
	function key(e: KeyboardEvent) {
		const move: Record<string, [number, number]> = {
			ArrowUp: [0, 1],
			ArrowDown: [0, -1],
			ArrowLeft: [-1, 0],
			ArrowRight: [1, 0]
		};
		if (!Object.hasOwn(move, e.key) || !bounds) return;
		e.preventDefault();
		const [x, y] = move[e.key],
			step = extent / (10 * zoom);
		maps.moveTo({
			lon: (bounds.east + bounds.west) / 2 + x * step,
			lat: (bounds.north + bounds.south) / 2 + y * step
		});
	}
</script>

<div class="nav">
	<button
		type="button"
		class="overview"
		onclick={(event) => {
			if (!event.detail) maps.moveTo(place);
		}}
		aria-label="Map navigator"
		title="Drag to recenter all maps · Scroll to zoom"
		bind:clientWidth={width}
		bind:clientHeight={height}
		onkeydown={key}
		onpointerdown={(e) => {
			if (e.button === 0) {
				e.currentTarget.setPointerCapture(e.pointerId);
				maps.moveTo(position(e));
			}
		}}
		onpointermove={(e) => {
			if (e.currentTarget.hasPointerCapture(e.pointerId)) maps.moveTo(position(e));
		}}
		onwheel={(e) => {
			e.preventDefault();
			maps.zoomBy(e.deltaY > 0 ? -0.5 : 0.5);
		}}
	>
		<canvas bind:this={canvas} aria-hidden="true"></canvas>
		{#if box}
			{#each [-360, 0, 360] as offset}
				{@const dx = (offset / extent) * width}
				<span
					class="box"
					style:left={box.x + dx + 'px'}
					style:top={box.y + 'px'}
					style:width={box.width + 'px'}
					style:height={box.height + 'px'}
				></span>
			{/each}
		{/if}
		<i
			style:left={mapX(home.lon + wrap(place.lon - home.lon)) + 'px'}
			style:top={mapY(place.lat) + 'px'}
		></i>
	</button>
	<div class="controls">
		<button onclick={() => maps.zoomBy(-1)} aria-label="Zoom out" disabled={zoom <= 1.001}>
			−
		</button>
		<span>{Number(zoom.toFixed(1))}×</span>
		<button onclick={() => maps.zoomBy(1)} aria-label="Zoom in">+</button>
		<button class="reset" onclick={reset}>{home.width === 360 ? 'World' : 'Reset view'}</button>
	</div>
</div>

<style>
	.nav {
		display: flex;
		flex-direction: column;
		gap: 0.24rem;
	}
	.overview {
		padding: 0;
		display: block;
		width: 100%;
		position: relative;
		aspect-ratio: 2;
		background: #143043;
		cursor: crosshair;
		overflow: clip;
		touch-action: none;
		border-radius: 0.36rem;
	}
	canvas {
		width: 100%;
		height: 100%;
	}
	.box,
	i {
		position: absolute;
		pointer-events: none;
		background: #ff992f23;
		border: 0.082rem solid #ffae63;
		box-shadow:
			0 0 0 0.06rem #10233588,
			inset 0 0 0 0.03rem white;
	}
	i {
		background: #ff925e;
		border-color: white;
		transform: translate(-50%, -50%);
		width: 0.56rem;
		aspect-ratio: 1;
		border-radius: 100%;
	}
	.controls {
		display: flex;
		align-items: center;
		gap: 0.32rem;
		font-size: 0.72rem;
		font-weight: 640;
	}
	.controls button {
		padding: 0.12rem 0.38rem;
		font-size: 1rem;
		cursor: pointer;
		color: var(--color-accent);
		border-radius: 0.3rem;
	}
	.controls button:hover {
		background: var(--color-accent-soft);
	}
	.controls button:disabled {
		opacity: 0.46;
	}
	.controls .reset {
		white-space: nowrap;
		margin-left: auto;
		font-size: 0.72rem;
	}
</style>
