<script lang="ts">
	/**
	 * Inline multi-model sparkline showing a metric's trajectory across lead windows.
	 *
	 * Clicking any window segment switches the active lead window across the whole
	 * All Metrics view. Hovering or focusing previews that window's exact values in
	 * a floating readout without mutating or jittering the numeric table cells.
	 * The buttons are a pointer shortcut and stay out of the tab order: keyboard
	 * users switch windows with the lead-window rail.
	 */
	import type { RowSparkline } from '#lib/metric-sparkline.js';
	import { hideOnViewportChange } from '#lib/viewport.js';

	type Props = {
		sparkline: RowSparkline;
		activeWindowIndex: number;
		onSelectWindow: (window: string) => void;
		metricLabel: string;
	};

	let { sparkline, activeWindowIndex, onSelectWindow, metricLabel }: Props = $props();

	let hoveredIndex = $state<number | null>(null);
	let wrapEl = $state<HTMLDivElement | null>(null);
	let tipEl = $state<HTMLDivElement | null>(null);
	let tipPos = $state<{ top: number; right: number; below: boolean } | null>(null);

	const activeSummary = $derived(sparkline.summaries[activeWindowIndex] ?? null);
	const hoveredSummary = $derived(
		hoveredIndex != null ? (sparkline.summaries[hoveredIndex] ?? null) : null
	);

	function showHover(index: number) {
		hoveredIndex = index;
		if (!wrapEl || typeof window === 'undefined') {
			tipPos = null;
			return;
		}
		const rect = wrapEl.getBoundingClientRect();
		const right = Math.max(8, window.innerWidth - rect.right);
		const below = rect.top < 120;
		tipPos = { top: below ? rect.bottom + 6 : rect.top - 6, right, below };
	}

	function clearHover() {
		hoveredIndex = null;
		tipPos = null;
	}

	// The readout is placed once in viewport coordinates; hide it rather than
	// leave it floating when anything scrolls or the window resizes.
	$effect(() => {
		if (!hoveredSummary) return;
		return hideOnViewportChange(clearHover);
	});

	$effect(() => {
		if (!hoveredSummary || !tipEl) return;
		if (typeof tipEl.showPopover === 'function') {
			try {
				tipEl.showPopover();
			} catch {
				// Ignore if already open or unsupported in test environments.
			}
		}
		return () => {
			if (tipEl && typeof tipEl.hidePopover === 'function') {
				try {
					tipEl.hidePopover();
				} catch {
					// Ignore if already closed.
				}
			}
		};
	});
</script>

{#if sparkline.hasData && sparkline.summaries.length > 0}
	<div
		bind:this={wrapEl}
		class="spark-wrap"
		onmouseleave={clearHover}
		role="group"
		aria-label={`${metricLabel} across lead windows`}
	>
		<svg
			class="spark-svg"
			viewBox={`0 0 ${sparkline.width} ${sparkline.height}`}
			aria-hidden="true"
		>
			{#if sparkline.zeroY != null}
				<line
					x1={0}
					y1={sparkline.zeroY}
					x2={sparkline.width}
					y2={sparkline.zeroY}
					class="zero-line"
				/>
			{/if}

			{#if activeSummary}
				<line
					x1={activeSummary.x}
					y1={2}
					x2={activeSummary.x}
					y2={sparkline.height - 2}
					class="active-guide"
				/>
			{/if}

			{#if hoveredSummary && hoveredSummary.windowIndex !== activeWindowIndex}
				<line
					x1={hoveredSummary.x}
					y1={2}
					x2={hoveredSummary.x}
					y2={sparkline.height - 2}
					class="hover-guide"
				/>
			{/if}

			{#if sparkline.reference}
				{#each sparkline.reference.segments as d (d)}
					<path
						{d}
						fill="none"
						stroke={sparkline.reference.color}
						stroke-width="1.2"
						stroke-dasharray="3 2.5"
						stroke-linecap="round"
						opacity="0.8"
					/>
				{/each}
				{#each sparkline.reference.points as pt (pt.windowIndex)}
					{#if pt.windowIndex === activeWindowIndex || pt.windowIndex === hoveredIndex || pt.isolated}
						<circle
							cx={pt.x}
							cy={pt.y}
							r={pt.windowIndex === activeWindowIndex ? 2.2 : 1.9}
							fill="var(--color-surface)"
							stroke={sparkline.reference.color}
							stroke-width="1.2"
						/>
					{/if}
				{/each}
			{/if}

			{#each sparkline.models as series (series.key)}
				{#each series.segments as d (d)}
					<path
						{d}
						fill="none"
						stroke={series.color}
						stroke-width="1.6"
						stroke-linecap="round"
						stroke-linejoin="round"
					/>
				{/each}
				{#each series.points as pt (pt.windowIndex)}
					{@const isActive = pt.windowIndex === activeWindowIndex}
					{@const isHovered = pt.windowIndex === hoveredIndex}
					{#if isActive}
						<circle
							cx={pt.x}
							cy={pt.y}
							r={isHovered ? 3.5 : 3}
							fill={series.color}
							stroke="var(--color-surface)"
							stroke-width="1.25"
						/>
					{:else if isHovered || pt.isolated}
						<circle
							cx={pt.x}
							cy={pt.y}
							r={isHovered ? 2.6 : 2.1}
							fill="var(--color-surface)"
							stroke={series.color}
							stroke-width="1.35"
						/>
					{/if}
				{/each}
			{/each}
		</svg>

		<div class="hit-strip">
			{#each sparkline.summaries as summary (summary.window)}
				<button
					type="button"
					tabindex="-1"
					class="hit-btn"
					class:active={summary.windowIndex === activeWindowIndex}
					aria-label={`${metricLabel}: ${summary.label}`}
					aria-pressed={summary.windowIndex === activeWindowIndex}
					onclick={() => onSelectWindow(summary.window)}
					onmouseenter={() => showHover(summary.windowIndex)}
					onfocus={() => showHover(summary.windowIndex)}
					onblur={() => {
						if (hoveredIndex === summary.windowIndex) clearHover();
					}}
				></button>
			{/each}
		</div>

		{#if hoveredSummary}
			<div
				bind:this={tipEl}
				popover="manual"
				class="spark-tip"
				class:fixed-tip={tipPos != null}
				class:below-tip={tipPos?.below === true}
				style={tipPos ? `top: ${tipPos.top}px; right: ${tipPos.right}px;` : undefined}
				role="tooltip"
			>
				<div class="tip-head">{hoveredSummary.label}</div>
				<div class="tip-rows">
					{#each hoveredSummary.values as item (item.key)}
						<div class="tip-row" class:ref={item.isReference}>
							<span class="tip-label">
								{#if item.isReference}
									<i class="swatch-dashed" style={`border-color: ${item.color}`}></i>
								{:else}
									<i class="swatch-dot" style={`background: ${item.color}`}></i>
								{/if}
								{item.label}
							</span>
							<span class="tip-val">{item.formatted}</span>
						</div>
					{/each}
				</div>
			</div>
		{/if}
	</div>
{:else}
	<span class="spark-empty" aria-hidden="true">—</span>
{/if}

<style>
	.spark-wrap {
		position: relative;
		display: inline-flex;
		align-items: center;
		width: 6.25rem;
		min-width: 5.5rem;
		height: 1.9rem;
		vertical-align: middle;
	}

	.spark-svg {
		width: 100%;
		height: 100%;
		display: block;
		overflow: visible;
	}

	.zero-line {
		stroke: var(--color-text-dim);
		stroke-width: 0.75;
		opacity: 0.5;
	}

	.active-guide {
		stroke: var(--color-accent);
		stroke-width: 1;
		opacity: 0.35;
	}

	.hover-guide {
		stroke: var(--color-text-dim);
		stroke-width: 1;
		stroke-dasharray: 2 2;
		opacity: 0.5;
	}

	.hit-strip {
		position: absolute;
		inset: 0;
		display: flex;
		align-items: stretch;
	}

	.hit-btn {
		flex: 1 1 0;
		min-width: 0;
		padding: 0;
		border: none;
		background: transparent;
		cursor: pointer;
		border-radius: 0.2rem;
	}

	.hit-btn:hover {
		background: rgba(47, 111, 99, 0.06);
	}

	.hit-btn:focus-visible {
		outline: 2px solid var(--color-accent);
		outline-offset: -1px;
	}

	.spark-tip {
		position: absolute;
		inset: auto;
		margin: 0;
		bottom: calc(100% + 0.35rem);
		right: 0;
		z-index: 1200;
		min-width: 10.5rem;
		max-width: min(16rem, calc(100vw - 1rem));
		padding: 0.45rem 0.6rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		background: var(--color-surface-raised);
		box-shadow: 0 0.45rem 1.25rem rgba(36, 33, 29, 0.14);
		color: var(--color-text);
		font-family: var(--font-body);
		font-size: 0.76rem;
		line-height: 1.35;
		text-align: left;
		pointer-events: none;
		white-space: nowrap;
	}

	.spark-tip.fixed-tip {
		position: fixed;
		bottom: auto;
		transform: translateY(-100%);
	}

	.spark-tip.fixed-tip.below-tip {
		transform: none;
	}

	.tip-head {
		font-weight: 700;
		color: var(--color-text);
		margin-bottom: 0.25rem;
		padding-bottom: 0.2rem;
		border-bottom: 1px solid var(--color-border-subtle);
	}

	.tip-rows {
		display: flex;
		flex-direction: column;
		gap: 0.18rem;
	}

	.tip-row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.75rem;
	}

	.tip-row.ref {
		color: var(--color-text-muted);
		font-style: italic;
	}

	.tip-label {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		min-width: 0;
	}

	.swatch-dot {
		width: 0.45rem;
		height: 0.45rem;
		border-radius: 50%;
		flex: none;
	}

	.swatch-dashed {
		width: 0.65rem;
		height: 0;
		border-top: 2px dashed;
		flex: none;
	}

	.tip-val {
		font-family: var(--font-mono);
		font-weight: 600;
		color: var(--color-text);
	}

	.spark-empty {
		color: var(--color-text-dim);
		font-family: var(--font-mono);
		font-size: 0.74rem;
	}
</style>
