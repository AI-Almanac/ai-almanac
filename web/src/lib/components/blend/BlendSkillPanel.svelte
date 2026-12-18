<script lang="ts">
	/**
	 * The blend's forecast skill: pooled scores per model, and a switchable
	 * lead-time curve.
	 *
	 * Replaces the earlier BlendSkillChart, which plotted only the Area Under ROC
	 * Curve — the one metric on which the blend and climatology are nearly
	 * indistinguishable — and clamped its y axis to [0, 1] so a model worse than
	 * climatology could not be drawn as worse. Both come from
	 * #lib/components/SkillCurveChart now, shared with the benchmarks page.
	 */
	import type { BlendModel, MetricDefinition } from '#lib/api/index.js';
	import { BLEND_COLOR, DAY_BLEND_COLOR, modelColor } from '#lib/chart-colors.js';
	import SegmentedTabs, { type SegmentedTabOption } from '#lib/components/SegmentedTabs.svelte';
	import SkillCurveChart from '#lib/components/SkillCurveChart.svelte';
	import { loadMetricDefinitions } from '#lib/metric-metadata.js';
	import { skillAgainstReference, skillScaleFor } from '#lib/metric-portrait.js';
	import { formatSkillValue, type LeadBin, type SkillCurveSeries } from '#lib/skill-series.js';
	import type { AreaExportContext } from '#lib/components/metric-map/exportTitle.js';
	import type { MapInitialView } from '#lib/components/metric-map/initialView.js';
	import BlendSkillMap from './BlendSkillMap.svelte';
	import {
		LEAD_METRICS,
		OVERALL_METRICS,
		SKILL_AXES,
		blendLabel,
		isBlendModel,
		isDefaultVisibleSeries,
		type LeadMetric,
		type OverallMetric,
		type SkillRow
	} from './blend-summary';

	// revision changes when the blend's results grow (a day-level blend that
	// trained apart finishing), so the map reloads its per-point skill.
	// mapView and mapExport pass a host's defaults for the skill map straight through.
	let {
		series,
		jobId,
		revision = '',
		mapView,
		mapExport
	}: {
		series: SkillRow[];
		jobId: string;
		revision?: string;
		mapView?: MapInitialView;
		mapExport?: AreaExportContext;
	} = $props();

	// Diverging fill encoding exactly one quantity: skill relative to Traditional
	// Climatology. Same hues as cellStyle in MetricPortrait.svelte, but a shallower
	// ramp: a raw forecast model here scores around -1 against that baseline, so the
	// portrait's 0.50 ceiling saturates most of this table and the eye lands on the
	// worst row instead of on the blend. Peaks at 0.32 instead.
	const GOOD = '47, 111, 99'; // --color-accent
	const BAD = '166, 84, 60'; // muted rust; earthier than --color-danger on paper
	const TINT_FLOOR = 0.06;
	const TINT_RANGE = 0.26;

	/**
	 * Week bins are ordinal, so `day` is only an x position. That is what lets the
	 * open-ended "Later" bin sit on the axis without pretending to be a lead day.
	 */
	const leads: LeadBin[] = SKILL_AXES.map((label, day) => ({ day, label }));

	const baseline = $derived(series.find((row) => row.isBaseline) ?? null);

	/** Per-lead Brier Skill Score needs the baseline row; without it, it is null. */
	function hasLeadData(metric: LeadMetric): boolean {
		return series.some((row) => row[metric.key].some((value) => value != null));
	}

	const available = $derived(LEAD_METRICS.filter(hasLeadData));
	const options = $derived<SegmentedTabOption[]>(
		available.map((m) => ({ value: m.key, label: m.label }))
	);

	let requested = $state<string | null>(null);
	const metric = $derived(
		available.find((m) => m.key === requested) ?? available[0] ?? LEAD_METRICS[0]
	);

	/**
	 * Each blend keeps its own stroke and does not consume a palette slot, so its
	 * constituents keep stable colors as models are added.
	 */
	const BLEND_COLORS: Record<BlendModel, string> = {
		blended_model: BLEND_COLOR,
		blended_forest: DAY_BLEND_COLOR
	};

	const colors = $derived.by(() => {
		let next = 0;
		return new Map(
			series.map((row) => [
				row.model,
				isBlendModel(row.model) ? BLEND_COLORS[row.model] : modelColor(next++)
			])
		);
	});

	const hasDayBlend = $derived(series.some((row) => row.model === 'blended_forest'));

	const curves = $derived<SkillCurveSeries[]>(
		series.map((row) => ({
			key: row.model,
			label: row.label,
			color: colors.get(row.model) ?? BLEND_COLOR,
			values: row[metric.key]
		}))
	);

	let metricDefinitions = $state<MetricDefinition[]>([]);

	$effect(() => {
		loadMetricDefinitions().then((definitions) => (metricDefinitions = definitions));
	});

	function rawValue(row: SkillRow, m: OverallMetric): number | null {
		return row[m.key];
	}

	function cellText(row: SkillRow, m: OverallMetric): string {
		const value = rawValue(row, m);
		if (value == null) return '—';
		// A sample count is not a score, so it gets grouping rather than decimals.
		return m.key === 'observations' ? value.toLocaleString() : formatSkillValue(value);
	}

	/** Skill on the shared scale: 0 matches Traditional Climatology, negative is worse. */
	function cellSkill(row: SkillRow, m: OverallMetric): number | null {
		if (m.skillMetric == null) return null;
		const reference = m.skillMetric === 'auc' ? (baseline?.auc ?? null) : null;
		return skillAgainstReference(
			rawValue(row, m),
			reference,
			skillScaleFor(m.skillMetric, metricDefinitions)
		);
	}

	function cellStyle(row: SkillRow, m: OverallMetric): string {
		const skill = cellSkill(row, m);
		if (skill == null) return '';
		const magnitude = Math.min(Math.abs(skill), 1);
		if (magnitude < 0.02) return '';
		const alpha = TINT_FLOOR + magnitude * TINT_RANGE;
		return `background: rgba(${skill < 0 ? BAD : GOOD}, ${alpha.toFixed(3)})`;
	}

	function countLabel(n: number, unit: string) {
		return `${n.toLocaleString()} ${unit}${n === 1 ? '' : 's'}`;
	}

	// Equal counts can share a caption even when the dates behind them differ.
	const sharedObservations = $derived.by(() => {
		const counts = series.map((row) => row.observations);
		const first = counts[0];
		return first != null && counts.every((c) => c === first) ? first : null;
	});

	const metrics = $derived(
		sharedObservations == null
			? OVERALL_METRICS
			: OVERALL_METRICS.filter((m) => m.key !== 'observations')
	);
</script>

<section class="skill-panel" aria-label="Forecast skill">
	<div class="overall" data-tour="blend-metrics">
		<div class="overall-scroll">
			<table>
				<caption class="sr-only">
					Pooled forecast skill by model, measured against Traditional Climatology
				</caption>
				<thead>
					<tr>
						<th scope="col" class="model-name">Pooled over all leads</th>
						{#each metrics as m (m.key)}
							<th scope="col" title={m.hint}>{m.label}</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each series as row (row.model)}
						<tr class:blend-row={row.isBlend}>
							<th scope="row" class="model-name" class:blend={row.isBlend}>
								<span class="series-name">
									<i aria-hidden="true" style={`background: ${colors.get(row.model)}`}></i>
									{row.label}
								</span>
							</th>
							{#each metrics as m (m.key)}
								<td style={cellStyle(row, m)} class:blend={row.isBlend}>
									{cellText(row, m)}
								</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		<p class="caption">
			Green means better skill than Traditional Climatology. Rust means worse.
			{#if sharedObservations != null}
				Each model scored on {countLabel(sharedObservations, 'forecast case')}.
			{/if}
			Each case is one location and issue date. Several issues can come from one season.
			{#if series.some((row) => row.auc == null || row.aucByLead.includes(null))}
				AUC is unavailable for leads without both events and non-events.
			{/if}
		</p>
		{#each series as row (row.model)}
			{#if row.sample}
				<p class="caption">
					{row.label} · {countLabel(row.sample.locationYears, 'location-year')} across
					{countLabel(row.sample.locations, 'location')}, {countLabel(row.sample.years, 'year')} and
					{countLabel(row.sample.issueDates, 'issue date')}.
				</p>
			{/if}
		{/each}
	</div>

	{#if available.length > 0}
		<div class="by-lead">
			<div class="lead-topline">
				<div>
					<h3>By forecast lead</h3>
					<p class="lead-scale">{metric.label} · {metric.scale}</p>
				</div>
				{#if options.length > 1}
					<SegmentedTabs
						{options}
						value={metric.key}
						onSelect={(value) => (requested = value)}
						ariaLabel="Skill metric"
					/>
				{/if}
			</div>
			<SkillCurveChart
				title={metric.label}
				{leads}
				series={curves}
				spanGaps={false}
				referenceValue={metric.reference}
				referenceLabel={metric.referenceLabel}
				caption={metric.caption}
				axisPrefix=""
				showTitle={false}
				defaultVisible={isDefaultVisibleSeries}
			/>
		</div>
	{/if}

	<BlendSkillMap {jobId} {revision} initialView={mapView} exportContext={mapExport} />

	<details class="glossary">
		<summary>What do “raw”, “calibrated” and “climatology” mean?</summary>
		<dl>
			<div>
				<dt>Raw</dt>
				<dd>
					The forecast model's onset probabilities used straight from the model, with no adjustment.
				</dd>
			</div>
			<div>
				<dt>Calibrated</dt>
				<dd>
					The same probabilities statistically adjusted (Platt scaling) to match observed
					frequencies, so that, e.g., a 30% forecast corresponds to onset actually happening about
					30% of the time. Only the probabilities are adjusted — the model's underlying rainfall
					biases are not corrected.
				</dd>
			</div>
			<div>
				<dt>Traditional Climatology</dt>
				<dd>
					A baseline built only from historical onset frequencies — no forecast model. Knowing least
					of any baseline here, it's the reference every skill score on this page is measured
					against.
				</dd>
			</div>
			<div>
				<dt>Conditional Climatology</dt>
				<dd>
					A stronger version of climatology, which conditions the traditional climatological
					distribution on the fact that onset has not yet occurred by the time of forecast. It was
					introduced in
					<a href="https://arxiv.org/abs/2603.07893" target="_blank" rel="noopener noreferrer">
						Aitken et al. 2026
					</a>, which argues it is the more appropriate reference for decision-relevant onset
					forecasts.
				</dd>
			</div>
			<div>
				<dt>{blendLabel('blended_model')}</dt>
				<dd>
					The trained combination of the models above, predicting the week onset falls in — what
					this job produced.
				</dd>
			</div>
			{#if hasDayBlend}
				<div>
					<dt>{blendLabel('blended_forest')}</dt>
					<dd>
						A second combination of the same models, trained alongside the first, that predicts the
						day onset falls on. Its daily probabilities are added up into weeks so it is scored on
						the same footing.
					</dd>
				</div>
			{/if}
		</dl>
	</details>
</section>

<style>
	.skill-panel {
		display: flex;
		flex-direction: column;
		gap: 1.1rem;
	}

	.overall {
		container-type: inline-size;
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
	}

	/* Models are rows and the four metrics are columns, so width is bounded by
	   the metric count rather than the open-ended model count. Retained only as
	   a safety net for very narrow viewports. */
	.overall-scroll {
		overflow-x: auto;
	}

	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.76rem;
	}

	thead th {
		padding: 0.3rem 0.5rem;
		border-bottom: 1px solid var(--color-border);
		color: var(--color-text-muted);
		font-size: 0.68rem;
		font-weight: 700;
		/* Metric names are spelled out in full, so headers wrap instead of
		   forcing the table wider than its container. */
		text-align: right;
		text-wrap: balance;
		vertical-align: bottom;
	}

	/* Legend swatch, tying each row to its curve in the chart below. */
	.series-name {
		display: flex;
		align-items: flex-start;
		gap: var(--space-2);
	}

	.series-name i {
		flex: none;
		margin-top: calc((1lh - 0.5rem) / 2);
		width: 0.5rem;
		height: 0.5rem;
		border-radius: 50%;
	}

	.model-name {
		color: var(--color-text);
		text-align: left;
		white-space: nowrap;
	}

	/* The corner cell labels the row axis; it should not compete with the metric
	   headers beside it. */
	thead .model-name {
		color: var(--color-text-muted);
		font-weight: 600;
	}

	/* The blend is the subject of the page, so its row is marked structurally
	   rather than by color — the fills already encode skill. */
	.blend-row th,
	.blend-row td {
		border-top: 1px solid var(--color-accent-border);
		border-bottom-color: var(--color-accent-border);
	}

	.blend-row .model-name {
		box-shadow: inset 2px 0 0 var(--color-accent);
	}

	tbody td {
		padding: 0.3rem 0.5rem;
		border-bottom: 1px solid var(--color-border-subtle);
		font-family: var(--font-mono);
		font-variant-numeric: tabular-nums;
		text-align: right;
		white-space: nowrap;
	}

	tbody th {
		padding: 0.3rem 0.5rem;
		border-bottom: 1px solid var(--color-border-subtle);
		font-weight: 600;
	}

	.blend {
		font-weight: 700;
	}

	.by-lead {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}

	.lead-topline {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 0.6rem;
	}

	.lead-scale {
		margin: 0.15rem 0 0;
		font-size: 0.82rem;
		color: var(--color-text-muted);
	}

	.lead-topline h3 {
		margin: 0;
		font-size: 0.72rem;
		font-weight: 800;
		color: var(--color-text);
	}

	@container (max-width: 29rem) {
		.overall-scroll th,
		.overall-scroll td {
			padding-inline: var(--space-1);
			line-height: 1.3;
		}

		.model-name {
			white-space: normal;
			text-wrap: pretty;
		}

		.series-name {
			gap: var(--space-1);
		}
	}

	@container (max-width: 18rem) {
		.overall-scroll th,
		.overall-scroll td {
			padding-inline: 0.125rem;
		}
	}

	.caption {
		margin: 0;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
		text-wrap: pretty;
		line-height: 1.45;
	}

	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
		white-space: nowrap;
	}

	.glossary {
		font-size: 0.72rem;
		color: var(--color-text-muted);
	}

	.glossary summary {
		cursor: pointer;
		font-weight: 700;
		color: var(--color-text);
	}

	.glossary dl {
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
		margin: 0.5rem 0 0;
	}

	.glossary dt {
		font-weight: 700;
		color: var(--color-text);
	}

	.glossary dd {
		margin: 0;
		line-height: 1.45;
	}

	/* Citations sit inside muted body text; the default link blue fights it. */
	.glossary a {
		color: var(--color-accent);
	}
</style>
