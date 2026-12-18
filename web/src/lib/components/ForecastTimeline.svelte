<script lang="ts">
	import type { PlaybackRange } from '#lib/map-fields/playback.svelte.js';

	let {
		steps,
		index,
		unit,
		valueText,
		select,
		pause,
		disabled = false,
		loop,
		onloop,
		describe,
		laterIndex
	}: {
		steps: number[];
		index: number;
		unit: 'day' | 'week';
		valueText: string;
		select: (i: number) => void;
		pause: () => void;
		disabled?: boolean;
		loop: PlaybackRange | null;
		onloop: (range: PlaybackRange) => void;
		describe: (step: number, edge?: Edge) => string;
		laterIndex?: number;
	} = $props();

	const count = $derived(steps.length);
	const label = $derived('Forecast ' + unit);
	let playhead: HTMLInputElement;
	const trimmed = $derived(loop && (loop.start !== 0 || loop.end !== count - 1));
	const duration = $derived(loop ? loop.end - loop.start + 1 : 0);
	const durationText = $derived(
		duration + ' ' + (loop && loop.end === laterIndex ? 'windows' : unit + 's')
	);

	function resetRange() {
		pause();
		onloop({ start: 0, end: count - 1 });
		select(0);
		playhead.focus({ preventScroll: true });
	}

	type Edge = keyof PlaybackRange;
	const edges: Edge[] = ['start', 'end'];
	let drag: { id: number; x: number; edge: Edge; index: number; spacing: number } | null = null;

	function changeEdge(edge: Edge, next: number) {
		if (!loop || disabled) return;
		const low = edge === 'start' ? 0 : loop.start + 1;
		const high = edge === 'end' ? count - 1 : loop.end - 1;
		const value = Math.max(low, Math.min(high, next));
		if (value !== loop[edge]) onloop({ ...loop, [edge]: value });
		return edge === 'start' ? value : loop.start;
	}

	function grab(event: PointerEvent & { currentTarget: HTMLElement }, edge: Edge) {
		if (!loop || disabled || event.button !== 0 || drag) return;
		pause();
		event.currentTarget.setPointerCapture(event.pointerId);
		drag = {
			id: event.pointerId,
			x: event.clientX,
			edge,
			index: loop[edge],
			spacing: event.currentTarget.parentElement!.getBoundingClientRect().width / (count - 1)
		};
	}

	function move(event: PointerEvent, edge: Edge) {
		if (!drag || drag.id !== event.pointerId || !drag.spacing) return;
		const delta = Math.round((event.clientX - drag.x) / drag.spacing);
		changeEdge(edge, drag.index + delta);
	}

	function release(event: PointerEvent) {
		if (event.pointerId !== drag?.id) return;
		if (loop && !disabled && loop[drag.edge] !== drag.index) select(loop.start);
		drag = null;
	}

	function adjust(event: KeyboardEvent, edge: Edge) {
		if (!loop || disabled) return;
		const value = loop[edge];
		const keys: Record<string, number> = {
			ArrowLeft: value - 1,
			ArrowDown: value - 1,
			ArrowRight: value + 1,
			ArrowUp: value + 1,
			Home: 0,
			End: count - 1,
			PageDown: value - 5,
			PageUp: value + 5
		};
		if (!Object.hasOwn(keys, event.key)) return;
		event.preventDefault();
		pause();
		const start = changeEdge(edge, keys[event.key]);
		if (start !== undefined) select(start);
	}
	// How far along a timeline step i sits, from 0 to 1. The track's CSS
	// turns it into a position under the slider thumb's centre, which a range
	// input puts at the start when it has a single value.
	function timelineFraction(i: number, n: number): number {
		return n > 1 ? Math.max(0, i) / (n - 1) : 0;
	}

	interface TimelineTrack {
		width: number;
		thumb: number;
		current: number;
		count: number;
	}

	// The step under a tap at x on a slider track, or null when the tap
	// lands on the thumb itself. Touch Safari never jumps on a track tap.
	function tappedIndex(x: number, track: TimelineTrack): number | null {
		const travel = Math.max(1, track.width - track.thumb);
		const thumbCentre = track.thumb / 2 + timelineFraction(track.current, track.count) * travel;
		if (Math.abs(x - thumbCentre) <= track.thumb / 2) return null;
		const fraction = Math.min(1, Math.max(0, (x - track.thumb / 2) / travel));
		return Math.round(fraction * Math.max(0, track.count - 1));
	}

	// Any press on the slider stops playback, even one that leaves its value as is.
	function pressTimeline(e: PointerEvent & { currentTarget: HTMLInputElement }) {
		pause();
		const slider = e.currentTarget;
		const box = slider.getBoundingClientRect();
		const tapped = tappedIndex(e.clientX - box.left, {
			width: box.width,
			thumb: box.height,
			current: slider.valueAsNumber,
			count: Number(slider.max) + 1
		});
		if (tapped !== null) select(tapped);
	}
</script>

<div
	class="timeline"
	style:--played={timelineFraction(index, count)}
	style:--first={timelineFraction(loop?.start ?? 0, count)}
	style:--last={timelineFraction(loop?.end ?? 0, count)}
>
	<div class="timeline-rail">
		<div class="extent"></div>
		<div class="progress"></div>
		{#each { length: count } as _, i (i)}
			<span
				class="timeline-tick"
				class:in-range={loop && i >= loop.start && i <= loop.end}
				style:--at={timelineFraction(i, count)}
			></span>
		{/each}
		{#if loop && count > 2}
			{#each edges as edge (edge)}
				{@const start = edge === 'start'}
				{@const value = loop[edge]}
				<div
					class="grip"
					class:start
					role="slider"
					tabindex={disabled ? -1 : 0}
					aria-label={label + ' loop ' + edge}
					aria-disabled={disabled}
					aria-valuemin={start ? 0 : loop.start + 1}
					aria-valuemax={start ? loop.end - 1 : count - 1}
					aria-valuenow={value}
					aria-valuetext={describe(steps[value])}
					title={'Drag to set loop ' + edge + ' · ' + describe(steps[value])}
					onpointerdown={(e) => grab(e, edge)}
					onpointermove={(e) => move(e, edge)}
					onlostpointercapture={release}
					onkeydown={(e) => adjust(e, edge)}
				></div>
			{/each}
		{/if}
	</div>
	<input
		bind:this={playhead}
		class="timeline-slider"
		type="range"
		min="0"
		max={Math.max(0, count - 1)}
		value={Math.max(0, index)}
		disabled={count < 2 || disabled}
		aria-label={label}
		aria-valuetext={valueText}
		onpointerdown={pressTimeline}
		oninput={(e) => select(e.currentTarget.valueAsNumber)}
	/>

	{#if loop && trimmed}
		<div class="readout selection">
			<span>{describe(steps[loop.start], 'start')} – {describe(steps[loop.end], 'end')}</span>
			<strong>{durationText}</strong>
			<button
				type="button"
				class="reset"
				{disabled}
				aria-label="Reset to full rollout"
				title="Reset to full rollout"
				onclick={resetRange}
			>
				<span aria-hidden="true">↺</span><span class="reset-label">Full range</span>
			</button>
		</div>
	{:else if unit === 'week' && count > 1}
		<div class="readout weeks">
			{#each steps as step, i (step)}
				{@const period = describe(step)}
				{@const caption = i === laterIndex ? 'Later' : period + ' · Week ' + step}
				<button
					type="button"
					aria-label={caption}
					title={caption}
					aria-pressed={i === index}
					style:--at={timelineFraction(i, count)}
					{disabled}
					onclick={() => select(i)}
				>
					<span class="week-date">{period}</span>
					<span class="week-no">{i === laterIndex ? 'Later' : 'W' + step}</span>
				</button>
			{/each}
		</div>
	{:else if loop}
		<div class="readout ends">
			<span>{describe(steps[0])}</span><strong>{durationText}</strong>
			<span>{describe(steps[count - 1])}</span>
		</div>
	{/if}
</div>

<style>
	.timeline {
		--thumb: 1rem;
		--rail-top: 0.6rem;
		--rail-height: 0.25rem;
		container: timeline / inline-size;
		position: relative;
		flex: 1 1 auto;
		min-width: 0;
		height: 2.5rem;
		margin-inline: 1rem;
	}

	.timeline-rail {
		position: absolute;
		left: calc(var(--thumb) / 2);
		right: calc(var(--thumb) / 2);
		pointer-events: none;
		top: var(--rail-top);
		height: var(--rail-height);
		border-radius: 10rem;
		background: var(--color-surface-muted);
	}

	.extent,
	.progress {
		position: absolute;
		inset-block: 0;
		left: calc(var(--first) * 100%);
		border-radius: inherit;
	}
	.extent {
		width: calc((var(--last) - var(--first)) * 100%);
		background: var(--color-accent-border);
		box-shadow: 0 0 0 0.14rem var(--color-accent-soft);
	}
	.progress {
		width: calc((clamp(var(--first), var(--played), var(--last)) - var(--first)) * 100%);
		background: var(--color-accent);
	}

	.timeline-tick {
		position: absolute;
		top: 50%;
		left: calc(var(--at) * 100%);
		width: 0.125rem;
		height: 0.5rem;
		border-radius: 10rem;
		background: var(--color-text-dim);
		opacity: 0.55;
		transform: translate(-50%, -50%);
	}

	.timeline-tick.in-range {
		background: var(--color-accent);
		opacity: 1;
	}

	.timeline-slider {
		position: absolute;
		left: 0;
		right: 0;
		top: calc(var(--rail-top) + var(--rail-height) / 2 - var(--thumb) / 2);
		height: var(--thumb);
		margin: 0;
		background: transparent;
		appearance: none;
		cursor: pointer;
	}

	.timeline-slider:focus-visible {
		--thumb-shadow: 0 0 0 0.1875rem var(--color-accent-border);
		outline: none;
	}

	.timeline-slider::-webkit-slider-runnable-track {
		height: var(--thumb);
		background: transparent;
	}

	.timeline-slider::-moz-range-track {
		background: transparent;
	}

	.timeline-slider::-webkit-slider-thumb {
		box-sizing: border-box;
		width: var(--thumb);
		height: var(--thumb);
		border: 0.125rem solid var(--color-accent);
		border-radius: 50%;
		background: var(--color-surface-raised);
		box-shadow: var(--thumb-shadow, 0 0.0625rem 0.1875rem rgba(31, 26, 18, 0.3));
		appearance: none;
	}

	.timeline-slider::-moz-range-thumb {
		box-sizing: border-box;
		width: var(--thumb);
		height: var(--thumb);
		border: 0.125rem solid var(--color-accent);
		border-radius: 50%;
		background: var(--color-surface-raised);
		box-shadow: var(--thumb-shadow, 0 0.0625rem 0.1875rem rgba(31, 26, 18, 0.3));
	}

	/* Forced colors drop box-shadows, which carry the thumb's focus ring. */
	@media (forced-colors: active) {
		.timeline-slider:focus-visible {
			outline: 0.125rem solid Highlight;
			outline-offset: 0.125rem;
		}
	}

	.grip {
		position: absolute;
		top: 50%;
		left: calc(var(--last) * 100%);
		transform: translateY(-50%);
		width: 1.5rem;
		height: 1.55rem;
		display: flex;
		align-items: center;
		justify-content: center;
		z-index: 1;
		pointer-events: auto;
		cursor: ew-resize;
		touch-action: none;
		user-select: none;
		border-radius: 0.35rem;
	}
	.grip.start {
		left: calc(var(--first) * 100%);
		transform: translate(-100%, -50%);
	}
	.grip::before {
		content: '';
		width: 0.7rem;
		height: 1.2rem;
		background: var(--color-accent);
		border-radius: 0.15rem 0.32rem 0.32rem 0.15rem;
		box-shadow: 0 0.05rem 0.12rem rgb(31 26 18 / 0.2);
	}
	.grip.start::before {
		border-radius: 0.32rem 0.15rem 0.15rem 0.32rem;
	}
	.grip::after {
		content: '';
		position: absolute;
		width: 0.1rem;
		height: 0.62rem;
		background: white;
		border-radius: 1rem;
	}
	.grip:hover::before,
	.grip:active::before {
		background: var(--color-accent-hover);
	}
	.grip:focus-visible,
	.readout button:focus-visible {
		outline: 0.13rem solid var(--color-accent);
		outline-offset: 0.06rem;
	}
	.readout {
		position: absolute;
		inset: auto -0.25rem 0;
		display: flex;
		align-items: center;
		height: 1.15rem;
		gap: var(--space-2);
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
		font-weight: 600;
		font-variant-numeric: tabular-nums;
		line-height: 1;
		white-space: nowrap;
	}
	.readout strong {
		color: var(--color-accent);
	}
	.ends {
		justify-content: space-between;
	}
	.selection {
		inset-inline: -1rem;
		justify-content: center;
	}
	.readout button {
		display: inline-flex;
		gap: var(--space-1);
		align-items: center;
		padding: 0.18rem 0.25rem;
		border-radius: 0.25rem;
		cursor: pointer;
	}
	.readout button:disabled {
		cursor: default;
		opacity: 0.55;
	}
	.readout button:hover:not(:disabled),
	.weeks button[aria-pressed='true'] {
		background: var(--color-accent-light);
		color: var(--color-accent);
	}
	.weeks button {
		position: absolute;
		left: calc(var(--at) * 100%);
		transform: translateX(calc(var(--at) * -100%));
	}
	.week-no {
		display: none;
	}
	.reset {
		color: var(--color-accent);
	}
	.reset [aria-hidden] {
		font-size: 1rem;
	}

	@container timeline (max-width: 33rem) {
		.week-date {
			display: none;
		}
		.week-no {
			display: inline;
		}
	}
	@container timeline (max-width: 15rem) {
		.selection strong {
			display: none;
		}
		.weeks {
			inset-inline: -1rem;
			justify-content: space-between;
			gap: 0;
		}
		.weeks button {
			position: static;
			transform: none;
			padding-inline: 0.12rem;
		}
	}
	@container timeline (max-width: 12rem) {
		.ends strong,
		.reset-label {
			display: none;
		}
		.readout {
			gap: 0.15rem;
		}
	}
	@container timeline (max-width: 9rem) {
		.ends {
			inset-inline: -1rem;
		}
		.timeline-tick {
			display: none;
		}
	}
</style>
