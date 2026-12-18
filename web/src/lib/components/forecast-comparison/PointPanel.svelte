<script lang="ts">
	import { formatLatLon } from '#lib/geo/coordinates.js';
	import { fmtProb } from '#lib/onset.js';
	import { chance, pointSeries, type DailyRain, type Plane, type Timeline } from './fields';
	import { passes, sourceColor } from './diagnostics';
	import type { Place } from './viewport';
	import PointChart from './PointChart.svelte';
	import ModelRainfall from './ModelRainfall.svelte';

	type Props = {
		planes: Plane[];
		dailyRain?: DailyRain;
		rem: number;
		time: Timeline;
		place: Place;
		indices: (number | undefined)[];
		choose: (index: number) => void;
		values: (number | null)[];
		readings: string[];
		pinned: boolean;
		placing: boolean;
		offscreen: boolean;
		pin: () => void;
		recenter: () => void;
		summary?: string;
		threshold?: number;
		expanded: boolean;
		toggle: () => void;
	};
	let {
		planes,
		dailyRain,
		rem,
		time,
		place,
		indices,
		choose,
		values,
		readings,
		pinned,
		placing,
		offscreen,
		pin,
		recenter,
		summary,
		threshold,
		expanded,
		toggle
	}: Props = $props();
	let chartHeight = $state(0);
	let showRain = $state(false);
	const compact = $derived(!!dailyRain && chartHeight < 17 * rem);
	const switchChart = $derived(compact ? (rain: boolean) => (showRain = rain) : undefined);
	const windows = $derived(time.kind === 'windows');
	const tracks = $derived(
		(windows ? planes.slice(0, 1) : planes).map((p, i) => pointSeries(p, place, indices[i], time))
	);
	const label = $derived(time.labels[time.index] ?? '');
	const both = $derived(time.kind === 'blends' && label !== 'Later');
	function other(i: number) {
		const index = indices[i];
		const row = index === undefined ? null : planes[i].onset?.rows[index];
		const val = row ? chance(row, time.index, !time.cumulative) : null;
		return val == null ? '—' : fmtProb(val);
	}
	const action = $derived(pinned ? 'Unpin location' : placing ? 'Cancel pin' : 'Pin location');
</script>

<section aria-label="Selected point" class:expanded>
	<div class="details">
		<div class="location">
			<strong>
				<svg
					width="1em"
					height="1em"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					aria-hidden="true"
				>
					<path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0Z" /><circle
						cx="12"
						cy="10"
						r="2.7"
					/>
				</svg>{formatLatLon(place.lat, place.lon)}
			</strong>
			<button aria-label={action} aria-pressed={pinned || placing} title={action} onclick={pin}>
				{pinned ? 'Unpin' : placing ? 'Cancel' : 'Pin'}
			</button>
		</div>
		{#if offscreen}<button class="return" onclick={recenter}>Show pin on map</button>
		{:else if placing}<div class="instruction">Select a location on any map</div>{/if}
		<div class="readings" class:both>
			<div class="row labels">
				<span>{windows ? 'Windows' : label}</span>
				{#if both}<span class="other">{time.cumulative ? 'During' : 'By date'}</span>{/if}
				<span>
					{time.kind === 'rainfall'
						? 'Rainfall'
						: windows
							? 'Chance'
							: time.cumulative
								? 'By date'
								: 'During'}
				</span>
			</div>
			{#each planes as plane, i}
				<div class="row" class:selected={windows && plane.selected}>
					<span title={plane.label} class="name">
						<i style:background={sourceColor(windows ? 0 : i)}></i>{plane.reference
							? 'Climatology'
							: plane.label}
					</span>
					{#if both}<span class="other">{other(i)}</span>{/if}
					<b>
						{#if threshold != null && !plane.reference && values[i] != null && passes(values[i]!, threshold)}<span
								class="check"
							>
								✓
							</span>{/if}{readings[i]}
					</b>
				</div>
			{/each}
		</div>
		{#if summary}
			<div class="finding">
				<span>
					{threshold != null
						? '≥ ' + (time.kind === 'rainfall' ? threshold + ' mm' : fmtProb(threshold))
						: time.kind === 'rainfall'
							? 'Model range'
							: 'Blend range'}
				</span>
				<strong>{summary}</strong>
			</div>
		{/if}
	</div>
	<div class="chart" class:models={compact && showRain} bind:clientHeight={chartHeight}>
		{#if !compact || !showRain}
			<PointChart
				{switchChart}
				reference={planes.findIndex((p) => p.reference)}
				{time}
				{tracks}
				names={planes.map((p) => p.label)}
				caps={time.kind === 'rainfall'
					? planes.map((p) => p.series?.descriptor.encoding.max ?? Infinity)
					: undefined}
				{choose}
				{threshold}
				enlarged={expanded}
				{toggle}
			/>
		{/if}
		{#if dailyRain && (!compact || showRain) && chartHeight}
			<ModelRainfall rain={dailyRain} {time} {place} {choose} {expanded} {toggle} {switchChart} />
		{/if}
		{#if expanded && time.kind === 'blends' && (!dailyRain || chartHeight >= 21 * rem)}
			<small>
				Chances start after the issue date. Later covers onset beyond four weeks. Climatology may
				include earlier onset outside these windows.
			</small>
		{/if}
	</div>
</section>

<style>
	section,
	.details,
	.chart {
		display: flex;
		flex-direction: column;
		min-width: 0;
	}
	section {
		flex: 1;
		gap: 0.54rem;
		min-height: 0;
		container: point / inline-size;
	}
	.chart {
		flex: 1;
		min-height: 6.8rem;
		gap: 0.38rem;
	}
	.chart.models {
		min-height: 8.4rem;
	}
	.chart {
		padding-top: 0.4rem;
		border-top: 0.0625rem solid var(--color-border-subtle);
	}
	.location,
	.row,
	.finding,
	.location strong {
		display: flex;
		align-items: center;
		gap: 0.3rem;
	}
	.location,
	.finding {
		justify-content: space-between;
	}
	.location strong {
		font-size: 0.76rem;
		line-height: 1.2;
	}
	.location strong svg,
	.check {
		color: var(--color-accent);
	}
	.check {
		margin-right: 0.14rem;
	}
	button {
		font-weight: 650;
		font-size: 0.72rem;
		border-radius: 0.32rem;
		color: var(--color-accent);
		padding: 0.21rem 0.41rem;
		background: var(--color-surface-muted);
		cursor: pointer;
	}
	button:hover,
	button[aria-pressed='true'],
	.finding {
		background: var(--color-accent-soft);
		color: var(--color-accent-hover);
	}
	.instruction,
	.return {
		margin-top: 0.28rem;
		font-size: 0.71rem;
	}
	.row {
		font-size: 0.76rem;
		padding: 0.3rem 0;
		border-bottom: 0.0625rem solid var(--color-border-subtle);
		line-height: 1.25;
	}
	.row:last-child {
		border-bottom: 0;
	}
	.row > :first-child {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		white-space: nowrap;
		text-overflow: ellipsis;
	}
	.row > b,
	.row.labels > :last-child {
		white-space: nowrap;
		text-align: right;
	}
	.both .row > b,
	.both .labels > :last-child {
		min-width: 3.1rem;
	}
	.labels,
	.other,
	small {
		font-size: 0.68rem;
		color: var(--color-text-muted);
	}
	.labels {
		font-weight: 560;
	}
	.other {
		min-width: 2.6rem;
		text-align: right;
	}
	.selected {
		color: var(--color-accent);
		font-weight: 680;
	}
	i {
		display: inline-block;
		width: 0.59rem;
		aspect-ratio: 1;
		border-radius: 100%;
		margin-right: 0.33rem;
	}
	.finding {
		font-size: 0.73rem;
		padding: 0.24rem 0.42rem;
		border-radius: 0.34rem;
		margin-top: 0.2rem;
	}
	.finding strong {
		white-space: nowrap;
	}
	small {
		margin-top: 0.37rem;
		line-height: 1.4;
	}
	@container point (max-width:11.05rem) {
		.other {
			display: none;
		}
		.row {
			font-size: 0.71rem;
		}
		.location strong {
			font-size: 0.69rem;
		}
	}
	@container comparison (max-width:44rem) or (max-height:23rem) {
		section {
			flex-direction: row;
			gap: 0.7rem;
		}
		.details {
			flex: 1;
		}
		.chart {
			padding: 0;
			border: 0;
		}
	}
	@container comparison (max-width:29rem) {
		.location strong {
			font-size: 0.65rem;
		}
		.location strong svg,
		.other {
			display: none;
		}
		.row {
			font-size: 0.68rem;
			padding-block: 0.25rem;
		}
		.finding {
			font-size: 0.67rem;
			padding-inline: 0.25rem;
		}
		.both .row > b,
		.both .labels > :last-child {
			min-width: 0;
		}
	}
	@container comparison (max-width:44rem) or (max-height:23rem) {
		section.expanded .details {
			display: none;
		}
	}
	@container comparison (max-height:28rem) {
		.row {
			padding-block: 0.22rem;
		}
		section {
			gap: 0.3rem;
		}
		.chart {
			padding-top: 0.25rem;
			min-height: 6rem;
		}
	}
	@container point (max-width:15rem) {
		.both .row > b,
		.both .labels > :last-child {
			min-width: 2.5rem;
		}
		.both .other {
			min-width: 2.35rem;
		}
		.row {
			font-size: 0.7rem;
			gap: 0.22rem;
		}
		.location strong {
			font-size: 0.71rem;
		}
		.labels,
		.other {
			font-size: 0.64rem;
		}
		i {
			margin-right: 0.25rem;
			width: 0.46rem;
		}
	}
</style>
