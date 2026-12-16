<script lang="ts">
	import { onMount } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import type { Plane } from './fields';
	import { coordinates, type LinkedMaps } from './linkedMaps';
	import { ComparisonLayers, comparisonStyle, loadCountries } from './mapLayers';
	import { wrap, type Place, type Point } from './viewport';

	type Props = {
		plane: Plane;
		maps: LinkedMaps;
		place: Place;
		marker: Point | null;
		inset: number;
		scale: number;
		placing: boolean;
		pinned: boolean;
		linked: boolean;
		select: (place: Place, click: boolean) => void;
		key: (event: KeyboardEvent) => void;
	};
	let { plane, maps, place, marker, inset, scale, placing, pinned, linked, select, key }: Props =
		$props();
	let container: HTMLDivElement;
	let ready = $state.raw<maplibregl.Map>();
	let failed = $state(false);
	let borderError = $state(false);
	let idx = $state<number>();
	const layers = new ComparisonLayers();
	const reading = $derived(plane.notice ?? plane.read?.(place, idx) ?? '—');

	function locateCell(map: maplibregl.Map, location: Place) {
		if (!map.getLayer('onset')) return;
		const point = map.project(coordinates(map, location));
		const [cell] = map.queryRenderedFeatures(point, { layers: ['onset'] });
		idx = cell?.properties.idx;
	}

	$effect(() => {
		if (ready) layers.draw(ready, plane);
	});
	$effect(() => {
		if (ready && plane.onset) locateCell(ready, place);
	});
	$effect(() => {
		ready
			?.getCanvas()
			.setAttribute(
				'aria-label',
				plane.label +
					' map. ' +
					reading +
					'. Use arrows to move, plus and minus to zoom, and Enter to pin or release.'
			);
	});

	onMount(() => {
		let map: maplibregl.Map;
		try {
			map = new maplibregl.Map({
				container,
				style: comparisonStyle(),
				trackResize: false,
				attributionControl: false,
				dragRotate: false,
				touchPitch: false,
				keyboard: false,
				boxZoom: false,
				doubleClickZoom: false,
				rollEnabled: false,
				minZoom: -2,
				clickTolerance: 4,
				pixelRatio: Math.min(2, window.devicePixelRatio)
			});
		} catch {
			failed = true;
			return;
		}
		map.touchZoomRotate.disableRotation();
		const disconnect = maps.connect(map);
		map.once('load', () => {
			ready = map;
			void loadCountries(map).catch(() => (borderError = true));
		});
		map.on('idle', () => {
			if (plane.onset && marker) locateCell(map, place);
		});
		map.on('mousemove', ({ lngLat, originalEvent }) => {
			if (!originalEvent.buttons) select({ lon: wrap(lngLat.lng), lat: lngLat.lat }, false);
		});
		map.on('click', ({ lngLat }) => select({ lon: wrap(lngLat.lng), lat: lngLat.lat }, true));
		const keyboard = (event: KeyboardEvent) => key(event);
		map.getCanvas().addEventListener('keydown', keyboard);
		return () => {
			disconnect();
			map.getCanvas().removeEventListener('keydown', keyboard);
			map.remove();
		};
	});
</script>

<div class="plane" class:selected={plane.selected}>
	<div class="caption"><span>{plane.label}</span><b>{reading}</b></div>
	<div class="surface" class:placing>
		<div class="crop">
			<div
				class="map"
				bind:this={container}
				style:height="{100 / scale}%"
				style:transform="scaleY({scale})"
				style:clip-path="polygon({inset * 100}% 0, {100 - inset * 100}% 0, 100% 100%, 0 100%)"
			></div>
		</div>
		{#if failed || borderError}
			<span role="status">{failed ? 'Map unavailable' : 'Borders unavailable'}</span>
		{/if}
		{#if marker && !failed}
			<span
				class="marker"
				class:linked
				class:pinned
				style:left="{marker.x * 100}%"
				style:top="{marker.y * 100}%"
			></span>
		{/if}
	</div>
</div>

<style>
	.plane {
		display: flex;
		flex-direction: column;
	}
	:global(.planes.stack) .plane {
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
	:global(.planes.stack) .caption {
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

	.caption {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
	}
	.surface {
		position: relative;
		width: var(--w);
		height: var(--h);
		flex-shrink: 0;
		filter: drop-shadow(0 0.2rem 0.2rem #0c19242b);
	}
	.crop {
		position: absolute;
		inset: 0;
		overflow: clip;
		border-radius: 0.3rem;
	}
	.map {
		width: 100%;
		transform-origin: top;
		background: #102335;
	}
	.placing :global(.maplibregl-canvas) {
		cursor: crosshair;
	}
	[role='status'] {
		position: absolute;
		inset: auto 0 0;
		text-align: center;
		color: white;
		background: #102335;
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
	@container map-area (max-width:36rem) {
		:global(.planes.stack) .caption {
			padding-left: 0.55rem;
			font-size: 0.7rem;
		}
		:global(.planes.stack) .caption b {
			font-size: 0.84rem;
		}
	}
</style>
