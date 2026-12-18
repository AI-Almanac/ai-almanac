<script lang="ts">
	import { sourceColor } from './diagnostics';
	import type { Timeline } from './fields';
	import { fmtProb } from '#lib/onset.js';
	import { rainfallReading } from '../rainfall-map/season-rainfall';

	type Props = {
		time: Timeline;
		tracks: (number | null)[][];
		names: string[];
		caps?: number[];
		reference?: number;
		choose: (i: number) => void;
		threshold?: number;
		enlarged: boolean;
		toggle: () => void;
		switchChart?: (rain: boolean) => void;
		daily?: {
			start: number;
			end: number;
			preview: (i: number | null) => void;
			message?: string;
		};
	};
	let {
		time,
		tracks,
		names,
		caps,
		reference,
		choose,
		threshold,
		enlarged,
		toggle,
		switchChart,
		daily
	}: Props = $props();
	let width = $state(0),
		height = $state(0);
	const rain = $derived(time.kind === 'rainfall');
	const title = $derived(
		daily
			? 'Daily rain · mm'
			: rain
				? 'Rainfall · mm'
				: time.cumulative
					? 'Onset since issue'
					: 'Chance by ' + time.unit
	);
	const bars = $derived(!rain && !time.cumulative);
	const values = $derived(tracks.flat().filter((n): n is number => n !== null));
	const peak = $derived(Math.max(threshold ?? 0, ...values, 0));
	const top = $derived(
		rain
			? Math.max(5, Math.ceil(peak / 5) * 5)
			: time.unit === 'day' && !time.cumulative
				? Math.min(1, Math.max(0.1, Math.ceil(peak * 10) / 10))
				: 1
	);
	const left = $derived(Math.max(23, Math.min(36, width * 0.148)));
	const n = $derived(time.steps.length);
	const stride = $derived(Math.max(1, width - left - (n > 5 ? 10 : 4)) / Math.max(n, 1));
	const bar = $derived(Math.min(14, (stride * 0.89) / Math.max(1, tracks.length)));
	const bottom = $derived(Math.max(12, height - 21));
	const x = (i: number) => left + (i + 0.5) * stride;
	const y = (value: number) => bottom - (value / top) * (bottom - 9);
	const description = $derived(
		[
			time.labels[time.index] ?? 'Outside the rainfall forecast',
			...tracks.map((row, i) => {
				const value = row[time.index];
				return (
					names[i] +
					' ' +
					(value == null
						? 'no data'
						: rain
							? rainfallReading(value, caps?.[i] ?? Infinity)
							: fmtProb(value))
				);
			})
		].join(', ')
	);

	function path(row: (number | null)[]) {
		return row
			.map((value, i) =>
				value == null ? '' : (row[i - 1] == null ? 'M' : 'L') + x(i) + ' ' + y(value)
			)
			.join(' ');
	}
	function tick(i: number) {
		if (!rain && time.unit === 'week') {
			if (time.cumulative)
				return i > 0 && stride < 38 ? time.labels[i].split(' ').at(-1) : time.labels[i].slice(3);
			return i === 4 ? 'Later' : 'W' + time.steps[i];
		}
		if (!rain && i === n - 1 && !time.cumulative) return 'Later';
		return (time.unit === 'day' ? 'D' : 'W') + time.steps[i];
	}
	function showTick(i: number) {
		if (i === 0 || i === n - 1) return true;
		if (n <= 5 && (!time.cumulative || stride >= 36)) return true;
		const hop = Math.ceil(26 / stride);
		return i % hop === 0 && i + hop <= n - 1;
	}
	function at(event: PointerEvent & { currentTarget: HTMLDivElement }, preview = false) {
		const pos = event.clientX - event.currentTarget.getBoundingClientRect().left;
		const i = Math.max(0, Math.min(n - 1, Math.floor((pos - left) / stride)));
		if (preview) daily?.preview(i);
		else if (n && (i !== time.index || event.type === 'pointerdown')) choose(i);
	}
	function key(event: KeyboardEvent) {
		const i = time.index;
		const steps: Record<string, number> = {
			ArrowRight: i + 1,
			ArrowUp: i + 1,
			ArrowLeft: i - 1,
			ArrowDown: i - 1,
			Home: 0,
			End: n - 1
		};
		if (!Object.hasOwn(steps, event.key) || !n) return;
		event.preventDefault();
		choose(Math.min(n - 1, Math.max(0, steps[event.key])));
	}
</script>

<div class="chart">
	<div class="heading">
		{#if switchChart}
			<select
				aria-label="Point chart series"
				value={daily ? 'rain' : 'chance'}
				onchange={(event) => switchChart?.(event.currentTarget.value === 'rain')}
			>
				<option value="chance">{daily ? 'Onset' : title}</option>
				<option value="rain">Daily rain · mm</option>
			</select>
		{:else}
			<strong>{title}</strong>
		{/if}
		{#if daily}
			<span class="date">{time.labels[time.index] ?? ''}</span>
		{/if}
		<button
			onclick={toggle}
			aria-label={enlarged
				? daily
					? 'Restore rainfall chart size'
					: 'Restore chart size'
				: daily
					? 'Enlarge rainfall chart'
					: 'Enlarge chart'}
			title={enlarged
				? daily
					? 'Restore rainfall chart size'
					: 'Restore chart size'
				: daily
					? 'Enlarge rainfall chart'
					: 'Enlarge chart'}
			aria-expanded={enlarged}
		>
			<span aria-hidden="true">{enlarged ? '↙' : '↗'}</span>
		</button>
	</div>
	<div
		class="plot"
		role="slider"
		aria-label={daily ? 'Rainfall forecast day' : 'Choose forecast period'}
		tabindex="0"
		aria-valuemin="1"
		aria-valuemax={Math.max(1, n)}
		aria-valuenow={Math.max(1, time.index + 1)}
		aria-valuetext={description}
		bind:clientWidth={width}
		bind:clientHeight={height}
		onkeydown={key}
		onpointerdown={(e) => {
			if (e.button === 0) {
				e.currentTarget.setPointerCapture(e.pointerId);
				at(e);
			}
		}}
		onpointermove={(e) => {
			if (e.currentTarget.hasPointerCapture(e.pointerId)) at(e);
			else if (daily && e.pointerType === 'mouse') at(e, true);
		}}
		onpointerleave={() => daily?.preview(null)}
	>
		{#if values.length && width && height}
			{@const start = daily?.start ?? time.index}
			{@const end = daily?.end ?? time.index + 1}
			<svg aria-hidden="true" viewBox={'0 0 ' + width + ' ' + height}>
				{#if end > start && start >= 0}
					<rect
						x={left + stride * start}
						y="1"
						width={stride * (end - start)}
						height={bottom + 2}
						rx="3"
						fill="var(--color-accent-soft)"
					/>
				{/if}
				{#if daily && time.index >= 0}<line
						x1={x(time.index)}
						x2={x(time.index)}
						y1="5"
						y2={bottom}
						stroke="var(--color-text-muted)"
						stroke-dasharray="2 2"
					/>{/if}
				{#each height > 140 ? [0, 0.25, 0.5, 0.75, 1] : [0, 0.5, 1] as share}
					<line
						x1={left}
						y1={y(share * top)}
						x2={width - 3}
						y2={y(share * top)}
						stroke="var(--color-border-subtle)"
					/>
					<text x={left - 4} y={y(share * top) + 3} text-anchor="end">
						{+(share * top * (rain ? 1 : 100)).toFixed(1)}{!rain && share === 1 ? '%' : ''}
					</text>
				{/each}
				{#if bars}<line
						x1={left + (n - 1) * stride}
						x2={left + (n - 1) * stride}
						y1="6"
						y2={bottom}
						stroke="currentColor"
						stroke-opacity=".45"
						stroke-dasharray="2 3"
					/>{/if}
				{#each time.steps as step, i}
					{#if showTick(i)}<text
							x={x(i)}
							y={bottom + 16}
							text-anchor="middle"
							class:active={i === time.index}
						>
							{tick(i)}
						</text>{/if}
				{/each}
				{#each tracks as row, m}
					{@const color = sourceColor(daily ? m + 3 : m)}
					{#if !bars}<path
							d={path(row)}
							stroke={color}
							stroke-width="1.9"
							fill="none"
							stroke-dasharray={m === reference ? '4 3' : undefined}
							stroke-linejoin="round"
						/>{/if}
					{#each row as v, i}
						{#if v != null}
							{#if bars}
								{@const cx = x(i) + (m - (tracks.length - 1) / 2) * bar}
								<rect
									x={cx - bar * 0.43}
									y={y(v)}
									width={bar * 0.86}
									height={bottom - y(v)}
									fill={color}
									opacity={time.index === i ? 1 : 0.79}
									rx={Math.min(1.2, bar / 5)}
								/>
								{#if enlarged && bar >= 13 && height > 110}<text
										x={cx}
										y={Math.max(9, y(v) - 3)}
										text-anchor="middle"
									>
										{Math.round(100 * v)}
									</text>{/if}
							{:else}
								<circle
									cx={x(i)}
									cy={y(v)}
									r={time.index === i ? 3.8 : daily && stride < 12 ? 1.2 : n > 36 ? 1 : 2.4}
									fill={color}
									stroke="var(--color-surface)"
									stroke-width={time.index === i ? 1.3 : daily && stride < 12 ? 0 : 0.7}
								/>
							{/if}
						{/if}
					{/each}
				{/each}
				{#if threshold != null}<line
						x1={left}
						x2={width - 3}
						y1={y(threshold)}
						y2={y(threshold)}
						stroke="var(--color-text)"
						stroke-dasharray="4 3"
					/>{/if}
			</svg>
		{:else}
			<p>{daily?.message ?? (n ? 'Choose a point with forecast data' : 'No forecast periods')}</p>
		{/if}
	</div>
</div>

<style>
	.chart,
	.plot {
		display: flex;
		flex-direction: column;
		flex: 1;
		min-height: 0;
		min-width: 0;
	}
	.chart {
		font-size: 0.78rem;
		gap: 0.17rem;
		container-type: inline-size;
	}
	.heading {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.25rem;
	}
	select {
		font: inherit;
		font-weight: 650;
		background: var(--color-surface-muted);
		color: var(--color-accent);
		padding: 0.19rem;
		border-radius: 0.3rem;
		min-width: 0;
		cursor: pointer;
	}
	.date {
		margin-left: auto;
		white-space: nowrap;
		color: var(--color-text-muted);
		font-size: 0.68rem;
	}
	button {
		font-size: 0.95rem;
		line-height: 1;
		min-width: 1.65rem;
		min-height: 1.65rem;
		display: flex;
		align-items: center;
		justify-content: center;
		color: var(--color-accent);
		cursor: pointer;
		padding: 0.28rem;
		border-radius: 0.3rem;
	}
	button:hover {
		background: var(--color-accent-soft);
	}
	.plot {
		position: relative;
		touch-action: none;
		cursor: ew-resize;
		min-height: 0;
	}
	svg {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		overflow: visible;
		user-select: none;
	}
	text {
		font-size: 0.65rem;
		fill: var(--color-text-muted);
	}
	.active {
		font-weight: 750;
		fill: var(--color-accent);
	}
	p {
		margin: auto;
		text-align: center;
		font-size: 0.69rem;
		color: var(--color-text-muted);
	}
	@container (max-width:12rem) {
		text {
			font-size: 0.55rem;
		}
		.heading {
			font-size: 0.7rem;
		}
	}
</style>
