<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import { countries } from './mapLayers';
	import { placeNames } from './placeNames';
	import type { RegionBoundaryMetadata } from '#lib/api/regions.js';
	import type { BoundaryLevel } from '../metric-map/types';
	import MapSettings from './MapSettings.svelte';
	import PaneResizer from '../workspace/PaneResizer.svelte';
	import MapKey from './MapKey.svelte';
	import { deltaGradient } from '#lib/onset.js';
	import {
		pointIndices,
		pointValue,
		reading,
		type CellHit,
		type DailyRain,
		type Plane,
		type Timeline
	} from './fields';
	import {
		measures,
		relativeToClimate,
		sourceColor,
		pointSummary,
		cellSummary,
		resampled,
		summaryBands,
		summaryPlane,
		summaryReading,
		thresholds,
		type Measure
	} from './diagnostics';
	import PointPanel from './PointPanel.svelte';
	import Navigator from './Navigator.svelte';
	import MapPlane from './MapPlane.svelte';
	import { LinkedMaps } from './linkedMaps';
	import { rotate, stackProjection, type Orientation } from './stack';
	import {
		gridLayout,
		stackLayout,
		initialStackPitch,
		stackPerspective,
		type Place,
		type Viewport
	} from './viewport';

	type RegionBoundaryResponse = {
		geojson: GeoJSON.FeatureCollection;
		metadata: RegionBoundaryMetadata;
	};
	type Props = {
		onStage: boolean;
		planes: Plane[];
		dailyRain?: DailyRain;
		region?: string | null;
		comparisonArea: (region: string, level: BoundaryLevel) => Promise<RegionBoundaryResponse>;
		timeline: Timeline;
		choosePeriod: (i: number) => void;
		setCumulative: (next: boolean) => void;
		initialPoint?: Place;
		home: Viewport | null;
		title: string;
		close: () => void;
		choices: Snippet;
		legend: Snippet;
		message: string;
	};
	let {
		onStage,
		planes,
		dailyRain,
		region,
		comparisonArea,
		home,
		title,
		close,
		choices,
		legend,
		message,
		timeline,
		choosePeriod,
		setCumulative,
		initialPoint
	}: Props = $props();
	const rem =
		typeof document === 'undefined'
			? 16
			: parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
	let borders = $state(true);
	let labels = $state(true);
	let level = $state<BoundaryLevel>('adm1');
	let area = $state.raw<RegionBoundaryResponse | null>();
	$effect(() => {
		area = undefined;
		if (!region) return;
		let current = true;
		comparisonArea(region, level).then(
			(result) => {
				if (current) area = result;
			},
			() => {
				if (current) area = null;
			}
		);
		return () => {
			current = false;
		};
	});
	let countryNames = $state.raw<ReturnType<typeof placeNames>>();
	$effect(() => {
		if (region || countryNames) return;
		let current = true;
		countries()
			.then((data) => {
				if (current) countryNames = placeNames(data);
			})
			.catch(() => {});
		return () => {
			current = false;
		};
	});
	const places = $derived(region ? area && placeNames(area.geojson) : countryNames);
	let differences = $state(false);
	let enlarged = $state(false);
	let workspace = $state<HTMLDivElement>();
	let panelWidth = $state<number | null>(null);
	const panelLimits = { min: Math.round(13.8 * rem), maxFraction: 0.5 };
	function resizePanel(width: number | null) {
		enlarged = false;
		panelWidth = width;
	}
	let showPoint = $state(false);
	let expanded = $state(false);
	let stack = $state(false);
	let orientation = $state<Orientation>();
	let group = $state<HTMLDivElement>();
	let drag: { id: number; x: number; y: number; start: Orientation } | undefined;
	let turning = $state(false);

	function layout(useStack: boolean) {
		stack = useStack;
		expanded = false;
		showPoint = false;
	}
	let measure = $state<Measure>('Range');
	let solo = $state<number | null>(null);
	let cutoffs = $state<Record<string, number>>({});
	let hits = $state<(CellHit | undefined)[]>([]);
	const rain = $derived(timeline.kind === 'rainfall');
	const blends = $derived(timeline.kind === 'blends');
	const climate = $derived(planes.find((p) => p.reference));
	const anomaly = $derived(!!climate && blends && differences);
	const count = $derived(planes.filter((p) => !p.reference).length);
	const summary = $derived(timeline.kind !== 'windows' && count >= 2);
	const active = $derived(anomaly ? 'Range' : measure);
	const single = $derived(summary && expanded && !anomaly);
	const options = $derived(thresholds(timeline));
	const cutoffKey = $derived([timeline.kind, timeline.unit, timeline.cumulative].join('-'));
	const cutoff = $derived(
		cutoffs[cutoffKey] ??
			(rain
				? timeline.unit === 'day'
					? 10
					: 25
				: timeline.unit === 'day' && !timeline.cumulative
					? 5
					: 50)
	);
	const threshold = $derived(cutoff / (rain ? 1 : 100));
	const units = $derived(rain ? 'mm' : '%');
	const unit = $derived(timeline.unit);
	const bands = $derived(summaryBands({ kind: rain ? 'rainfall' : 'blends', unit }, active, count));
	const isolated = $derived(active === 'Contours' && solo != null && planes[solo] ? solo : null);
	const extra = $derived(summary ? summaryPlane(planes, active, threshold, bands, isolated) : null);
	const sources = $derived(anomaly ? planes.map((p) => relativeToClimate(p, climate!)) : planes);
	const shown = $derived(extra ? [...sources, extra] : sources);
	function toggleDifferences() {
		showPoint = false;
		expanded = false;
		differences = !differences;
	}
	function change(next: Measure) {
		measure = next;
		solo = null;
	}
	function changePin() {
		pinMode = pinMode === 'free' ? 'placing' : 'free';
		if (pinMode === 'placing') showPoint = false;
	}
	function escape(event: KeyboardEvent) {
		if (
			!onStage ||
			event.defaultPrevented ||
			event.key !== 'Escape' ||
			!(showPoint || enlarged || single || placing || isolated !== null)
		)
			return;
		event.preventDefault();
		if (showPoint) showPoint = false;
		else if (enlarged) enlarged = false;
		else if (single) expanded = false;
		else if (placing) pinMode = 'free';
		else solo = null;
	}
	let pinMode = $state<'free' | 'placing' | 'pinned'>('free');
	const pinned = $derived(pinMode === 'pinned');
	const placing = $derived(pinMode === 'placing');
	let cursor = $state<Place | undefined>(untrack(() => initialPoint));
	let bounds = $state.raw<ReturnType<LinkedMaps['bounds']>>(null);
	let center = $state.raw<Place>();
	let zoom = $state(1);
	let width = $state(0);
	let height = $state(0);
	const maps = new LinkedMaps((factor, location) => {
		zoom = factor;
		center = { ...location };
		bounds = maps.bounds();
	});
	const place = $derived(
		cursor ?? (zoom === 1 ? planes[0]?.onset?.geometry.focus : undefined) ?? center ?? home
	);
	const indices = $derived.by(() =>
		pointIndices(planes, place, single ? [hits[planes.length]] : hits, single || !marker)
	);
	const values = $derived(place ? planes.map((p, i) => pointValue(p, place!, indices[i])) : []);
	const readings = $derived(planes.map((p, i) => reading(p, values[i], indices[i])));
	const total = $derived(pointSummary(planes, values, active, threshold));
	const result = $derived(summaryReading(total, active, rain, count));
	const sampleGrid = $derived.by(() => {
		const grid = extra?.rainfall?.frames.grid;
		return grid && resampled(planes, grid) ? grid : null;
	});
	function captionValue(i: number) {
		if (i === planes.length) {
			if (isolated != null) return readings[isolated];
			if (!sampleGrid || !place) return result;
			const value = cellSummary(planes, sampleGrid, place, active, threshold);
			return 'Cell ' + summaryReading(value, active, rain, count);
		}
		if (!anomaly || planes[i].reference) return readings[i];
		const value = pointValue(sources[i], place!, indices[i]);
		if (value == null) return values[i] == null ? readings[i] : '—';
		const pp = Math.round(value * 100);
		return (pp > 0 ? '+' : '') + pp + ' pp';
	}
	const stacked = $derived(stack && !single);
	const aspect = $derived(home ? Math.max(0.68, Math.min(3, home.width / home.height)) : 2);
	const visibleCount = $derived(single ? 1 : shown.length);
	const grid = $derived(
		(stacked ? stackLayout : gridLayout)(
			Math.max(0, width / rem - 0.9),
			Math.max(0, height / rem - 0.65),
			visibleCount,
			aspect
		)
	);
	const perspective = $derived(
		stackPerspective(stacked ? initialStackPitch(grid.width, grid.height) : 0)
	);
	const angle = $derived(orientation ?? { yaw: 0, pitch: perspective.pitch });
	const projection = $derived(
		stacked && grid.width && grid.height
			? stackProjection(grid, visibleCount, perspective.pitch, angle)
			: null
	);
	const marker = $derived.by(() => {
		if (!center || !place) return null;
		return maps.marker(place, perspective.inset);
	});
	const displayMarker = $derived(marker && projection ? projection.marker(marker) : marker);

	function pick(event: PointerEvent, pin: boolean) {
		if (!group || !projection || (!pin && (placing || pinned))) return;
		const box = group.getBoundingClientRect();
		const point = {
			x: (event.clientX - box.left) / rem,
			y: (event.clientY - box.top) / rem
		};
		if (pinned && displayMarker && projection.onPin(point, displayMarker)) return;
		const hit = projection.hit(point);
		const location = hit && maps.at(hit);
		if (location) select(location, pin);
	}

	function startTurn(event: PointerEvent & { currentTarget: HTMLDivElement }) {
		if (
			!stacked ||
			!event.isPrimary ||
			event.button !== 0 ||
			(event.target instanceof Element && event.target.closest('button,select,input'))
		)
			return;
		event.currentTarget.setPointerCapture(event.pointerId);
		drag = { id: event.pointerId, x: event.clientX, y: event.clientY, start: angle };
	}

	function turn(event: PointerEvent) {
		if (!stacked || !event.isPrimary) return;
		if (!drag) {
			if (!event.buttons && event.pointerType !== 'touch') pick(event, false);
			return;
		}
		if (event.pointerId !== drag.id) return;
		const dx = event.clientX - drag.x,
			dy = event.clientY - drag.y;
		if (!turning && Math.hypot(dx, dy) < 4) return;
		turning = true;
		orientation = rotate(
			drag.start,
			(dx * 180) / Math.max(18 * rem, grid.width * rem),
			(-dy * 70) / Math.max(12 * rem, height)
		);
	}

	function endTurn(event: PointerEvent) {
		if (drag?.id !== event.pointerId) return;
		if (!turning && event.type === 'pointerup') pick(event, true);
		drag = undefined;
		turning = false;
	}

	// Keep the full region visible on shallow maps and allow for high latitudes globally.
	const scale = $derived(
		home?.width === 360 && grid.width && grid.height
			? Math.min(1, grid.height / (grid.width * 0.7 * perspective.compression))
			: 1
	);
	$effect(() => {
		const bounds = home;
		const pitch = perspective.pitch;
		if (bounds && grid.width > 0 && grid.height > 0) untrack(() => maps.layout(bounds, pitch));
	});

	function reset() {
		cursor = undefined;
		pinMode = 'free';
		maps.reset();
	}

	function select(location: Place, click: boolean) {
		if ((pinned && !click) || (placing && !click)) return;
		cursor = location;
		if (click) pinMode = 'pinned';
	}

	function key(event: KeyboardEvent) {
		if (!place || event.ctrlKey || event.metaKey) return;
		if (stacked && event.shiftKey && event.key.startsWith('Arrow')) {
			event.preventDefault();
			orientation = rotate(
				angle,
				event.key === 'ArrowLeft' ? -5 : event.key === 'ArrowRight' ? 5 : 0,
				event.key === 'ArrowUp' ? 3 : event.key === 'ArrowDown' ? -3 : 0
			);
			return;
		}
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

<svelte:window onkeydown={escape} />
<section aria-label="Forecast comparison">
	<header>
		<button onclick={close} aria-label="Back to single map">← Map</button>
		<div class="modes" role="group" aria-label="Map layout">
			<button aria-pressed={!stack} onclick={() => layout(false)}>Grid</button>
			<button aria-pressed={stack} onclick={() => layout(true)}>Stack</button>
		</div>
		{@render choices()}
		{#if blends && climate}
			<button aria-pressed={anomaly} onclick={toggleDifferences}>vs. climatology</button>
		{/if}
		{#if home && place && planes.length}
			<button
				class="point-toggle"
				aria-expanded={showPoint}
				aria-pressed={showPoint}
				onclick={() => (showPoint = !showPoint)}
			>
				{showPoint ? 'Show maps' : 'Point chart'}
			</button>
		{/if}
		{#if stacked}
			<div class="orientation">
				<span>Drag to rotate</span>
				<button
					aria-label="Reset stack orientation"
					title="Reset stack orientation"
					onclick={() => (orientation = undefined)}
				>
					↺ Reset angle
				</button>
			</div>
		{/if}
		<MapSettings {region} {area} bind:level bind:borders bind:labels />
	</header>
	{#if home && place && planes.length}
		<div class="workspace" class:showPoint bind:this={workspace}>
			<aside class:enlarged style:--point-width={panelWidth ? panelWidth / rem + 'rem' : null}>
				<PointPanel
					{dailyRain}
					{rem}
					{planes}
					{place}
					{indices}
					{readings}
					{values}
					time={timeline}
					choose={choosePeriod}
					summary={summary ? result : undefined}
					threshold={summary && active !== 'Range' ? threshold : undefined}
					{pinned}
					{placing}
					offscreen={pinned && !marker}
					pin={changePin}
					recenter={() => {
						showPoint = false;
						maps.moveTo(place!);
					}}
					expanded={enlarged}
					toggle={() => (enlarged = !enlarged)}
				/>
				<div class="nav">
					<Navigator {home} {place} {bounds} {maps} {zoom} {reset} />
				</div>
			</aside>
			<PaneResizer
				bind:size={() => panelWidth, resizePanel}
				pane="before"
				available={() => workspace?.clientWidth ?? 0}
				limits={panelLimits}
				label="Resize the point panel"
				storageKey="forecast.pointWidth"
			/>
			<div class="field">
				<div class="tools">
					<strong>{title}</strong>
					{#if blends}
						<div class="modes">
							<button aria-pressed={!timeline.cumulative} onclick={() => setCumulative(false)}>
								During {timeline.unit}
							</button>
							<button aria-pressed={timeline.cumulative} onclick={() => setCumulative(true)}>
								By date
							</button>
						</div>
					{/if}
					<div class="legend">
						{#if anomaly}<span>−40</span><i class="delta" style:background={deltaGradient()}
							></i><span>+40 pp</span><span>
								Climatology
							</span>{@render legend()}{:else}{@render legend()}{/if}
					</div>
				</div>
				<div
					class="map-space"
					class:orbit={stacked}
					class:turning
					role="group"
					aria-label="Comparison area"
					onpointerdown={startTurn}
					onpointermove={turn}
					onpointerup={endTurn}
					onpointercancel={endTurn}
					onlostpointercapture={endTurn}
					bind:clientWidth={width}
					bind:clientHeight={height}
				>
					<div
						class="planes"
						bind:this={group}
						style:--rotation={projection?.transform}
						style:--caption-offset="{projection?.captionOffset ?? 0}rem"
						style:--step="{projection?.step ?? 0}rem"
						style:--pin-order={shown.length + 1}
						class:stack={stacked}
						role="group"
						aria-label="Comparison maps"
						style:--columns={grid.columns}
						style:--w="{grid.width}rem"
						style:--gap="{grid.gap}rem"
						style:--caption="{grid.caption}rem"
						style:--h="{grid.height}rem"
					>
						<!-- Keep the camera and pin here, but release the extra WebGL contexts offstage. -->
						{#each onStage ? shown : [] as plane, i (i)}
							<div
								class="tile"
								style:top="{projection?.offset(i) ?? 0}rem"
								style:--order={shown.length - i}
								class:concealed={single && i !== planes.length}
							>
								<MapPlane
									hidden={single && i !== planes.length}
									hitGeometry={single && i === planes.length && !plane.onset
										? planes[0]?.onset?.geometry
										: undefined}
									areas={area?.geojson}
									places={places ?? undefined}
									{borders}
									{labels}
									{plane}
									{maps}
									{place}
									{marker}
									{displayMarker}
									{stacked}
									inset={perspective.inset}
									short={grid.height < 3.4}
									{scale}
									{placing}
									{pinned}
									bind:hit={hits[i]}
									reading={captionValue(i)}
									color={i < planes.length
										? sourceColor(timeline.kind === 'windows' ? 0 : i)
										: undefined}
									caption={i === planes.length ? diagnostic : undefined}
									{select}
									{key}
								/>
								{#if projection && displayMarker && i > 0}
									<span
										class="guide"
										aria-hidden="true"
										style:left="{displayMarker.x * grid.width}rem"
										style:bottom="{(1 - displayMarker.y) * 100}%"
									></span>
								{/if}
							</div>
						{/each}
					</div>
				</div>
				<footer>
					{#if summary}
						<MapKey
							sampled={!!sampleGrid}
							measure={active}
							{rain}
							{count}
							{cutoff}
							{units}
							{anomaly}
						/>
						{#if active === 'Range'}
							<div class="scale">
								<span>{rain ? 'mm' : 'pp'}</span>{#each bands.edges as edge, i}<span>
										<i style:background={bands.colours[i]}></i>{edge}{i === bands.edges.length - 1
											? '+'
											: ''}
									</span>{/each}
							</div>
						{:else}
							<label class="cutoff">
								≥ <select
									aria-label="Comparison threshold"
									value={cutoff}
									onchange={(e) => (cutoffs[cutoffKey] = Number(e.currentTarget.value))}
								>
									{#each options as value}<option {value}>{value}{units}</option>{/each}
								</select>
							</label>
							{#if active === 'Agreement'}
								<div class="counts">
									{#each bands.colours as color, i}<span>
											<i style:background={color}></i>{i}
										</span>{/each}
									{rain ? 'models' : 'blends'}
								</div>
							{:else}
								<div class="traces">
									{#each planes as source, i}
										<button
											aria-pressed={isolated === i}
											title={'Isolate ' + source.label}
											onclick={() => (solo = isolated === i ? null : i)}
										>
											<i style:background={sourceColor(i, true)}></i>{source.reference
												? 'Climatology'
												: source.label.replace('-level', '')}
										</button>
									{/each}
								</div>
							{/if}
						{/if}
					{:else}
						<span class="hint">
							{placing
								? 'Choose a point on any map'
								: stacked
									? 'Click to pin · Use the navigator to pan and zoom'
									: 'Click to pin · Drag to pan · Scroll to zoom'}
						</span>
					{/if}
					<span class="credit">
						Natural Earth{area && (borders || labels) ? ' · geoBoundaries' : ''}
					</span>
				</footer>
			</div>
		</div>
	{:else}<p role="status">{message}</p>{/if}
</section>

{#snippet diagnostic()}
	{@const action = single ? (stack ? 'Restore stack' : 'Restore grid') : 'Enlarge comparison map'}
	{#if anomaly}<strong>Blend range</strong>
	{:else}
		<div class="summary-control">
			<div role="group" aria-label="Comparison map" class="tabs modes">
				{#each measures as option}
					<button aria-pressed={measure === option} onclick={() => change(option)}>{option}</button>
				{/each}
			</div>
			<select
				aria-label="Comparison map"
				value={measure}
				onchange={(e) => change(e.currentTarget.value as Measure)}
			>
				{#each measures as option}<option>{option}</option>{/each}
			</select>
			<button
				class="detail"
				aria-label={action}
				title={action}
				onclick={() => (expanded = !expanded)}
			>
				<span aria-hidden="true">{single ? '↙' : '↗'}</span>
			</button>
		</div>
	{/if}
{/snippet}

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
	label,
	.legend,
	.counts,
	.counts span,
	.traces,
	.summary-control,
	.scale {
		display: flex;
		align-items: center;
		gap: 0.4rem;
	}
	header,
	.tools,
	footer,
	.traces {
		flex-wrap: wrap;
	}
	section {
		container: comparison / size;
	}
	header {
		position: relative;
		z-index: 2;
		padding: 0.44rem calc(3.15rem + var(--exit-space, 0rem)) 0.44rem 0.66rem;
		border-bottom: 0.0625rem solid var(--color-border-subtle);
		min-height: 2.86rem;
		flex: none;
	}
	.workspace {
		flex: 1;
		display: flex;
		min-height: 0;
	}
	aside {
		display: flex;
		flex-direction: column;
		flex: none;
		width: min(50%, var(--point-width, clamp(13.8rem, 25%, 20rem)));
		padding: 0.68rem 0.8rem;
		gap: 0.5rem;
		overflow: auto;
	}
	aside.enlarged {
		width: 50%;
	}
	.workspace > :global([role='separator']) {
		display: block;
	}
	.workspace > :global([role='separator'])::before {
		content: '';
		position: absolute;
		inset: 0;
		margin: auto;
		width: 0.36rem;
		height: 2.25rem;
		border-inline: 0.08rem solid var(--color-text-dim);
	}
	.workspace > :global([role='separator']:is(:hover, :focus-visible))::before {
		border-color: var(--color-accent);
	}
	.nav {
		flex: none;
		width: min(100%, 23ch);
		margin-inline: auto;
	}
	.nav :global(.overview) {
		max-height: 14cqh;
	}
	.field {
		flex: 1;
		min-width: 0;
		display: flex;
		flex-direction: column;
		background: var(--color-bg);
	}
	.tools,
	footer {
		padding: 0.36rem 0.68rem;
		flex: none;
		line-height: 1.3;
	}
	.tools {
		min-height: 2.65rem;
		font-size: 0.74rem;
	}
	.legend {
		margin-left: auto;
		flex-wrap: wrap;
		font-size: 0.67rem;
		color: var(--color-text-muted);
	}
	.legend:has(:global(.band-legend)) {
		justify-content: flex-end;
		flex: 1 1 14rem;
		max-width: 21rem;
	}
	.delta {
		width: 5rem;
		height: 0.43rem;
		border-radius: 0.3rem;
	}
	label {
		margin-left: auto;
		color: var(--color-text-muted);
	}
	.modes {
		gap: 0.14rem;
		flex-wrap: nowrap;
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
	.map-space {
		position: relative;
		isolation: isolate;
		flex: 1;
		display: flex;
		min-height: 0;
		contain: size;
		background:
			radial-gradient(var(--color-border-subtle) 0.035rem, transparent 0.05rem) center / 0.85rem
				0.85rem,
			var(--color-bg);
		border-radius: 0.55rem;
	}
	.planes {
		position: relative;
		display: flex;
		flex-wrap: wrap;
		justify-content: center;
		width: calc(var(--columns) * (var(--w) + var(--gap)) - var(--gap) + 0.1rem);
		flex: none;
		gap: var(--gap);
		margin: auto;
	}
	.orientation {
		display: flex;
		align-items: center;
		margin-left: auto;
		gap: 0.5rem;
		color: var(--color-text-muted);
		font-size: 0.74rem;
	}
	.orientation button {
		color: var(--color-accent);
	}
	@container comparison (max-width:56rem) {
		.orientation span {
			display: none;
		}
	}
	.orbit {
		overflow: clip;
		touch-action: none;
		user-select: none;
		cursor: grab;
	}
	.orbit.turning {
		cursor: grabbing;
	}
	.planes.stack {
		flex-flow: column nowrap;
		width: calc(var(--w) + var(--caption));
	}
	.stack .tile {
		position: relative;
		container-type: normal;
		width: 100%;
	}
	.guide {
		position: absolute;
		/* Paint after the receiving map at its depth, beneath every map above it. */
		z-index: var(--order);
		pointer-events: none;
		transform: translateX(-50%);
		margin-bottom: 0.54rem;
		height: max(0rem, calc(var(--step) - 1.08rem));
		border-left: 0.11rem dashed white;
		filter: drop-shadow(0 0 0.07rem black);
	}
	.stack .summary-control {
		flex: 0 1 auto;
		max-width: 100%;
	}
	.stack .summary-control .tabs {
		display: none;
	}
	.stack .summary-control select {
		display: block;
		min-width: 0;
	}
	.tile {
		container: tile / inline-size;
		width: var(--w);
	}
	.concealed {
		inset: 0 auto auto 0;
		position: absolute;
		visibility: hidden;
		pointer-events: none;
	}
	footer {
		position: relative;
		justify-content: space-between;
		font-size: 0.68rem;
		color: var(--color-text-muted);
		min-height: 2.65rem;
		gap: 0.32rem;
		container: map-key / inline-size;
	}
	.summary-control {
		gap: 0.13rem;
		min-width: 0;
		flex: 1;
	}
	.summary-control select {
		display: none;
	}
	.tabs {
		background: var(--color-surface-muted);
		border-radius: 0.36rem;
		padding: 0.12rem;
		gap: 0;
	}
	.tabs button,
	.traces button,
	.detail,
	select {
		padding: 0.25rem 0.34rem;
		font-size: 0.68rem;
	}
	.tabs button[aria-pressed='true'] {
		color: var(--color-accent-hover);
		background: var(--color-surface);
		box-shadow: 0 0.04rem 0.15rem #2222;
	}
	.detail {
		background: transparent;
		display: inline-flex;
		align-items: center;
		font-size: 0.86rem;
		color: var(--color-accent);
	}
	select {
		background: var(--color-surface);
		color: var(--color-text);
		font-weight: 600;
		border: 0.0625rem solid var(--color-border);
		border-radius: 0.34rem;
		min-width: 0;
	}
	.scale {
		gap: 0;
	}
	.scale span {
		min-width: 1.65rem;
		font-size: 0.62rem;
	}
	.scale i {
		display: block;
		height: 0.42rem;
		margin-bottom: 0.09rem;
	}
	.scale span:nth-child(2) i {
		border-radius: 0.24rem 0 0 0.24rem;
	}
	.scale span:last-child i {
		border-radius: 0 0.24rem 0.24rem 0;
	}
	.counts i,
	.traces i {
		height: 0.6rem;
		width: 0.82rem;
		border-radius: 0.18rem;
	}
	.counts span {
		gap: 0.16rem;
	}
	.traces {
		gap: 0.21rem;
		flex: 1;
		justify-content: flex-end;
	}
	.traces button {
		display: flex;
		align-items: center;
		gap: 0.25rem;
		color: var(--color-text);
		font-weight: 550;
		border: 0.0625rem solid var(--color-border);
		background: var(--color-surface);
	}
	.traces button[aria-pressed='true'] {
		background: #193447;
		color: white;
	}
	.traces i {
		height: 0.25rem;
	}
	.cutoff {
		margin: 0;
		color: var(--color-text);
		font-size: 0.78rem;
	}
	p {
		margin: auto;
	}
	.point-toggle {
		display: none;
	}
	@container tile (max-width:17.4rem) {
		.summary-control .tabs {
			display: none;
		}
		.summary-control select {
			display: block;
			max-width: 100%;
		}
	}
	@container tile (max-width:12rem) {
		.detail {
			display: none;
		}
		.summary-control select {
			padding-inline: 0.12rem;
			font-size: 0.65rem;
		}
	}
	@container comparison (max-width:60rem) {
		.credit {
			display: none;
		}
		.tools {
			gap: 0.3rem;
		}
		.tools button,
		header button {
			font-size: 0.72rem;
			padding: 0.32rem 0.4rem;
		}
		.hint {
			font-size: 0.64rem;
		}
	}
	@container comparison (max-height:33rem) {
		aside {
			padding: 0.48rem 0.6rem;
			gap: 0.3rem;
		}
		.nav {
			width: min(100%, 20ch);
		}
		.nav :global(.overview) {
			max-height: 12cqh;
		}
	}
	@container comparison (max-height:26rem) {
		.nav :global(.overview) {
			display: none;
		}
		.nav {
			width: 100%;
		}
		.tools,
		footer {
			padding-block: 0.2rem;
			min-height: 2.1rem;
		}
		.credit,
		.hint {
			display: none;
		}
	}
	@container comparison (max-width:44rem) or (max-height:23rem) {
		.workspace {
			flex-direction: column;
		}
		.workspace > :global([role='separator']) {
			display: none;
		}
		aside {
			order: 2;
			border: 0;
			border-top: 0.0625rem solid var(--color-border);
			width: 100%;
			flex: 0 0 auto;
			flex-direction: row;
			padding: 0.51rem 0.65rem;
			min-height: 9.4rem;
			overflow: visible;
		}
		aside.enlarged {
			width: 100%;
			min-height: 15rem;
		}
		.field {
			min-height: 0;
		}
		.nav {
			display: none;
		}
		.tools {
			min-height: 2.1rem;
		}
		.hint,
		.credit {
			display: none;
		}
		header,
		.tools,
		footer {
			padding-block: 0.25rem;
			gap: 0.2rem;
		}
		header {
			padding-left: 0.38rem;
		}
		.tools strong {
			font-size: 0.7rem;
		}
	}
	@container comparison ((max-width:44rem) and (max-height:36rem)) or (max-height:23rem) {
		.point-toggle {
			display: block;
		}
		.workspace {
			position: relative;
		}
		.workspace:not(.showPoint) aside {
			display: none;
		}
		.workspace.showPoint .field {
			visibility: hidden;
		}
		.workspace.showPoint aside {
			position: absolute;
			inset: 0;
			overflow: auto;
			flex-direction: column;
			min-height: 0;
			border: 0;
		}
		.workspace.showPoint .nav {
			display: block;
			width: 100%;
		}
		.workspace.showPoint .nav :global(.overview) {
			display: none;
		}
		.tools,
		footer {
			padding-block: 0.16rem;
		}
		.tools {
			min-height: 1.8rem;
		}
	}

	@container comparison (max-height:18rem) {
		.workspace.showPoint .nav {
			display: none;
		}
		.workspace.showPoint aside {
			padding: 0.25rem 0.42rem;
		}
		.tools,
		footer {
			min-height: 1.55rem;
			padding-block: 0.12rem;
		}
		header {
			min-height: 2.4rem;
			padding-block: 0.22rem;
		}
		.tools strong {
			font-size: 0.68rem;
		}
	}
	@container comparison (max-width:32rem) {
		.legend:has(:global(.band-legend)) {
			flex-basis: 100%;
			max-width: 100%;
		}
		.tools,
		footer {
			padding-inline: 0.4rem;
		}
		.tools .modes {
			margin-right: auto;
		}
		.traces button {
			font-size: 0.62rem;
			padding: 0.2rem;
		}
		.traces i {
			width: 0.55rem;
		}
		.scale {
			margin: auto;
		}
	}
</style>
