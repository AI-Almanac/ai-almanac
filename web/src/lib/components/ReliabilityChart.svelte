<script lang="ts">
	/**
	 * Interactive reliability (calibration) diagram with a linked sharpness strip.
	 *
	 * Plots observed onset frequency against mean forecast probability with
	 * vertical binomial error bars alongside the 1:1 perfect-calibration diagonal.
	 * Directly beneath it, a vertically aligned bar strip shows forecast frequency
	 * (sharpness) per probability bin on the exact same [0, 1] x-axis.
	 */
	import type { JobSkillScores, ReliabilityBin } from '#lib/api/index.js';
	import { AXIS_STROKE, GRID_STROKE, REFERENCE_STROKE } from '#lib/chart-colors.js';
	import { windowLabel } from '#lib/metric-metadata.js';

	type ModelEntry = {
		key: string;
		label: string;
		color: string;
	};

	type Props = {
		models: ModelEntry[];
		skillByJob: Record<string, JobSkillScores | undefined>;
		windows?: string[];
		/** Controlled active lead window (when provided, suppresses internal window pills). */
		activeWindow?: string | null;
		/** Optional callback when an internal window pill is clicked. */
		onSelectWindow?: (window: string) => void;
	};

	let {
		models,
		skillByJob,
		windows = [],
		activeWindow: controlledWindow,
		onSelectWindow
	}: Props = $props();

	let selectedWindow = $state<string | null>(null);
	let visibleModels = $state<Record<string, boolean>>({});
	let hoveredBinRange = $state<string | null>(null);
	let stackEl = $state<HTMLDivElement | null>(null);
	let measuredWidth = $state(480);

	$effect(() => {
		if (!stackEl || typeof ResizeObserver === 'undefined') return;
		const update = () => {
			if (!stackEl) return;
			const width = Math.round(stackEl.getBoundingClientRect().width);
			if (width >= 240) measuredWidth = Math.min(680, width);
		};
		update();
		const observer = new ResizeObserver(update);
		observer.observe(stackEl);
		return () => observer.disconnect();
	});

	const isControlled = $derived(controlledWindow !== undefined);

	const availableWindows = $derived.by(() => {
		const found = new Set<string>();
		for (const model of models) {
			for (const win of skillByJob[model.key]?.windows ?? []) {
				if ((win.reliability?.length ?? 0) > 0) found.add(win.window);
			}
		}
		if (windows.length > 0) {
			const ordered = windows.filter((w) => found.has(w));
			const extras = [...found].filter((w) => !windows.includes(w));
			return [...ordered, ...extras];
		}
		return [...found];
	});

	const effectiveWindow = $derived.by(() => {
		const candidate = isControlled ? controlledWindow : selectedWindow;
		return candidate && availableWindows.includes(candidate)
			? candidate
			: (availableWindows[0] ?? null);
	});

	const isVisible = (key: string) => visibleModels[key] ?? true;

	const series = $derived.by(() => {
		if (!effectiveWindow) return [];
		return models
			.map((model) => {
				const win = skillByJob[model.key]?.windows.find((w) => w.window === effectiveWindow);
				const bins = win?.reliability ?? [];
				return { ...model, bins };
			})
			.filter((entry) => entry.bins.length > 0);
	});

	const activeSeries = $derived(series.filter((entry) => isVisible(entry.key)));

	type BinSpan = {
		bin_range: string;
		bin_lower: number;
		bin_upper: number;
	};

	const binSpans = $derived.by((): BinSpan[] => {
		const byRange = new Map<string, BinSpan>();
		for (const entry of series) {
			for (const bin of entry.bins) {
				if (!byRange.has(bin.bin_range)) {
					byRange.set(bin.bin_range, {
						bin_range: bin.bin_range,
						bin_lower: bin.bin_lower,
						bin_upper: bin.bin_upper
					});
				}
			}
		}
		return [...byRange.values()].sort((a, b) => a.bin_lower - b.bin_lower);
	});

	const maxSharpness = $derived.by(() => {
		let maxVal = 0;
		for (const entry of activeSeries) {
			for (const bin of entry.bins) {
				if (bin.frequency > maxVal) maxVal = bin.frequency;
			}
		}
		return Math.max(maxVal, 0.1);
	});

	// Responsive SVG coordinate geometry tied to the actual container width so axis
	// labels stay at true readable CSS pixel sizes instead of shrinking on narrow screens.
	const SVG_W = $derived(measuredWidth);
	const PAD_L = 52;
	const PAD_R = 16;
	const PLOT_W = $derived(Math.max(180, SVG_W - PAD_L - PAD_R));

	const MAIN_H = $derived(Math.round(Math.min(280, Math.max(210, SVG_W * 0.56))));
	const MAIN_PAD_T = 16;
	const MAIN_PAD_B = 18;
	const MAIN_PLOT_H = $derived(MAIN_H - MAIN_PAD_T - MAIN_PAD_B);

	const SHARP_H = 98;
	const SHARP_PAD_T = 18;
	const SHARP_PAD_B = 30;
	const SHARP_PLOT_H = SHARP_H - SHARP_PAD_T - SHARP_PAD_B;

	const TICKS = [0, 0.2, 0.4, 0.6, 0.8, 1];
	const LOW_SAMPLE_THRESHOLD = 30;

	function xPos(prob: number): number {
		const clamped = Math.min(1, Math.max(0, prob));
		return PAD_L + clamped * PLOT_W;
	}

	function yPos(freq: number): number {
		const clamped = Math.min(1, Math.max(0, freq));
		return MAIN_PAD_T + (1 - clamped) * MAIN_PLOT_H;
	}

	function sharpY(freq: number): number {
		const ratio = Math.min(1, Math.max(0, freq / maxSharpness));
		return SHARP_PAD_T + (1 - ratio) * SHARP_PLOT_H;
	}

	function validPoints(bins: ReliabilityBin[]): ReliabilityBin[] {
		return bins
			.filter(
				(bin) =>
					bin.n_forecasts > 0 && bin.mean_forecast_prob != null && bin.observed_frequency != null
			)
			.sort((a, b) => (a.mean_forecast_prob ?? 0) - (b.mean_forecast_prob ?? 0));
	}

	function polylinePoints(bins: ReliabilityBin[]): string {
		return validPoints(bins)
			.map(
				(bin) =>
					`${xPos(bin.mean_forecast_prob!).toFixed(1)},${yPos(bin.observed_frequency!).toFixed(1)}`
			)
			.join(' ');
	}

	function toggleModel(key: string) {
		visibleModels = { ...visibleModels, [key]: !isVisible(key) };
	}

	const hoveredDetails = $derived.by(() => {
		if (!hoveredBinRange) return null;
		const span = binSpans.find((b) => b.bin_range === hoveredBinRange);
		if (!span) return null;
		const rows = activeSeries
			.map((entry) => {
				const bin = entry.bins.find((b) => b.bin_range === hoveredBinRange);
				if (!bin) return null;
				return {
					key: entry.key,
					label: entry.label,
					color: entry.color,
					bin
				};
			})
			.filter((row): row is NonNullable<typeof row> => row !== null);
		return { span, rows };
	});

	function formatProb(value: number | null | undefined): string {
		if (value == null || Number.isNaN(value)) return '—';
		return `${(value * 100).toFixed(1)}%`;
	}
</script>

<section class="reliability" aria-label="Reliability calibration diagram">
	<div class="topline">
		<div class="title-group">
			{#if isControlled}
				<span class="title">
					{effectiveWindow
						? `Reliability · ${windowLabel(effectiveWindow)}`
						: 'Reliability diagram'}
				</span>
			{:else}
				<span class="title">Reliability diagram</span>
				{#if availableWindows.length > 1}
					<div class="window-pills" role="group" aria-label="Verification window">
						{#each availableWindows as win (win)}
							<button
								type="button"
								class:active={win === effectiveWindow}
								aria-pressed={win === effectiveWindow}
								onclick={() => {
									selectedWindow = win;
									onSelectWindow?.(win);
								}}
							>
								{windowLabel(win)}
							</button>
						{/each}
					</div>
				{:else if effectiveWindow}
					<span class="window-tag">{windowLabel(effectiveWindow)}</span>
				{/if}
			{/if}
		</div>

		<div class="series-toggles" aria-label="Toggle models">
			{#each series as entry (entry.key)}
				<button
					type="button"
					class:muted={!isVisible(entry.key)}
					aria-pressed={isVisible(entry.key)}
					onclick={() => toggleModel(entry.key)}
				>
					<i style={`background: ${entry.color}`}></i>
					{entry.label}
				</button>
			{/each}
		</div>
	</div>

	{#if series.length === 0}
		<p class="empty">No reliability diagram data available for this run set.</p>
	{:else if activeSeries.length === 0}
		<p class="empty">Select at least one model to show the reliability diagram.</p>
	{:else}
		<div class="diagram-stack" bind:this={stackEl}>
			<svg
				class="reliability-svg"
				viewBox={`0 0 ${SVG_W} ${MAIN_H}`}
				role="img"
				aria-label="Observed onset frequency versus forecast probability"
			>
				<!-- Horizontal and vertical gridlines -->
				{#each TICKS as tick}
					{@const y = yPos(tick)}
					{@const x = xPos(tick)}
					<line
						x1={PAD_L}
						y1={y}
						x2={PAD_L + PLOT_W}
						y2={y}
						stroke={GRID_STROKE}
						stroke-width="1"
					/>
					<line
						x1={x}
						y1={MAIN_PAD_T}
						x2={x}
						y2={MAIN_PAD_T + MAIN_PLOT_H}
						stroke={GRID_STROKE}
						stroke-width="1"
					/>
					<text
						x={PAD_L - 8}
						y={y + 3.5}
						text-anchor="end"
						fill={AXIS_STROKE}
						font-size="11"
						font-family="var(--font-mono)"
					>
						{tick.toFixed(1)}
					</text>
				{/each}

				<!-- Y-axis label -->
				<text
					x="13"
					y={MAIN_PAD_T + MAIN_PLOT_H / 2}
					text-anchor="middle"
					fill={AXIS_STROKE}
					font-size="11"
					transform={`rotate(-90 13 ${MAIN_PAD_T + MAIN_PLOT_H / 2})`}
				>
					Observed frequency
				</text>

				<!-- Perfect calibration 1:1 diagonal -->
				<line
					x1={xPos(0)}
					y1={yPos(0)}
					x2={xPos(1)}
					y2={yPos(1)}
					stroke={REFERENCE_STROKE}
					stroke-width="1.25"
					stroke-dasharray="4 4"
				/>
				<text
					x={xPos(0.74)}
					y={yPos(0.84)}
					fill={AXIS_STROKE}
					font-size="10.5"
					font-style="italic"
					text-anchor="middle"
				>
					Perfect calibration
				</text>

				<!-- Hover/focus bin columns -->
				{#each binSpans as span (span.bin_range)}
					{@const x1 = xPos(span.bin_lower)}
					{@const x2 = xPos(span.bin_upper)}
					<rect
						x={x1}
						y={MAIN_PAD_T}
						width={Math.max(2, x2 - x1)}
						height={MAIN_PLOT_H}
						fill={hoveredBinRange === span.bin_range ? 'rgba(47, 111, 99, 0.08)' : 'transparent'}
						class="bin-target"
						role="button"
						tabindex="0"
						aria-label={`Inspect probability bin ${span.bin_range}`}
						onmouseenter={() => (hoveredBinRange = span.bin_range)}
						onmouseleave={() => {
							if (hoveredBinRange === span.bin_range) hoveredBinRange = null;
						}}
						onfocus={() => (hoveredBinRange = span.bin_range)}
						onblur={() => {
							if (hoveredBinRange === span.bin_range) hoveredBinRange = null;
						}}
					/>
				{/each}

				<!-- Per-model error bars, curves, and points -->
				{#each activeSeries as entry (entry.key)}
					{@const points = validPoints(entry.bins)}
					{#if points.length > 1}
						<polyline
							points={polylinePoints(entry.bins)}
							fill="none"
							stroke={entry.color}
							stroke-width="2"
							stroke-linejoin="round"
							stroke-linecap="round"
							pointer-events="none"
						/>
					{/if}
					{#each points as bin (bin.bin_range)}
						{@const cx = xPos(bin.mean_forecast_prob!)}
						{@const cy = yPos(bin.observed_frequency!)}
						{#if bin.error_bar != null && bin.error_bar > 0}
							{@const yHi = yPos(Math.min(1, bin.observed_frequency! + bin.error_bar))}
							{@const yLo = yPos(Math.max(0, bin.observed_frequency! - bin.error_bar))}
							<g stroke={entry.color} stroke-width="1.25" opacity="0.7" pointer-events="none">
								<line x1={cx} y1={yHi} x2={cx} y2={yLo} />
								<line x1={cx - 3.5} y1={yHi} x2={cx + 3.5} y2={yHi} />
								<line x1={cx - 3.5} y1={yLo} x2={cx + 3.5} y2={yLo} />
							</g>
						{/if}
						<circle
							{cx}
							{cy}
							r={hoveredBinRange === bin.bin_range ? 4.8 : 3.6}
							fill="#ffffff"
							stroke={entry.color}
							stroke-width="1.75"
							pointer-events="none"
						/>
					{/each}
				{/each}
			</svg>

			<!-- Linked sharpness / forecast-frequency strip -->
			<svg
				class="sharpness-svg"
				viewBox={`0 0 ${SVG_W} ${SHARP_H}`}
				role="img"
				aria-label="Forecast frequency sharpness histogram"
			>
				<text x={PAD_L} y="11" fill={AXIS_STROKE} font-size="11" font-weight="600">
					Forecast frequency (sharpness)
				</text>
				<line
					x1={PAD_L}
					y1={SHARP_PAD_T}
					x2={PAD_L + PLOT_W}
					y2={SHARP_PAD_T}
					stroke={GRID_STROKE}
					stroke-width="1"
				/>
				<line
					x1={PAD_L}
					y1={SHARP_PAD_T + SHARP_PLOT_H}
					x2={PAD_L + PLOT_W}
					y2={SHARP_PAD_T + SHARP_PLOT_H}
					stroke={AXIS_STROKE}
					stroke-width="1"
					opacity="0.4"
				/>
				<text
					x={PAD_L - 8}
					y={SHARP_PAD_T + 4}
					text-anchor="end"
					fill={AXIS_STROKE}
					font-size="10.5"
					font-family="var(--font-mono)"
				>
					{Math.round(maxSharpness * 100)}%
				</text>
				<text
					x={PAD_L - 8}
					y={SHARP_PAD_T + SHARP_PLOT_H}
					text-anchor="end"
					fill={AXIS_STROKE}
					font-size="10.5"
					font-family="var(--font-mono)"
				>
					0%
				</text>

				{#each binSpans as span (span.bin_range)}
					{@const x1 = xPos(span.bin_lower)}
					{@const x2 = xPos(span.bin_upper)}
					{@const spanW = Math.max(4, x2 - x1)}
					{@const groupW = spanW * 0.72}
					{@const barW = groupW / Math.max(1, activeSeries.length)}
					{@const groupStart = x1 + (spanW - groupW) / 2}

					<rect
						x={x1}
						y={SHARP_PAD_T}
						width={spanW}
						height={SHARP_PLOT_H}
						fill={hoveredBinRange === span.bin_range ? 'rgba(47, 111, 99, 0.08)' : 'transparent'}
						class="bin-target"
						role="presentation"
						onmouseenter={() => (hoveredBinRange = span.bin_range)}
						onmouseleave={() => {
							if (hoveredBinRange === span.bin_range) hoveredBinRange = null;
						}}
					/>

					{#each activeSeries as entry, idx (entry.key)}
						{@const bin = entry.bins.find((b) => b.bin_range === span.bin_range)}
						{#if bin && bin.frequency > 0}
							{@const y = sharpY(bin.frequency)}
							{@const h = Math.max(1, SHARP_PAD_T + SHARP_PLOT_H - y)}
							<rect
								x={groupStart + idx * barW + 0.5}
								{y}
								width={Math.max(1.5, barW - 1)}
								height={h}
								rx="1"
								fill={entry.color}
								opacity={hoveredBinRange === span.bin_range ? 0.95 : 0.7}
								pointer-events="none"
							/>
						{/if}
					{/each}
				{/each}

				{#each TICKS as tick}
					<text
						x={xPos(tick)}
						y={SHARP_H - 15}
						text-anchor="middle"
						fill={AXIS_STROKE}
						font-size="11"
						font-family="var(--font-mono)"
					>
						{tick.toFixed(1)}
					</text>
				{/each}
				<text
					x={PAD_L + PLOT_W / 2}
					y={SHARP_H - 2}
					text-anchor="middle"
					fill={AXIS_STROKE}
					font-size="11"
				>
					Forecast probability
				</text>
			</svg>
		</div>

		<div class="readout" aria-live="polite">
			{#if hoveredDetails && hoveredDetails.rows.length > 0}
				<div class="readout-head">
					<strong>Probability bin {hoveredDetails.span.bin_range}</strong>
				</div>
				<div class="readout-rows">
					{#each hoveredDetails.rows as row (row.key)}
						<div class="readout-row">
							<span class="readout-model">
								<i style={`background: ${row.color}`}></i>
								{row.label}
							</span>
							<span>Forecast: <code>{formatProb(row.bin.mean_forecast_prob)}</code></span>
							<span>Observed: <code>{formatProb(row.bin.observed_frequency)}</code></span>
							<span>Forecasts: <code>{row.bin.n_forecasts.toLocaleString()}</code></span>
							{#if row.bin.n_forecasts < LOW_SAMPLE_THRESHOLD}
								<span class="low-sample" title="Fewer than 30 forecasts in this probability bin">
									Low sample (&lt;{LOW_SAMPLE_THRESHOLD})
								</span>
							{/if}
						</div>
					{/each}
				</div>
			{:else}
				<p class="readout-hint">
					Hover or focus a probability bin to inspect forecast probability, observed frequency, and
					sample count.
				</p>
			{/if}
		</div>
	{/if}

	<p class="caption">
		Points on the dashed diagonal are perfectly calibrated. Points below the diagonal indicate
		over-forecasting (predicted probabilities exceed observed frequency); points above indicate
		under-forecasting. Vertical bars show binomial sampling uncertainty; the strip below shows how
		often each probability range was issued.
	</p>
</section>

<style>
	.reliability {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}

	.topline {
		display: flex;
		align-items: center;
		justify-content: space-between;
		flex-wrap: wrap;
		gap: 0.5rem 0.75rem;
	}

	.title-group {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.5rem;
	}

	.title {
		font-size: 0.72rem;
		font-weight: 800;
		color: var(--color-text);
	}

	.window-tag {
		font-size: 0.68rem;
		color: var(--color-text-muted);
	}

	.window-pills {
		display: inline-flex;
		flex-wrap: wrap;
		gap: 0.25rem;
	}

	.window-pills button {
		padding: 0.14rem 0.5rem;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font: inherit;
		font-size: 0.68rem;
		font-weight: 600;
		cursor: pointer;
	}

	.window-pills button.active {
		border-color: var(--color-accent);
		color: var(--color-accent);
		background: var(--color-accent-light);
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
		font-size: 0.66rem;
		font-weight: 700;
		cursor: pointer;
	}

	.series-toggles button.muted {
		opacity: 0.45;
		background: var(--color-surface-muted);
	}

	.series-toggles i {
		width: 0.7rem;
		height: 0.18rem;
		border-radius: 999rem;
	}

	.diagram-stack {
		display: flex;
		flex-direction: column;
		gap: 0.15rem;
		width: 100%;
	}

	.reliability-svg,
	.sharpness-svg {
		width: 100%;
		height: auto;
		display: block;
		overflow: visible;
	}

	.bin-target {
		cursor: crosshair;
		outline: none;
	}

	.bin-target:focus-visible {
		stroke: var(--color-accent);
		stroke-width: 1;
	}

	.readout {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
		min-height: 2.2rem;
		padding: 0.45rem 0.65rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.4rem;
		background: var(--color-surface-muted);
		font-size: 0.74rem;
		color: var(--color-text-muted);
	}

	.readout-head strong {
		color: var(--color-text);
		font-size: 0.74rem;
	}

	.readout-rows {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}

	.readout-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.35rem 0.8rem;
	}

	.readout-model {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
		font-weight: 700;
		color: var(--color-text);
	}

	.readout-model i {
		width: 0.65rem;
		height: 0.18rem;
		border-radius: 999rem;
	}

	.readout-row code {
		font-family: var(--font-mono);
		color: var(--color-text);
	}

	.low-sample {
		padding: 0.08rem 0.38rem;
		border-radius: 999rem;
		background: rgba(217, 119, 6, 0.14);
		color: #92400e;
		font-size: 0.66rem;
		font-weight: 700;
	}

	.readout-hint,
	.empty {
		margin: 0;
		font-size: 0.76rem;
		color: var(--color-text-dim);
	}

	.empty {
		padding: 1.5rem 0.5rem;
		text-align: center;
	}

	.caption {
		margin: 0;
		color: var(--color-text-muted);
		font-size: 0.8rem;
		line-height: 1.4;
		max-width: 46rem;
	}
</style>
