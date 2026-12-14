<script lang="ts">
	/**
	 * Single-active-window metrics × models portrait with inline cross-window sparklines.
	 *
	 * Displays all metric families together for the active lead window so cross-metric
	 * disagreement stays immediately visible. Numeric cells are read-only; the
	 * parent owns the lead-window rail, and clicking a window on any row's
	 * sparkline switches it too.
	 */
	import {
		disagreeingMetricsForWindow,
		onsetTradeOff,
		sharedReferenceLabel,
		type Portrait,
		type PortraitRow
	} from '#lib/metric-portrait.js';
	import {
		displayMetricUnit,
		isPercentageMetric,
		metricDomain,
		windowLabel
	} from '#lib/metric-metadata.js';
	import { buildRowSparkline } from '#lib/metric-sparkline.js';
	import { formatSkillValue } from '#lib/skill-series.js';
	import InfoTip from './InfoTip.svelte';
	import MetricSparkline from './MetricSparkline.svelte';

	type ColoredModel = {
		key: string;
		label: string;
		color: string;
	};

	type Props = {
		portrait: Portrait;
		activeWindow: string;
		coloredModels: ColoredModel[];
		onSelectWindow: (window: string) => void;
		ensembleConsensusNote?: string | null;
	};

	let {
		portrait,
		activeWindow,
		coloredModels,
		onSelectWindow,
		ensembleConsensusNote = null
	}: Props = $props();

	let hoveredColumn = $state<string | null>(null);

	const GROUPS = $derived([
		{
			key: 'onset' as const,
			label: ensembleConsensusNote
				? `Onset timing — regional average · ${ensembleConsensusNote}`
				: 'Onset timing — regional average',
			matches: (row: PortraitRow) =>
				row.group === 'spatial' && metricDomain(row.metric, row.unit) === 'onset'
		},
		{
			key: 'rainfall' as const,
			label: 'Daily rainfall — regional average',
			matches: (row: PortraitRow) =>
				row.group === 'spatial' && metricDomain(row.metric, row.unit) === 'rainfall'
		},
		{
			key: 'probabilistic' as const,
			label: 'Probabilistic onset — pooled over the region',
			matches: (row: PortraitRow) => row.group === 'probabilistic'
		}
	]);

	const colorByModelKey = $derived(new Map(coloredModels.map((m) => [m.key, m.color])));
	const showSparklines = $derived(portrait.windows.length > 1);
	const activeWindowIndex = $derived(Math.max(0, portrait.windows.indexOf(activeWindow)));
	const disagreeing = $derived(disagreeingMetricsForWindow(portrait.rows, activeWindow));
	const tradeOff = $derived(onsetTradeOff(portrait.rows, activeWindow));
	const totalColumns = $derived(1 + portrait.columns.length + 1 + (showSparklines ? 1 : 0));

	const referenceHeader = $derived(sharedReferenceLabel(portrait.rows));
	const rowsHaveOwnReference = $derived(referenceHeader === 'Reference');

	function rowsFor(group: (typeof GROUPS)[number]): PortraitRow[] {
		return portrait.rows.filter(group.matches);
	}

	/** Names a group's reference in its heading when rows don't share one column-wide. */
	function groupHeading(group: (typeof GROUPS)[number], rows: PortraitRow[]): string {
		if (!rowsHaveOwnReference) return group.label;
		const label = sharedReferenceLabel(rows);
		return label === 'Reference' ? group.label : `${group.label} · against ${label}`;
	}

	const GOOD = '47, 111, 99'; // --color-accent
	const BAD = '166, 84, 60'; // muted rust; earthier than --color-danger on paper

	function cellStyle(cell: { value: number | null; skill: number | null }): string {
		if (cell.value == null || cell.skill == null) return '';
		const magnitude = Math.min(Math.abs(cell.skill), 1);
		if (magnitude < 0.02) return '';
		const alpha = 0.08 + magnitude * 0.42;
		return `background: rgba(${cell.skill < 0 ? BAD : GOOD}, ${alpha.toFixed(3)})`;
	}

	function formatValue(row: PortraitRow, value: number | null): string {
		if (value == null) return '—';
		if (isPercentageMetric(row.metric, row.unit)) return `${(value * 100).toFixed(1)}%`;
		if (row.unit === 'days') return value.toFixed(1);
		if (row.unit === 'mm' || row.unit === 'mm/day') return value.toFixed(2);
		return formatSkillValue(value);
	}

	function dimmed(key: string): boolean {
		return hoveredColumn !== null && hoveredColumn !== key;
	}
</script>

<section class="portrait" aria-label="All metrics by model and lead time">
	<div class="head">
		<div class="head-title">
			<h3>All metrics</h3>
			{#if activeWindow}
				<span class="window-pill">{windowLabel(activeWindow)}</span>
			{/if}
		</div>
		{#if activeWindow && (disagreeing.length > 0 || tradeOff)}
			<div class="notes">
				{#if disagreeing.length > 0}
					<span class="note">
						<span class="mark" aria-hidden="true">◆</span>
						{disagreeing.map((row) => row.label).join(', ')}
						{disagreeing.length === 1 ? 'ranks' : 'rank'} the models differently from the other metrics
					</span>
				{/if}
				{#if tradeOff}
					<span class="note">
						Trade-off: {tradeOff.fewestFalseAlarms} has the fewest false alarms, {tradeOff.fewestMisses}
						the fewest misses
					</span>
				{/if}
			</div>
		{/if}
	</div>

	{#if portrait.rows.length === 0}
		<p class="empty">No metrics available for this run set.</p>
	{:else}
		<div class="scroll">
			<table>
				<thead>
					<tr>
						<th scope="col" class="mh">Metric</th>
						{#each portrait.columns as column (column.key)}
							{@const dotColor = colorByModelKey.get(column.key)}
							<th
								scope="col"
								class="ch"
								class:dim={dimmed(column.key)}
								onmouseenter={() => (hoveredColumn = column.key)}
								onmouseleave={() => (hoveredColumn = null)}
							>
								<span class="col-head">
									{#if dotColor}
										<i class="col-dot" style={`background: ${dotColor}`} aria-hidden="true"></i>
									{/if}
									<span>{column.label}</span>
								</span>
							</th>
						{/each}
						<th scope="col" class="ch refh">{referenceHeader}</th>
						{#if showSparklines}
							<th scope="col" class="ch sparkh">Across lead windows</th>
						{/if}
					</tr>
				</thead>
				{#each GROUPS as group (group.key)}
					{@const rows = rowsFor(group)}
					{#if rows.length > 0}
						<tbody>
							<tr class="grouprow">
								<td colspan={totalColumns}>
									{groupHeading(group, rows)}
								</td>
							</tr>
							{#each rows as row (row.metric)}
								{@const unitLabel = displayMetricUnit(row.metric, row.unit)}
								{@const flagged = row.disagreeingWindows.includes(activeWindow)}
								{@const cells = row.cellsByWindow[activeWindow] ?? []}
								{@const refVal = row.referenceByWindow[activeWindow] ?? null}
								<tr class="datarow">
									<th scope="row" class="mn">
										<span class="mn-inner">
											<span class="mlabel">{row.label}</span>
											{#if unitLabel}
												<span class="unit">{unitLabel}</span>
											{/if}
											{#if row.description}
												<InfoTip text={row.description} />
											{/if}
											{#if flagged}
												<span
													class="rowflag"
													title="{row.label} ranks the models differently from the other metrics in {windowLabel(
														activeWindow
													)}"
												>
													◆
												</span>
											{/if}
										</span>
									</th>
									{#each cells as cell (cell.key)}
										<td
											class="c"
											class:dim={dimmed(cell.key)}
											class:best={cell.isBest}
											style={cellStyle(cell)}
											title={cell.worseThanReference && row.referenceLabel
												? `Worse than ${row.referenceLabel}`
												: undefined}
										>
											{formatValue(row, cell.value)}
										</td>
									{/each}
									<td class="c ref" title={row.referenceLabel ?? undefined}>
										{formatValue(row, refVal)}
									</td>
									{#if showSparklines}
										<td class="spark-cell">
											<MetricSparkline
												sparkline={buildRowSparkline(
													row,
													portrait.windows,
													coloredModels,
													formatValue,
													row.referenceLabel ?? 'Reference'
												)}
												{activeWindowIndex}
												{onSelectWindow}
												metricLabel={row.label}
											/>
										</td>
									{/if}
								</tr>
							{/each}
						</tbody>
					{/if}
				{/each}
			</table>
		</div>

		<div class="foot">
			<div class="scale">
				<span class="ramp" aria-hidden="true">
					<span class="sw b3"></span><span class="sw b2"></span><span class="sw b1"></span>
					<span class="sw zero"></span>
					<span class="sw g1"></span><span class="sw g2"></span><span class="sw g3"></span>
				</span>
				<span class="stxt">
					{#if rowsHaveOwnReference}
						Teal = better than the row's reference · Rust = worse than it
					{:else}
						Teal = better than {referenceHeader} · Rust = worse than {referenceHeader}
					{/if}
					· Bold = best model in {windowLabel(activeWindow)} · Unshaded = no baseline or within 2%.
				</span>
			</div>
			{#if showSparklines}
				<p class="spark-note">
					Each sparkline scales to its own row's range; the dashed line is the row's reference and
					solid dots mark the selected window. Click any point on a sparkline to switch windows.
				</p>
			{/if}
			<p class="na">
				Not computed by this benchmark: {portrait.notComputed.join(', ')}. An absent metric is not a
				passing score — {portrait.notComputed.includes('Reliability')
					? 'calibration and ensemble spread are unmeasured here.'
					: 'ensemble spread and full-distribution scores are unmeasured here.'}
			</p>
		</div>
	{/if}
</section>

<style>
	.portrait {
		display: flex;
		flex-direction: column;
		gap: 0.65rem;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.65rem;
		background: var(--color-surface);
		overflow: hidden;
	}

	.head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 0.5rem 0.75rem;
		flex-wrap: wrap;
		padding: 0.65rem 1rem;
		background: var(--color-surface-muted);
		border-bottom: 1px solid var(--color-border-subtle);
	}

	.head-title {
		display: inline-flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.45rem 0.65rem;
	}

	h3 {
		margin: 0;
		font-size: 0.76rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.08em;
		color: var(--color-text-dim);
	}

	.window-pill {
		font-size: 0.76rem;
		font-weight: 600;
		color: var(--color-accent);
		background: var(--color-accent-light);
		border: 1px solid var(--color-accent-border);
		border-radius: 999rem;
		padding: 0.06rem 0.45rem;
	}

	.notes {
		display: flex;
		flex-direction: column;
		align-items: flex-end;
		gap: 0.15rem;
		max-width: 36rem;
		text-align: right;
	}

	.note {
		font-size: 0.78rem;
		color: var(--color-text-muted);
		line-height: 1.4;
	}

	.mark {
		color: var(--color-status-warning);
	}

	.empty {
		margin: 0;
		padding: 1rem;
		font-size: 0.85rem;
		color: var(--color-text-dim);
	}

	.scroll {
		overflow-x: auto;
		padding: 0 1rem;
	}

	table {
		border-collapse: collapse;
		width: 100%;
	}

	th {
		font-size: 0.72rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--color-text-dim);
		padding: 0.35rem 0.35rem 0.4rem;
		text-align: center;
		vertical-align: bottom;
		border-bottom: 1px solid var(--color-border);
	}

	th.mh {
		position: sticky;
		left: 0;
		z-index: 2;
		background: var(--color-surface);
		text-align: left;
		padding-left: 0.25rem;
	}

	th.ch {
		white-space: normal;
		text-wrap: balance;
		line-height: 1.25;
	}

	.col-head {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 0.28rem;
		max-width: 7.5rem;
	}

	.col-dot {
		width: 0.45rem;
		height: 0.45rem;
		border-radius: 50%;
		flex: none;
	}

	th.refh {
		font-style: italic;
		white-space: normal;
		text-wrap: balance;
		max-width: 6.5rem;
	}

	th.sparkh {
		text-align: right;
		padding-right: 0.25rem;
		white-space: normal;
		text-wrap: balance;
		max-width: 6.5rem;
	}

	th.dim {
		opacity: 0.4;
	}

	.grouprow td {
		font-size: 0.72rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: var(--color-text-dim);
		padding: 0.7rem 0.25rem 0.25rem;
	}

	th.mn {
		position: sticky;
		left: 0;
		z-index: 1;
		background: var(--color-surface);
		text-align: left;
		text-transform: none;
		letter-spacing: 0;
		font-size: 0.84rem;
		font-weight: 500;
		font-family: var(--font-body);
		color: var(--color-text);
		border-bottom: 1px solid var(--color-border-subtle);
		white-space: normal;
		line-height: 1.25;
		padding: 0.32rem 0.45rem 0.32rem 0.25rem;
	}

	th.mn:hover,
	th.mn:focus-within {
		z-index: 20;
	}

	.mn-inner {
		display: inline-flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.25rem;
	}

	.unit {
		color: var(--color-text-dim);
		font-size: 0.76rem;
	}

	.rowflag {
		color: var(--color-status-warning);
		font-size: 0.72rem;
		cursor: help;
	}

	td.c {
		font-family: var(--font-mono);
		font-size: 0.82rem;
		text-align: center;
		padding: 0.32rem 0.35rem;
		border: 1px solid var(--color-surface);
		border-bottom: 1px solid var(--color-border-subtle);
		color: var(--color-text);
		white-space: nowrap;
	}

	td.c.best {
		font-weight: 700;
	}

	td.c.ref {
		color: var(--color-text-muted);
		font-style: italic;
		background: var(--color-surface-muted);
	}

	td.c.dim {
		opacity: 0.3;
	}

	td.spark-cell {
		text-align: right;
		padding: 0.15rem 0.2rem 0.15rem 0.35rem;
		border-bottom: 1px solid var(--color-border-subtle);
		white-space: nowrap;
	}

	.foot {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
		padding: 0.2rem 1rem 0.85rem;
	}

	.scale {
		display: flex;
		align-items: center;
		gap: 0.15rem;
		flex-wrap: wrap;
	}

	.ramp {
		display: flex;
		gap: 1px;
		flex: none;
	}

	.sw {
		width: 0.8rem;
		height: 0.5rem;
		border-radius: 0.12rem;
		flex: none;
	}

	.b3 {
		background: rgba(166, 84, 60, 0.5);
	}

	.b2 {
		background: rgba(166, 84, 60, 0.29);
	}

	.b1 {
		background: rgba(166, 84, 60, 0.14);
	}

	.zero {
		background: var(--color-surface);
		box-shadow: inset 0 0 0 1px var(--color-border);
	}

	.g1 {
		background: rgba(47, 111, 99, 0.14);
	}

	.g2 {
		background: rgba(47, 111, 99, 0.29);
	}

	.g3 {
		background: rgba(47, 111, 99, 0.5);
	}

	.stxt {
		margin-left: 0.35rem;
		font-size: 0.76rem;
		color: var(--color-text-dim);
		line-height: 1.4;
	}

	.spark-note,
	.na {
		margin: 0;
		font-size: 0.76rem;
		line-height: 1.45;
		color: var(--color-text-dim);
	}
</style>
