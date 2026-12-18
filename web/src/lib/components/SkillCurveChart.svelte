<script lang="ts">
	/**
	 * A probabilistic skill score plotted against forecast lead time.
	 *
	 * Shared by the benchmarks results view and the blends page. Two properties
	 * are load-bearing for both:
	 *
	 * 1. The y range is not clamped to [0, 1]. The Brier Skill Score is unbounded
	 *    below — a model worse than climatology scores negative, and hiding that
	 *    would be the single most misleading thing this chart could do.
	 * 2. It draws a reference line at the no-skill value (zero for skill scores,
	 *    0.5 for the Area Under ROC Curve). Without it the curves are
	 *    uninterpretable.
	 *
	 * `leads[].day` is an x position, not necessarily a real day: ROMP passes bin
	 * midpoints so both verification windows compose onto one 1-30 axis, while the
	 * blend passes indices so its ordinal week bins — including the open-ended
	 * "later" — sit evenly spaced without claiming to be lead days.
	 */
	import { onDestroy, untrack } from 'svelte';
	import uPlot from 'uplot';
	import 'uplot/dist/uPlot.min.css';
	import {
		AXIS_STROKE,
		BASELINE_COLOR,
		GRID_STROKE,
		HIGHLIGHT_FILL,
		REFERENCE_STROKE
	} from '#lib/chart-colors.js';
	import type { LeadBin, SkillCurveSeries } from '#lib/skill-series.js';
	import { formatSkillValue } from '#lib/skill-series.js';

	type ReferenceCurve = {
		label: string;
		values: (number | null)[];
	};

	type Props = {
		title: string;
		leads: LeadBin[];
		series: SkillCurveSeries[];
		spanGaps?: boolean;
		/** Value at which the score indicates no skill (omit or null when only a reference curve applies). */
		referenceValue?: number | null;
		referenceLabel?: string;
		/** Optional binned reference curve (e.g. climatology AUC_ref or Brier Score) drawn dashed. */
		referenceSeries?: ReferenceCurve | null;
		/** Whether lower values are better (controls tooltip sorting; default false). */
		lowerIsBetter?: boolean;
		caption: string;
		/**
		 * Prefixes the lead label in the tooltip heading. ROMP bins are bare day
		 * ranges ("1-5") and need it; bins that already name themselves, like the
		 * blend's "Week 1", pass an empty string.
		 */
		axisPrefix?: string;
		/**
		 * Hides the title text while keeping it as the section's accessible name.
		 * For callers that already name the metric in an adjacent control.
		 */
		showTitle?: boolean;
		/**
		 * Which series are drawn before the reader touches the toggles. Omit it and
		 * every series starts visible, which is what a caller whose series share a
		 * y range wants. A caller with one group of series that dwarfs another
		 * passes a predicate so the interesting group is not compressed away.
		 */
		defaultVisible?: (key: string) => boolean;
		/** A lead-day span to shade behind the curves, e.g. the lead window selected elsewhere. */
		highlightSpan?: { from: number; to: number } | null;
	};

	let {
		title,
		leads,
		series,
		spanGaps = true,
		referenceValue = null,
		referenceLabel = '',
		referenceSeries = null,
		lowerIsBetter = false,
		caption,
		axisPrefix = 'Days ',
		showTitle = true,
		defaultVisible,
		highlightSpan = null
	}: Props = $props();

	function startsVisible(key: string): boolean {
		return defaultVisible ? defaultVisible(key) : true;
	}

	let chartHost = $state<HTMLDivElement | null>(null);
	let chart: uPlot | null = null;
	let resizeObserver: ResizeObserver | null = null;
	let visibleSeries = $state<Record<string, boolean>>({});
	let pointTooltip = $state<{
		axis: string;
		rows: { label: string; color: string; value: number; dashed?: boolean }[];
		x: number;
		y: number;
		flipLeft: boolean;
	} | null>(null);

	const xValues = $derived(leads.map((l) => l.day));
	const hasReferenceValue = $derived(referenceValue != null && Number.isFinite(referenceValue));
	const hasReferenceCurve = $derived(
		Boolean(referenceSeries && referenceSeries.values.some((v) => v != null))
	);
	/**
	 * Read through `startsVisible` rather than off `visibleSeries` alone: the
	 * seeding effect has not flushed on the first pass, and a bare lookup there
	 * would report every series hidden.
	 */
	const isVisible = (key: string) => visibleSeries[key] ?? startsVisible(key);
	const hasVisibleSeries = $derived(series.some((s) => isVisible(s.key)));

	function chartData(): uPlot.AlignedData {
		const data: (number | null)[][] = [xValues];
		if (hasReferenceValue) {
			// The reference line is a real series so it participates in the y-range
			// calculation and can never fall outside the visible plot.
			data.push(xValues.map(() => referenceValue as number));
		}
		if (hasReferenceCurve && referenceSeries) {
			data.push(referenceSeries.values);
		}
		for (const s of series) data.push(s.values);
		return data as uPlot.AlignedData;
	}

	function hidePointTooltip() {
		pointTooltip = null;
	}

	function updatePointTooltip(plot: uPlot) {
		const idx = plot.cursor.idx;
		if (idx == null || plot.cursor.left == null) {
			hidePointTooltip();
			return;
		}
		const plotRect = plot.over.getBoundingClientRect();
		const rows: { label: string; color: string; value: number; dashed?: boolean }[] = [];
		let anchorY = Number.POSITIVE_INFINITY;
		const refLineOffset = hasReferenceValue ? 1 : 0;
		const refCurveIndex = hasReferenceCurve ? 1 + refLineOffset : -1;
		const modelStart = 1 + refLineOffset + (hasReferenceCurve ? 1 : 0);

		for (let s = modelStart; s < plot.data.length; s++) {
			if (!plot.series[s]?.show) continue;
			const value = plot.data[s][idx];
			if (value == null) continue;
			// Optional-chained because setCursor can fire from a pending mouse event
			// after the series prop shrank but before the rebuild effect flushed.
			const def = series[s - modelStart];
			if (!def) continue;
			rows.push({ label: def.label, color: def.color, value });
			anchorY = Math.min(anchorY, plot.valToPos(value, 'y'));
		}
		if (refCurveIndex >= 0 && referenceSeries) {
			const refVal = plot.data[refCurveIndex]?.[idx];
			if (refVal != null) {
				rows.push({
					label: referenceSeries.label,
					color: BASELINE_COLOR,
					value: refVal,
					dashed: true
				});
				anchorY = Math.min(anchorY, plot.valToPos(refVal, 'y'));
			}
		}
		if (rows.length === 0) {
			hidePointTooltip();
			return;
		}
		rows.sort((a, b) => (lowerIsBetter ? a.value - b.value : b.value - a.value));
		const x = plotRect.left + plot.valToPos(xValues[idx], 'x');
		const flipLeft = typeof window !== 'undefined' && x > window.innerWidth - 260;
		pointTooltip = {
			axis: `${axisPrefix}${leads[idx]?.label ?? ''}`,
			rows,
			x,
			y: plotRect.top + anchorY,
			flipLeft
		};
	}

	/**
	 * Drawn on clear, so it sits beneath the grid and curves. Spans run half a day
	 * past each end so bins sitting on the boundary are visibly inside.
	 */
	function drawHighlightSpan(plot: uPlot) {
		if (!highlightSpan) return;
		const { ctx, bbox } = plot;
		const left = Math.max(bbox.left, plot.valToPos(highlightSpan.from - 0.5, 'x', true));
		const right = Math.min(
			bbox.left + bbox.width,
			plot.valToPos(highlightSpan.to + 0.5, 'x', true)
		);
		if (right <= left) return;
		ctx.save();
		ctx.fillStyle = HIGHLIGHT_FILL;
		ctx.fillRect(left, bbox.top, right - left, bbox.height);
		ctx.restore();
	}

	function makeOptions(width: number, height: number): uPlot.Options {
		return {
			width,
			height,
			padding: [8, 8, 0, 0],
			legend: { show: false },
			cursor: { drag: { x: false, y: false } },
			hooks: {
				setCursor: [updatePointTooltip],
				drawClear: [drawHighlightSpan],
				ready: [(plot) => plot.over.addEventListener('mouseleave', hidePointTooltip)],
				destroy: [(plot) => plot.over.removeEventListener('mouseleave', hidePointTooltip)]
			} as Partial<uPlot.Hooks.Arrays> as uPlot.Hooks.Arrays,
			scales: {
				x: {
					time: false,
					range: () => {
						const first = xValues[0] ?? 0;
						const last = xValues[xValues.length - 1] ?? 1;
						// Proportional, with a fallback for the degenerate single-bin
						// case. A flat minimum of one day would swallow a quarter of a
						// short categorical axis such as the blend's five week bins.
						const pad = (last - first) * 0.06 || 1;
						return [first - pad, last + pad];
					}
				},
				y: {
					// Deliberately unbounded: a skill score below zero means worse than
					// climatology and must stay visible. The reference value (when set) is
					// always included so the no-skill line never sits off-plot.
					range: (_plot, min, max) => {
						if (min === null || max === null) {
							const center = hasReferenceValue ? (referenceValue as number) : 0.5;
							return [center - 0.5, center + 0.5];
						}
						const lo = hasReferenceValue ? Math.min(min, referenceValue as number) : min;
						const hi = hasReferenceValue ? Math.max(max, referenceValue as number) : max;
						const pad = Math.max((hi - lo) * 0.15, 0.02);
						return [lo - pad, hi + pad];
					}
				}
			},
			axes: [
				{
					stroke: AXIS_STROKE,
					grid: { show: false },
					ticks: { show: false },
					size: 30,
					splits: () => xValues,
					values: (_plot, vals) => vals.map((v) => leads.find((l) => l.day === v)?.label ?? ''),
					gap: 8
				},
				{
					stroke: AXIS_STROKE,
					grid: { stroke: GRID_STROKE, width: 1 },
					ticks: { show: false },
					size: 44,
					values: (_plot, vals) => vals.map((v) => v.toFixed(2)),
					gap: 8
				}
			],
			series: [
				{},
				...(hasReferenceValue
					? [
							{
								label: referenceLabel,
								stroke: REFERENCE_STROKE,
								width: 1,
								dash: [4, 4],
								points: { show: false }
							}
						]
					: []),
				...(hasReferenceCurve && referenceSeries
					? [
							{
								label: referenceSeries.label,
								stroke: BASELINE_COLOR,
								width: 1.5,
								dash: [5, 4],
								spanGaps,
								points: { show: false }
							}
						]
					: []),
				...series.map((s) => ({
					label: s.label,
					stroke: s.color,
					width: 1.75,
					show: isVisible(s.key),
					spanGaps,
					points: {
						show: true,
						size: 6,
						width: 1.5,
						stroke: s.color,
						fill: '#ffffff'
					}
				}))
			]
		};
	}

	function resizeChart() {
		if (!chartHost || !chart) return;
		const bounds = chartHost.getBoundingClientRect();
		chart.setSize({
			width: Math.max(1, Math.floor(bounds.width)),
			height: Math.max(1, Math.floor(bounds.height))
		});
	}

	function buildChart() {
		if (!chartHost) return;
		// The tooltip is position: fixed and outlives the chart it describes. Without
		// this, arriving data while the cursor is inside the plot leaves stale rows
		// pinned at stale coordinates until the next mousemove.
		hidePointTooltip();
		const bounds = chartHost.getBoundingClientRect();
		chart?.destroy();
		chart = new uPlot(
			makeOptions(Math.max(1, Math.floor(bounds.width)), Math.max(1, Math.floor(bounds.height))),
			chartData(),
			chartHost
		);
		// Observe here rather than in onMount: the host is behind an {#if}, so on
		// first mount it does not exist yet and an onMount observe() would be
		// silently skipped and never retried.
		resizeObserver ??= new ResizeObserver(resizeChart);
		resizeObserver.disconnect();
		resizeObserver.observe(chartHost);
		resizeChart();
	}

	// Seed toggles for new series, drop toggles for series that disappeared.
	$effect(() => {
		const next = { ...visibleSeries };
		let changed = false;
		for (const s of series) {
			if (next[s.key] == null) {
				next[s.key] = startsVisible(s.key);
				changed = true;
			}
		}
		for (const key of Object.keys(next)) {
			if (!series.some((s) => s.key === key)) {
				delete next[key];
				changed = true;
			}
		}
		if (changed) visibleSeries = next;
	});

	$effect(() => {
		void highlightSpan;
		untrack(() => chart)?.redraw(false, false);
	});

	$effect(() => {
		if (!hasVisibleSeries || !chartHost || leads.length === 0) {
			chart?.destroy();
			chart = null;
			return;
		}
		buildChart();
	});

	function toggleSeries(key: string) {
		hidePointTooltip();
		visibleSeries = { ...visibleSeries, [key]: !isVisible(key) };
	}

	onDestroy(() => {
		resizeObserver?.disconnect();
		chart?.destroy();
		chart = null;
	});
</script>

<section class="skill-curve" aria-label={title}>
	<div class="chart-topline">
		{#if showTitle}<span>{title}</span>{/if}
		<div class="series-toggles" aria-label="Toggle models">
			{#if hasReferenceCurve && referenceSeries}
				<span class="reference-chip">
					<i class="dashed-swatch" style={`border-color: ${BASELINE_COLOR}`}></i>
					{referenceSeries.label}
				</span>
			{/if}
			{#each series as s (s.key)}
				<button
					type="button"
					class:muted={!isVisible(s.key)}
					onclick={() => toggleSeries(s.key)}
					aria-pressed={isVisible(s.key)}
				>
					<i style={`background: ${s.color}`}></i>
					{s.label}
				</button>
			{/each}
		</div>
	</div>

	{#if leads.length === 0}
		<p class="empty-series">No lead-time bins in this result.</p>
	{:else if hasVisibleSeries}
		<div class="chart-host" bind:this={chartHost} aria-label={title}></div>
		{#if pointTooltip}
			<div
				class="chart-point-tooltip"
				class:flip-left={pointTooltip.flipLeft}
				style={`left: ${pointTooltip.x}px; top: ${pointTooltip.y}px`}
				role="tooltip"
			>
				<strong>{pointTooltip.axis}</strong>
				<div class="tooltip-rows">
					{#each pointTooltip.rows as row (row.label)}
						<div class="tooltip-row">
							<span class="tooltip-series">
								{#if row.dashed}
									<i class="dashed-swatch" style={`border-color: ${row.color}`}></i>
								{:else}
									<i style={`background: ${row.color}`}></i>
								{/if}
								{row.label}
							</span>
							<span>{formatSkillValue(row.value)}</span>
						</div>
					{/each}
				</div>
			</div>
		{/if}
	{:else}
		<p class="empty-series">Select at least one model to show the plot.</p>
	{/if}

	<p class="caption">{caption}</p>
</section>

<style>
	.skill-curve {
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
	}

	.chart-topline {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 0.75rem;
		font-size: 0.72rem;
		font-weight: 800;
		color: var(--color-text);
	}

	.series-toggles:only-child {
		justify-content: flex-start;
	}

	.series-toggles {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 0.35rem;
	}

	.series-toggles button {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
		min-height: 1.45rem;
		padding: 0.18rem 0.48rem;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font: inherit;
		font-size: 0.72rem;
		font-weight: 700;
		cursor: pointer;
	}

	.series-toggles button.muted {
		background: var(--color-surface-muted);
		border-style: dashed;
	}

	.series-toggles button.muted i {
		opacity: 0.35;
	}

	.series-toggles i {
		flex: none;
		width: 0.7rem;
		height: 0.18rem;
		border-radius: 999rem;
	}

	.reference-chip {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
		min-height: 1.45rem;
		padding: 0.18rem 0.48rem;
		border: 1px dashed var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface-muted);
		color: var(--color-text-muted);
		font-size: 0.66rem;
		font-weight: 700;
	}

	.dashed-swatch {
		width: 0.8rem;
		height: 0;
		border-top: 2px dashed;
		border-radius: 0;
		background: transparent;
	}

	.chart-host {
		width: 100%;
		height: clamp(11rem, 26vh, 16rem);
		min-height: 11rem;
	}

	.chart-host :global(.uplot) {
		width: 100%;
		height: 100%;
		background: transparent;
		font-family: var(--font-mono);
		color: var(--color-text-muted);
	}

	.chart-point-tooltip {
		position: fixed;
		z-index: 1000;
		transform: translate(0.65rem, calc(-100% - 0.65rem));
		max-width: min(16rem, calc(100vw - 1.5rem));
		padding: 0.5rem 0.6rem;
		border: 1px solid rgba(218, 232, 226, 0.95);
		border-radius: 0.5rem;
		background: rgba(19, 31, 36, 0.96);
		box-shadow: 0 0.75rem 2.25rem rgba(3, 14, 25, 0.32);
		color: #f7fbfa;
		font-size: 0.72rem;
		line-height: 1.35;
		pointer-events: none;
	}

	.chart-point-tooltip.flip-left {
		transform: translate(calc(-100% - 0.65rem), calc(-100% - 0.65rem));
	}

	.chart-point-tooltip strong {
		display: block;
		margin-bottom: 0.35rem;
		font-family: var(--font-mono);
		font-size: 0.78rem;
	}

	.tooltip-rows {
		display: grid;
		gap: 0.28rem;
	}

	.tooltip-row {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		align-items: center;
		gap: 0.9rem;
	}

	.tooltip-series {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		color: #d7e3df;
		font-weight: 700;
	}

	.tooltip-series i {
		width: 0.8rem;
		height: 0.18rem;
		border-radius: 999rem;
	}

	.tooltip-row > span:last-child {
		color: #ffffff;
		font-family: var(--font-mono);
	}

	.empty-series {
		margin: 0;
		padding: 2rem 0.75rem;
		font-size: 0.78rem;
		color: var(--color-text-muted);
		text-align: center;
	}

	.caption {
		margin: 0;
		color: var(--color-text-muted);
		font-size: 0.8rem;
		line-height: 1.4;
	}
</style>
