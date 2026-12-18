<script lang="ts">
	import { onMount, type Snippet } from 'svelte';
	import * as maplibregl from 'maplibre-gl';
	import type { CellHit, Plane } from './fields';
	import { coordinates, type LinkedMaps } from './linkedMaps';
	import { ComparisonLayers, comparisonStyle, loadCountries, showGeography } from './mapLayers';
	import { FIELD_OF_VIEW, MAX_STACK_PITCH, wrap, type Place, type Point } from './viewport';

	type Props = {
		plane: Plane;
		hidden: boolean;
		hitGeometry?: NonNullable<Plane['onset']>['geometry'];
		areas?: GeoJSON.FeatureCollection;
		places?: GeoJSON.FeatureCollection<GeoJSON.Point>;
		borders: boolean;
		labels: boolean;
		maps: LinkedMaps;
		place: Place;
		marker: Point | null;
		displayMarker: Point | null;

		scale: number;
		inset: number;
		stacked: boolean;
		short: boolean;
		hit?: CellHit;
		caption?: Snippet;
		reading: string;
		color?: string;
		placing: boolean;
		pinned: boolean;

		select: (place: Place, click: boolean) => void;
		key: (event: KeyboardEvent) => void;
	};
	let {
		plane,
		hidden,
		hitGeometry,
		areas,
		places,
		borders,
		labels,
		maps,
		place,
		marker,
		displayMarker,

		scale,
		inset,
		stacked,
		short,
		placing,
		pinned,

		select,
		key,
		hit = $bindable(),
		caption,
		reading,
		color
	}: Props = $props();
	let container: HTMLDivElement;
	let loaded = $state.raw<maplibregl.Map>();
	const ready = $derived(hidden ? undefined : loaded);
	const geometry = $derived(plane.onset?.geometry ?? hitGeometry);

	$effect(() => {
		if (ready) return maps.connect(ready);
	});
	let failed = $state(false);
	let borderError = $state(false);

	const layers = new ComparisonLayers();

	function locateCell(map: maplibregl.Map, location: Place) {
		if (!map.getLayer('onset')) return;
		const point = map.project(coordinates(map, location));
		const [cell] = map.queryRenderedFeatures(point, { layers: ['onset'] });
		const key = cell && geometry?.keys[cell.properties.idx];
		hit = key == null ? undefined : { ...location, key };
	}

	$effect(() => {
		if (ready) layers.draw(ready, plane, hitGeometry?.cells);
	});
	$effect(() => {
		const source = ready?.getSource<maplibregl.GeoJSONSource>('areas');
		if (source) void source.setData(areas ?? { type: 'FeatureCollection', features: [] });
	});
	$effect(() => {
		const source = ready?.getSource<maplibregl.GeoJSONSource>('places');
		if (source) void source.setData(places ?? { type: 'FeatureCollection', features: [] });
	});
	$effect(() => {
		if (ready) showGeography(ready, borders, labels);
	});
	$effect(() => {
		if (ready && geometry && marker) locateCell(ready, place);
	});
	$effect(() => {
		ready
			?.getCanvas()
			.setAttribute(
				'aria-label',
				plane.label +
					' map. ' +
					reading +
					'. Use arrows to move, plus and minus to zoom, and Enter to pin or release.' +
					(stacked ? ' Shift and arrows rotate the stack.' : '')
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
				maxPitch: MAX_STACK_PITCH,
				clickTolerance: 4,
				pixelRatio: Math.min(2, window.devicePixelRatio)
			});
		} catch {
			failed = true;
			return;
		}
		map.setVerticalFieldOfView(FIELD_OF_VIEW);
		map.touchZoomRotate.disableRotation();
		map.once('load', () => {
			loaded = map;
			void loadCountries(map).catch(() => (borderError = true));
		});
		map.on('idle', () => {
			if (ready && geometry && marker) locateCell(map, place);
		});
		map.on('mousemove', ({ lngLat, originalEvent }) => {
			if (!originalEvent.buttons) select({ lon: wrap(lngLat.lng), lat: lngLat.lat }, false);
		});
		map.on('click', ({ lngLat }) => select({ lon: wrap(lngLat.lng), lat: lngLat.lat }, true));
		const keyboard = (event: KeyboardEvent) => key(event);
		map.getCanvas().addEventListener('keydown', keyboard);
		return () => {
			map.getCanvas().removeEventListener('keydown', keyboard);
			map.remove();
		};
	});
</script>

<div class="plane" class:stacked class:short class:selected={plane.selected}>
	<div class="caption">
		{#if caption}{@render caption()}{:else}
			<span class="source" title={plane.label}>
				{#if color}<i style:background={color}></i>{/if}{plane.label}
			</span>
		{/if}
		<b>{reading}</b>
	</div>
	<div class="surface" class:placing>
		<div class="crop">
			<div
				class="map"
				bind:this={container}
				style:height="{100 / scale}%"
				style:transform="scaleY({scale})"
				style:clip-path={inset
					? `polygon(${inset * 100}% 0, ${100 - inset * 100}% 0, 100% 100%, 0 100%)`
					: undefined}
			></div>
		</div>
		{#if plane.notice}
			<span role="status">{plane.notice}</span>
		{:else if failed || borderError}
			<span role="status">{failed ? 'Map unavailable' : 'Borders unavailable'}</span>
		{/if}
		{#if displayMarker && !failed}
			<span
				class="marker"
				class:pinned
				style:left="{displayMarker.x * 100}%"
				style:top="{displayMarker.y * 100}%"
			></span>
		{/if}
	</div>
</div>

<style>
	.plane {
		display: flex;
		flex-direction: column;
	}
	.caption {
		width: var(--w);
		justify-content: space-between;
		height: var(--caption, 2rem);
		min-width: 0;
		display: flex;
		align-items: center;
		gap: 0.35rem;
		font-weight: 600;
		color: var(--color-text-muted);
	}
	.caption b {
		color: var(--color-text);
		white-space: nowrap;
		font-size: clamp(0.76rem, 1.4cqw, 1rem);
		line-height: 1.15;
	}
	.selected .caption span {
		color: var(--color-accent);
		font-weight: 750;
	}

	.source {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--color-text);
	}
	.source i {
		display: inline-block;
		width: 0.62em;
		aspect-ratio: 1;
		border-radius: 100%;
		margin-right: 0.35em;
	}
	@container map-area (max-width:32rem) {
		.caption,
		.caption b {
			font-size: 0.69rem;
		}
	}
	.stacked {
		flex-direction: row-reverse;
	}
	.stacked .caption {
		transform: translateX(var(--caption-offset));
		width: var(--caption);
		height: var(--h);
		flex-direction: column;
		align-items: flex-start;
		justify-content: center;
		padding-left: 0.6rem;
		gap: 0.18rem;
		line-height: 1.15;
	}
	.stacked .source {
		max-width: 100%;
		white-space: normal;
	}
	.stacked.short .caption {
		flex-direction: row;
		align-items: center;
		justify-content: space-between;
		font-size: 0.68rem;
	}
	.stacked.short .source {
		white-space: nowrap;
	}
	.surface {
		position: relative;
		width: var(--w);
		height: var(--h);
		flex-shrink: 0;
		filter: drop-shadow(0 0.2rem 0.2rem #0c19242b);
	}
	.stacked .surface {
		filter: none;
	}
	.stacked .crop {
		pointer-events: none;
		transform: var(--rotation);
		filter: drop-shadow(0 0.18rem 0.18rem #0c19243d);
		z-index: var(--order);
	}
	.stacked .marker {
		z-index: var(--pin-order);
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
</style>
