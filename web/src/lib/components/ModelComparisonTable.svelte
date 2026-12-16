<script lang="ts">
	import type { JobMetrics, MetricDefinition } from '#lib/api/index.js';
	import { coverageNotice } from '#lib/benchmark-coverage.js';
	import {
		compareModels,
		comparisonWindows,
		type ComparisonColumn,
		type ModelNamed
	} from '#lib/metric-comparison.js';
	import {
		METRIC_DOMAIN_LABEL,
		metricDomain,
		metricMap,
		windowLabel,
		type MetricDomain
	} from '#lib/metric-metadata.js';

	interface Props {
		jobs: ModelNamed[];
		metrics: JobMetrics[];
		definitions: MetricDefinition[];
		/** The window to open on when the run has it. */
		initialWindow?: string;
		onWindowChange?: (value: string) => void;
		comparable?: boolean;
		/** Mark climatology when it is the best on a metric, as the by-zone table does. */
		baselineCompetes?: boolean;
	}

	type ColumnGroup = {
		domain: MetricDomain;
		label: string;
		columns: Array<{ column: ComparisonColumn; cellIndex: number }>;
	};

	const DOMAIN_ORDER: MetricDomain[] = ['onset', 'rainfall'];

	let {
		jobs,
		metrics,
		definitions,
		initialWindow,
		onWindowChange,
		comparable = true,
		baselineCompetes = false
	}: Props = $props();

	const windows = $derived(comparisonWindows(metrics));
	let chosen = $state<string | null>(null);
	const window = $derived(
		!onWindowChange && chosen && windows.includes(chosen)
			? chosen
			: (windows.find((w) => w === initialWindow) ?? windows[0] ?? null)
	);
	const comparison = $derived(
		window
			? compareModels(jobs, metrics, window, metricMap(definitions), { baselineCompetes })
			: null
	);
	const coverage = $derived(window && coverageNotice(metrics, window));
	const columnGroups = $derived.by((): ColumnGroup[] => {
		if (!comparison) return [];
		return DOMAIN_ORDER.map((domain) => ({
			domain,
			label: METRIC_DOMAIN_LABEL[domain],
			columns: comparison.columns
				.map((column, cellIndex) => ({ column, cellIndex }))
				.filter(({ column }) => metricDomain(column.metric, column.unit) === domain)
		})).filter((group) => group.columns.length > 0);
	});
</script>

{#if comparison && comparison.rows.length > 0}
	<figure class="comparison">
		<div class="head">
			<p class="title">Models side by side</p>
			{#if windows.length > 1}
				<div class="windows" role="group" aria-label="Lead-time window">
					{#each windows as w (w)}
						<button
							type="button"
							class:active={w === window}
							aria-pressed={w === window}
							onclick={() => (onWindowChange ? onWindowChange(w) : (chosen = w))}
						>
							{windowLabel(w)}
						</button>
					{/each}
				</div>
			{/if}
		</div>
		<div class="scroll">
			<table>
				<thead>
					<tr>
						<th scope="col" rowspan="2">Model</th>
						{#each columnGroups as group, groupIndex (group.domain)}
							<th
								scope="colgroup"
								colspan={group.columns.length}
								class="group-header"
								class:group-start={groupIndex > 0}
							>
								{group.label}
							</th>
						{/each}
					</tr>
					<tr>
						{#each columnGroups as group, groupIndex (group.domain)}
							{#each group.columns as { column }, colIndex (column.metric)}
								<th
									scope="col"
									class="num"
									class:group-start={groupIndex > 0 && colIndex === 0}
									title={column.label}
								>
									{column.label}
								</th>
							{/each}
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each comparison.rows as row (row.jobId ?? 'climatology')}
						<tr class:climatology={row.climatology}>
							<th scope="row">{row.model}</th>
							{#each columnGroups as group, groupIndex (group.domain)}
								{#each group.columns as { column, cellIndex }, colIndex (column.metric)}
									{@const cell = row.cells[cellIndex]}
									<td
										class="num"
										class:best={comparable && cell.best}
										class:group-start={groupIndex > 0 && colIndex === 0}
									>
										{cell.text}
									</td>
								{/each}
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		<figcaption>
			{#if coverage}<strong>{coverage}</strong>{/if}
			Means over scored cells for {windowLabel(comparison.window).toLowerCase()}.
			{#if !comparable}
				Model rankings are hidden because the onset definitions differ.
			{:else if comparison.unequalCoverage}
				Rankings are hidden where the models cannot be compared on the same cells.
			{:else if baselineCompetes}
				Bold values lead each column, including the climatology baseline.
			{:else}
				Bold values lead each column among the models. The last row shows climatology.
			{/if}
		</figcaption>
	</figure>
{/if}

<style>
	.comparison {
		container-type: inline-size;
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
		margin: 0;
	}
	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.4rem 1rem;
	}
	.title {
		margin: 0;
		font-size: 0.72rem;
		font-weight: 600;
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	.windows {
		display: flex;
		flex-wrap: wrap;
		gap: 0.2rem;
	}
	.windows button {
		white-space: nowrap;
		padding: 0.15rem 0.55rem;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font: inherit;
		font-size: 0.76rem;
		cursor: pointer;
	}
	.windows button.active {
		border-color: var(--color-accent);
		color: var(--color-accent);
		font-weight: 600;
	}
	.scroll {
		overflow: auto;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.4rem;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.8rem;
	}
	th,
	td {
		padding: 0.3rem 0.6rem;
		border-bottom: 1px solid var(--color-border-subtle);
		text-align: left;
		white-space: nowrap;
	}
	thead th {
		background: var(--color-surface-muted);
		font-weight: 600;
	}
	thead th.group-header {
		font-size: 0.68rem;
		font-weight: 700;
		letter-spacing: 0.05em;
		text-transform: uppercase;
		color: var(--color-text-muted);
		text-align: center;
	}
	.group-start {
		border-left: 1px solid var(--color-border);
	}
	tbody th {
		font-weight: 500;
	}
	.num {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	.best {
		font-weight: 700;
	}
	.climatology {
		color: var(--color-text-muted);
	}
	tbody tr:last-child td,
	tbody tr:last-child th {
		border-bottom: 0;
	}
	figcaption {
		margin: 0;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
		text-wrap: pretty;
	}

	figcaption strong {
		color: var(--color-text);
	}

	@container (max-width: 32rem) {
		.windows {
			width: 100%;
		}
		.windows button {
			flex: 1 1 auto;
			padding-inline: var(--space-1);
		}
		th,
		td {
			padding-inline: var(--space-1);
			font-size: var(--text-size-caption);
		}
		th {
			white-space: normal;
			line-height: 1.25;
			text-wrap: balance;
		}
		thead .num {
			vertical-align: bottom;
		}
	}

	@container (max-width: 18rem) {
		.windows button {
			flex-basis: 40%;
		}
	}
</style>
