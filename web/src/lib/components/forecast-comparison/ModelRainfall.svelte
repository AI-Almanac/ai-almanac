<script lang="ts">
	import { modelDisplayName } from '#lib/model-names.js';
	import { rainfallReading } from '../rainfall-map/season-rainfall';
	import { sourceColor } from './diagnostics';
	import { dailyAxis, rainAtPoint, rainWindow, type DailyRain, type Timeline } from './fields';
	import type { Place } from './viewport';
	import PointChart from './PointChart.svelte';

	type Props = {
		rain: DailyRain;
		time: Timeline;
		place: Place;
		choose: (i: number) => void;
		expanded: boolean;
		toggle: () => void;
		switchChart?: (rain: boolean) => void;
	};
	let { rain, time, place, choose, expanded, toggle, switchChart }: Props = $props();
	$effect(() => {
		for (const model of rain.models) model.load();
	});
	const names = $derived(rain.models.map((m) => modelDisplayName(m.source.model_id)));
	const axis = $derived(dailyAxis(rain));
	const highlight = $derived(rainWindow(time, axis.steps.length));
	const tracks = $derived(rain.models.map((m) => rainAtPoint(m.frames, place, axis.steps)));
	const caps = $derived(rain.models.map((m) => m.frames?.descriptor.encoding.max ?? Infinity));
	let preview = $state<number | null>(null);
	let selected = $state<number | null>(null);
	const index = $derived(
		preview ??
			(selected != null && selected < axis.steps.length && highlight.period(selected) === time.index
				? selected
				: highlight.focus)
	);
	const message = $derived(
		rain.models.some((m) => m.frames === undefined)
			? 'Loading daily rainfall…'
			: axis.steps.length
				? 'No rainfall data at this point'
				: 'No daily rainfall for this issue'
	);
	function selectDay(i: number) {
		preview = null;
		selected = i;
		const period = highlight.period(i);
		if (period !== time.index) choose(period);
	}
</script>

<div class="rain" class:compact={!!switchChart}>
	<PointChart
		{tracks}
		{names}
		{caps}
		time={{ ...axis, index, kind: 'rainfall', unit: 'day', cumulative: false }}
		daily={{
			start: highlight.start,
			end: highlight.end,
			preview: (day) => (preview = day),
			message
		}}
		choose={selectDay}
		enlarged={expanded}
		{toggle}
		{switchChart}
	/>
	<div class="models" aria-label="Rainfall by model" role="group">
		{#each names as name, i}
			{@const value = tracks[i][index]}
			{@const reading =
				value == null
					? rain.models[i].frames === undefined
						? '…'
						: '—'
					: rainfallReading(value, caps[i])}
			<span class="model" title={name + ' · ' + reading}>
				<span class="name">
					<i style:background={sourceColor(i + 3)}></i>{name === 'GraphCast Operational' &&
					!names.includes('GraphCast') &&
					!expanded
						? 'GraphCast'
						: name}
				</span>
				<b>{reading}</b>
			</span>
		{/each}
	</div>
</div>

<style>
	.rain {
		min-height: 0;
		flex: 1 1 2.4rem;
		display: flex;
		flex-direction: column;
		border-top: 0.0625rem solid var(--color-border-subtle);
		padding-top: 0.3rem;
		gap: 0.24rem;
		container: rain / inline-size;
	}
	.compact {
		border: 0;
		padding: 0;
	}
	.models {
		display: flex;
		flex-wrap: wrap;
		gap: 0.26rem;
		justify-content: space-between;
		font-size: 0.66rem;
		line-height: 1.3;
	}
	.model {
		flex: 1 1 2.8rem;
		min-width: 0;
		display: flex;
		flex-direction: column;
	}
	.model:last-child {
		flex-grow: 1.6;
	}
	.name {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--color-text-muted);
	}
	i {
		display: inline-block;
		width: 0.51rem;
		height: 0.16rem;
		vertical-align: middle;
		margin-right: 0.18rem;
		border-radius: 1rem;
	}
	.model b {
		white-space: nowrap;
	}
	@container rain (max-width:12rem) {
		.models {
			font-size: 0.62rem;
		}
	}
</style>
