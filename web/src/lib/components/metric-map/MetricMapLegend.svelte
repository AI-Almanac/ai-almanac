<script lang="ts">
	import { formatDayOfYear } from '#lib/doy.js';
	import { scaleEnd } from './colourRange';
	import { parseKey } from './layerKeys';
	import { isHigherBetterMetric, isNeutralDeltaMetric, modelDisplayName } from './mapUi';
	import type { LayerState, MapViewMode } from './types';

	type VisibleLayer = LayerState & { key: string };

	type Props = {
		visibleLayers: VisibleLayer[];
		viewMode: MapViewMode;
		metricLabel: (metricValue: string) => string;
		windowLabelFor: (windowValue: string | undefined) => string;
	};

	let { visibleLayers, viewMode, metricLabel, windowLabelFor }: Props = $props();

	function isDayOfYear(metric: string, unit: string): boolean {
		return metric === 'climatology_onset_doy' || unit === 'day_of_year';
	}

	function formatBound(value: number, metric: string, unit: string): string {
		return isDayOfYear(metric, unit) ? formatDayOfYear(value) : value.toFixed(2);
	}
</script>

{#if visibleLayers.length > 0}
	<div class="legend">
		{#if viewMode === 'swipe' && visibleLayers.length === 2}
			{@const vl = visibleLayers[0]}
			{@const { metric: vMetric } = parseKey(vl.key)}
			{@const gradient = `linear-gradient(to right, ${vl.stops.join(', ')})`}
			<div class="legend-title">
				{metricLabel(vMetric)}
				<span class="legend-delta-badge">Shared swipe scale</span>
			</div>
			<div class="scale-bar" style="background: {gradient}"></div>
			<div class="scale-labels">
				<span>{scaleEnd(vl.data.min.toFixed(2), 'low', vl.clipped?.low)}</span>
				<span class="scale-unit">({vl.data.unit})</span>
				<span>{scaleEnd(vl.data.max.toFixed(2), 'high', vl.clipped?.high)}</span>
			</div>
		{:else}
			{#each visibleLayers as vl, i}
				{@const {
					modelName: vModel,
					metric: vMetric,
					window: vWindow,
					referenceWindow
				} = parseKey(vl.key)}
				{@const gradient = `linear-gradient(to right, ${vl.stops.join(', ')})`}
				{@const displayName = modelDisplayName(vModel)}
				{@const referenceName = vl.referenceModelName
					? modelDisplayName(vl.referenceModelName)
					: null}
				{@const isDoy = isDayOfYear(vMetric, vl.data.unit)}
				{#if i > 0}<div class="legend-divider"></div>{/if}
				<div class="legend-title">
					{#if isDoy}
						Observed climatology — {metricLabel(vMetric)}
					{:else}
						{displayName} · {windowLabelFor(vWindow)} — {metricLabel(vMetric)}
					{/if}
					{#if vl.isDelta && referenceName}
						<span class="legend-delta-badge">
							Δ vs {referenceName} · {windowLabelFor(referenceWindow)}
						</span>
					{/if}
				</div>
				<div class="scale-bar" style="background: {gradient}"></div>
				{#if vl.isDelta && vl.deltaMaxAbs != null}
					<div class="scale-labels delta">
						<span>{scaleEnd(`−${vl.deltaMaxAbs.toFixed(3)}`, 'low', vl.clipped?.low)}</span>
						<span class="scale-unit">
							{isNeutralDeltaMetric(vMetric)
								? '(negative)'
								: isHigherBetterMetric(vMetric)
									? '(worse)'
									: '(better)'}
						</span>
						<span>0</span>
						<span class="scale-unit">
							{isNeutralDeltaMetric(vMetric)
								? '(positive)'
								: isHigherBetterMetric(vMetric)
									? '(better)'
									: '(worse)'}
						</span>
						<span>{scaleEnd(`+${vl.deltaMaxAbs.toFixed(3)}`, 'high', vl.clipped?.high)}</span>
					</div>
				{:else}
					<div class="scale-labels">
						<span>
							{scaleEnd(formatBound(vl.data.min, vMetric, vl.data.unit), 'low', vl.clipped?.low)}
						</span>
						<span class="scale-unit">({isDoy ? 'normal onset date' : vl.data.unit})</span>
						<span>
							{scaleEnd(formatBound(vl.data.max, vMetric, vl.data.unit), 'high', vl.clipped?.high)}
						</span>
					</div>
				{/if}
			{/each}
		{/if}
	</div>
{/if}

<style>
	.legend {
		background: rgba(255, 255, 255, 0.92);
		padding: 0.45rem 0.6rem;
		border-radius: 0.4rem;
		box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
		border: 1px solid #ccc;
		width: min(24rem, 100%);
		display: flex;
		flex-direction: column;
		gap: 0.1rem;
	}

	:global(body.figure-lightbox-open .map-root) .legend,
	:global(.map-root.fullscreen.obscured-by-lightbox) .legend {
		display: none;
	}

	.legend-title {
		font-size: var(--text-size-caption);
		font-weight: 700;
		color: #333;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		margin-bottom: 0.22rem;
		text-align: center;
		overflow-wrap: anywhere;
		text-wrap: balance;
	}

	.legend-divider {
		height: 1px;
		background: #e5e5e5;
		margin: 0.4rem 0;
	}

	.legend-delta-badge {
		display: inline-block;
		font-size: var(--text-size-caption);
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.06em;
		color: #555;
		background: #eee;
		border: 1px solid #ccc;
		padding: 0.05rem 0.3rem;
		border-radius: 0.2rem;
		margin-left: 0.3rem;
		vertical-align: middle;
	}

	.scale-bar {
		height: 8px;
		border-radius: 2px;
		margin-bottom: 0.15rem;
	}

	.scale-labels {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 0 0.5rem;
		font-size: var(--text-size-caption);
		font-family: var(--font-mono);
		color: #555;
	}

	@container (max-width: 24rem) {
		.legend-title {
			font-size: 0.68rem;
			letter-spacing: 0.02em;
			line-height: 1.35;
		}
		.legend-delta-badge {
			display: block;
			margin-left: 0;
		}
		.delta {
			display: grid;
			grid-template-columns: 1fr auto 1fr;
			column-gap: 0.2rem;
			font-size: 0.68rem;
		}
		.delta .scale-unit {
			grid-row: 2;
			font-size: inherit;
		}
		.delta :nth-child(4),
		.delta :last-child {
			grid-column: 3;
			text-align: right;
		}
	}
	.scale-unit {
		color: #666;
		font-size: var(--text-size-caption);
	}
</style>
