<script lang="ts">
	/**
	 * The non-map half of the benchmark results: a synchronized single-window
	 * portrait table with inline cross-window sparklines paired with a docked
	 * probabilistic Diagnostic Panel (Reliability, BSS, AUC, Brier Score).
	 *
	 * Deterministic-only runs omit the diagnostic panel entirely so the portrait
	 * spans full width with no empty placeholder chrome.
	 */
	import { untrack } from 'svelte';
	import { coverageNotice } from '#lib/benchmark-coverage.js';
	import type { Job, JobMetrics, JobSkillScores, MetricDefinition } from '#lib/api/index.js';
	import { getCachedJobMetrics, getCachedJobSkillScores } from '#lib/benchmarks.svelte.js';
	import { modelColor } from '#lib/chart-colors.js';
	import {
		loadMetricDefinitions,
		metricDomain,
		metricMap,
		parseLeadWindow
	} from '#lib/metric-metadata.js';
	import { buildPortrait, portraitWindows } from '#lib/metric-portrait.js';
	import { modelDisplayName } from '#lib/model-names.js';
	import { onsetComparison, type MapTarget } from '#lib/benchmark-comparison.js';
	import type { MeasureKey } from '#lib/workspace/skill-by-area.js';
	import ComparisonWarning from './ComparisonWarning.svelte';
	import {
		collectLeadBins,
		hasMetric,
		referenceSeriesValues,
		seriesValues,
		type SkillCurveSeries,
		type SkillMetricKey,
		type SkillReferenceKey
	} from '#lib/skill-series.js';
	import LeadWindowRail from './LeadWindowRail.svelte';
	import MetricPortrait from './MetricPortrait.svelte';
	import ReliabilityChart from './ReliabilityChart.svelte';
	import SkillCurveChart from './SkillCurveChart.svelte';

	type DiagnosticTabId = 'reliability' | 'brier_skill_score' | 'auc' | 'brier_score';
	type DiagnosticTab = { id: DiagnosticTabId; label: string };

	type Props = {
		jobs: Job[];
		activeWindow?: string;
		onMap?: (value: MapTarget) => void;
		onZone?: (measure: MeasureKey) => void;
	};
	let { jobs, activeWindow = $bindable(''), onMap, onZone }: Props = $props();

	let metricsByJob = $state<Record<string, JobMetrics>>({});
	let skillByJob = $state<Record<string, JobSkillScores>>({});
	let metricDefinitions = $state<MetricDefinition[]>([]);
	let loading = $state(true);
	let fetchError = $state<string | null>(null);

	let activeDiagnostic = $state<DiagnosticTabId | null>(null);

	const definitionsById = $derived(metricMap(metricDefinitions));

	// Depend on the job-id set, not the array identity — the benchmarks page hands
	// us a fresh array every 3s poll tick even when nothing changed.
	const jobsKey = $derived(
		jobs
			.map((job) => job.id)
			.sort()
			.join(',')
	);

	const stableJobs = $derived.by(() => {
		jobsKey;
		return untrack(() => jobs);
	});

	const models = $derived(
		stableJobs.map((job) => ({
			key: job.id,
			model: job.model_name,
			label: job.model_display_name || modelDisplayName(job.model_name),
			refModel: job.params?.ref_model ?? null
		}))
	);

	/** Only the run set on screen — the caches are never pruned across groups. */
	const currentScores = $derived(
		models.map((model) => skillByJob[model.key]).filter((scores) => scores != null)
	);

	const coloredModels = $derived(
		models.map((model, index) => ({
			key: model.key,
			label: model.label,
			color: modelColor(index),
			kind:
				stableJobs[index].params?.probabilistic || skillByJob[model.key]?.windows.length
					? 'Ensemble'
					: stableJobs[index].params?.probabilistic === false
						? 'Deterministic'
						: undefined
		}))
	);

	const provenance = $derived(
		onsetComparison(
			stableJobs,
			stableJobs.flatMap((j) => metricsByJob[j.id] ?? []),
			currentScores
		)
	);
	let diagnostics = $state<HTMLElement>();
	const hasReliability = $derived(
		currentScores.some((scores) => scores.windows.some((win) => (win.reliability?.length ?? 0) > 0))
	);

	const windows = $derived(
		portraitWindows(
			metricsByJob,
			skillByJob,
			models.map((model) => model.key)
		)
	);

	const portrait = $derived(
		buildPortrait({
			windows,
			models,
			metricsByJob,
			skillByJob,
			comparable: !provenance.mismatch,
			definitions: definitionsById
		})
	);

	const effectiveWindow = $derived(
		activeWindow && windows.includes(activeWindow) ? activeWindow : (windows[0] ?? '')
	);

	const CURVE_FIELD: Record<Exclude<DiagnosticTabId, 'reliability'>, SkillMetricKey> = {
		brier_skill_score: 'brier_skill_score',
		auc: 'auc',
		brier_score: 'brier_score_forecast'
	};

	const CURVE_REF_FIELD: Partial<
		Record<Exclude<DiagnosticTabId, 'reliability'>, SkillReferenceKey>
	> = {
		auc: 'auc_ref',
		brier_score: 'brier_score_climatology'
	};

	const leads = $derived(collectLeadBins(currentScores));

	/** The active window as a lead-day span, for shading it on the lead-time charts. */
	const activeLeadSpan = $derived(parseLeadWindow(effectiveWindow));

	const diagnosticTabs = $derived.by((): DiagnosticTab[] => {
		const tabs: DiagnosticTab[] = [];
		if (hasReliability) {
			tabs.push({ id: 'reliability', label: 'Reliability' });
		}
		if (leads.length > 0) {
			if (currentScores.some((scores) => hasMetric(scores, 'brier_skill_score'))) {
				tabs.push({ id: 'brier_skill_score', label: 'Brier Skill Score' });
			}
			if (currentScores.some((scores) => hasMetric(scores, 'auc'))) {
				tabs.push({ id: 'auc', label: 'AUC' });
			}
			if (currentScores.some((scores) => hasMetric(scores, 'brier_score_forecast'))) {
				tabs.push({ id: 'brier_score', label: 'Brier Score' });
			}
		}
		return tabs;
	});

	const effectiveDiagnostic = $derived(
		activeDiagnostic && diagnosticTabs.some((t) => t.id === activeDiagnostic)
			? activeDiagnostic
			: (diagnosticTabs[0]?.id ?? null)
	);

	const activeCurveTab = $derived(
		effectiveDiagnostic && effectiveDiagnostic !== 'reliability' ? effectiveDiagnostic : null
	);

	const activeCurveField = $derived(activeCurveTab ? CURVE_FIELD[activeCurveTab] : undefined);

	/**
	 * ROMP scores the probabilistic curves against climatology whatever the runs'
	 * reference model is, so the curves always name climatology.
	 */
	const CURVE_REFERENCE: Record<
		Exclude<DiagnosticTabId, 'reliability'>,
		{ value: number | null; label: string; lowerIsBetter?: boolean; title: string; caption: string }
	> = {
		brier_skill_score: {
			title: 'Brier Skill Score by lead time',
			value: 0,
			label: 'No skill versus climatology',
			caption:
				'Skill relative to a climatology forecast. Above the dashed line beats climatology; below it is worse. Click a model to toggle it; hover for exact values.'
		},
		auc: {
			title: 'Area Under ROC Curve by lead time',
			value: 0.5,
			label: 'No discrimination',
			caption:
				'Ability to tell onset from no-onset. 0.5 is no better than chance, 1.0 is perfect; the dashed brown curve shows climatology. Click a model to toggle it; hover for exact values.'
		},
		brier_score: {
			title: 'Brier Score by lead time',
			value: null,
			label: '',
			lowerIsBetter: true,
			caption:
				'Mean squared probability error (lower is better). Curves below the dashed climatology curve outperform climatology. Click a model to toggle it; hover for exact values.'
		}
	};

	const curveSeries = $derived.by((): SkillCurveSeries[] => {
		if (!activeCurveField) return [];
		return models
			.map((model, index) => ({
				key: model.key,
				label: model.label,
				color: modelColor(index),
				scores: skillByJob[model.key]
			}))
			.filter((entry) => entry.scores != null && hasMetric(entry.scores, activeCurveField))
			.map((entry) => ({
				key: entry.key,
				label: entry.label,
				color: entry.color,
				values: seriesValues(entry.scores as JobSkillScores, leads, activeCurveField)
			}));
	});

	const curveReferenceSeries = $derived.by(() => {
		if (!activeCurveTab || leads.length === 0) return null;
		const field = CURVE_REF_FIELD[activeCurveTab];
		if (!field) return null;
		const values = referenceSeriesValues(currentScores, leads, field);
		return values ? { label: 'Climatology', values } : null;
	});

	const ensembleConsensusNote = $derived.by((): string | null => {
		const hasSpatialOnset = portrait.rows.some(
			(row) => row.group === 'spatial' && metricDomain(row.metric, row.unit) === 'onset'
		);
		if (!hasSpatialOnset) return null;

		const ensembleJobs = stableJobs.filter(
			(job) => job.params?.probabilistic === true || (skillByJob[job.id]?.windows.length ?? 0) > 0
		);
		if (ensembleJobs.length === 0) return null;

		const percentages = new Set(
			ensembleJobs.map((job) => {
				const raw = job.params?.onset_percentage_threshold;
				if (raw == null || !Number.isFinite(raw)) return 50;
				return raw <= 1 ? Math.round(raw * 100) : Math.round(raw);
			})
		);
		if (percentages.size === 1) {
			const [pct] = percentages;
			return `Ensemble models scored on consensus onset (≥${pct}%)`;
		}
		return 'Ensemble models scored on consensus onset';
	});

	$effect(() => {
		loadMetricDefinitions().then((definitions) => {
			metricDefinitions = definitions;
		});
	});

	const inFlight = new Set<string>();

	$effect(() => {
		const pending = jobs.filter(
			(job) =>
				job.status === 'complete' &&
				!inFlight.has(job.id) &&
				!(untrack(() => metricsByJob)[job.id] && untrack(() => skillByJob)[job.id])
		);
		if (pending.length === 0) {
			if (inFlight.size === 0) loading = false;
			return;
		}
		for (const job of pending) inFlight.add(job.id);
		loading = true;
		fetchError = null;
		Promise.all(
			pending.map(async (job) => {
				const [metrics, skill] = await Promise.all([
					getCachedJobMetrics(job.id),
					getCachedJobSkillScores(job.id)
				]);
				return [job.id, metrics, skill] as const;
			})
		)
			.then((entries) => {
				metricsByJob = {
					...untrack(() => metricsByJob),
					...Object.fromEntries(entries.map(([id, metrics]) => [id, metrics]))
				};
				skillByJob = {
					...untrack(() => skillByJob),
					...Object.fromEntries(entries.map(([id, , skill]) => [id, skill]))
				};
			})
			.catch((e) => {
				fetchError = e instanceof Error ? e.message : 'Failed to load metrics';
			})
			.finally(() => {
				for (const job of pending) inFlight.delete(job.id);
				loading = false;
			});
	});

	// Pin the first window once, so a run finishing mid-view with an earlier
	// window doesn't switch the table out from under the reader.
	$effect(() => {
		if (!activeWindow && windows.length > 0) activeWindow = windows[0];
	});

	$effect(() => {
		if (diagnosticTabs.length === 0) {
			if (untrack(() => activeDiagnostic) !== null) activeDiagnostic = null;
			return;
		}
		const current = untrack(() => activeDiagnostic);
		if (!current || !diagnosticTabs.some((t) => t.id === current)) {
			activeDiagnostic = diagnosticTabs[0].id;
		}
	});
</script>

<div class="panel">
	{#if loading && portrait.rows.length === 0}
		<p class="loading">Loading metrics…</p>
	{:else if fetchError}
		<p class="error">Failed to load metrics: {fetchError}</p>
	{:else if portrait.rows.length === 0}
		<p class="empty">
			No metrics found for this run set. If these models ran as ensembles, the benchmark may predate
			the fix that makes probabilistic runs emit results.
		</p>
	{:else}
		{@const coverage = coverageNotice(
			stableJobs.flatMap((job) => metricsByJob[job.id] ?? []),
			effectiveWindow
		)}
		{#if coverage}<strong>{coverage}</strong>{/if}
		{#if portrait.rows.some((row) => row.unequalCoverage?.includes(effectiveWindow))}
			<p>Rankings and skill shading are hidden where the scored cells differ or are unknown.</p>
		{/if}
		<div class="topbar">
			<LeadWindowRail
				{windows}
				activeWindow={effectiveWindow}
				onSelect={(win) => (activeWindow = win)}
			/>
			{#if diagnosticTabs.length}<button
					type="button"
					class="jump"
					onclick={() => {
						if (!diagnostics) return;
						diagnostics.scrollIntoView({ block: 'start' });
						diagnostics
							.querySelector<HTMLButtonElement>('[aria-selected="true"]')
							?.focus({ preventScroll: true });
					}}
				>
					View diagnostic charts ↓
				</button>{/if}
			<div class="provenance-slot">
				{#if provenance.mismatch}
					<ComparisonWarning comparison={provenance} />
				{:else if provenance.partialProvenance}
					<div class="provenance-warning" role="status">
						Some runs in this comparison predate onset definition tracking (known rule:
						{provenance.ruleLabel}) — verify that all runs used the same onset definition.
					</div>
				{:else if provenance.ruleLabel}
					<span class="provenance-badge">Onset definition: {provenance.ruleLabel}</span>
				{/if}
				{#if portrait.mixedReferences}
					<div class="provenance-warning" role="status">
						Runs in this comparison were scored against different reference models, so the onset and
						rainfall rows have no shared reference and are left unshaded.
					</div>
				{/if}
			</div>
		</div>

		<div class="layout" class:has-diagnostics={diagnosticTabs.length > 0}>
			<div class="primary-col">
				<MetricPortrait
					{onMap}
					{onZone}
					comparable={!provenance.mismatch}
					{portrait}
					activeWindow={effectiveWindow}
					{coloredModels}
					onSelectWindow={(win) => (activeWindow = win)}
					{ensembleConsensusNote}
				/>
			</div>

			{#if diagnosticTabs.length > 0}
				<aside
					bind:this={diagnostics}
					class="diagnostic-card"
					aria-label="Probabilistic diagnostics"
				>
					<div class="diagnostic-tabs" role="tablist" aria-label="Diagnostic charts">
						{#each diagnosticTabs as tab (tab.id)}
							<button
								type="button"
								role="tab"
								class="diag-tab"
								class:active={tab.id === effectiveDiagnostic}
								aria-selected={tab.id === effectiveDiagnostic}
								onclick={() => (activeDiagnostic = tab.id)}
							>
								{tab.label}
							</button>
						{/each}
					</div>

					<div class="diagnostic-body" role="tabpanel">
						{#if effectiveDiagnostic === 'reliability' && hasReliability}
							<ReliabilityChart
								models={coloredModels}
								{skillByJob}
								activeWindow={effectiveWindow}
							/>
						{:else if activeCurveTab && curveSeries.length > 0 && leads.length > 0}
							{@const meta = CURVE_REFERENCE[activeCurveTab]}
							<SkillCurveChart
								title={meta.title}
								{leads}
								series={curveSeries}
								referenceValue={meta.value}
								referenceLabel={meta.label}
								referenceSeries={curveReferenceSeries}
								lowerIsBetter={meta.lowerIsBetter ?? false}
								caption={meta.caption}
								highlightSpan={activeLeadSpan}
							/>
						{/if}
					</div>
				</aside>
			{/if}
		</div>
	{/if}
</div>

<style>
	.panel {
		display: flex;
		flex-direction: column;
		gap: 0.9rem;
		container-type: inline-size;
		container-name: metrics-panel;
	}

	.loading,
	.empty {
		color: var(--color-text-dim);
		font-size: 0.85rem;
		margin: 0;
		padding: 1rem 0;
		max-width: 46rem;
		line-height: 1.5;
	}

	.error {
		color: var(--color-danger);
		font-size: 0.85rem;
		margin: 0;
		padding: 1rem 0;
	}

	.topbar {
		display: flex;
		align-items: center;
		justify-content: space-between;
		flex-wrap: wrap;
		gap: 0.5rem 1rem;
	}

	.provenance-slot {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.4rem;
		min-width: 0;
	}

	.provenance-badge {
		display: inline-flex;
		align-items: center;
		padding: 0.18rem 0.58rem;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface-muted);
		color: var(--color-text-muted);
		font-size: 0.76rem;
		font-weight: 600;
	}

	.provenance-warning {
		padding: 0.5rem 0.75rem;
		border: 1px solid rgba(180, 83, 9, 0.35);
		border-radius: 0.45rem;
		background: rgba(217, 119, 6, 0.1);
		color: #92400e;
		font-size: 0.8rem;
		font-weight: 600;
		line-height: 1.4;
	}

	.layout {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: 1rem;
		align-items: start;
	}

	.jump {
		background: none;
		border: none;
		color: var(--color-accent);
		font: inherit;
		font-size: 0.84rem;
		text-decoration: underline;
		cursor: pointer;
	}
	.diagnostic-card {
		scroll-margin-top: calc(var(--nav-height, 0rem) + 1rem);
	}
	@container metrics-panel (min-width: 59rem) {
		.jump {
			display: none;
		}
		.layout.has-diagnostics {
			grid-template-columns: minmax(33rem, 1.25fr) minmax(24rem, 1fr);
		}

		.diagnostic-card {
			position: sticky;
			top: 1rem;
		}
	}

	.primary-col {
		display: flex;
		flex-direction: column;
		gap: 0.75rem;
		min-width: 0;
	}

	.diagnostic-card {
		display: flex;
		flex-direction: column;
		border: 1px solid var(--color-border-subtle);
		border-radius: 0.65rem;
		background: var(--color-surface);
		overflow: hidden;
		min-width: 0;
	}

	.diagnostic-tabs {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.25rem;
		padding: 0.65rem 1rem;
		background: var(--color-surface-muted);
		border-bottom: 1px solid var(--color-border-subtle);
	}

	.diag-tab {
		padding: 0.22rem 0.5rem;
		border: 1px solid var(--color-border);
		border-radius: 999rem;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font-size: 0.78rem;
		font-weight: 600;
		line-height: 1.25;
		white-space: nowrap;
		cursor: pointer;
		transition:
			background-color 0.14s ease,
			border-color 0.14s ease,
			color 0.14s ease;
	}

	.diag-tab:hover {
		color: var(--color-text);
		border-color: var(--color-accent-border);
	}

	.diag-tab:focus-visible {
		outline: 2px solid var(--color-accent);
		outline-offset: 2px;
	}

	.diag-tab.active {
		border-color: var(--color-accent);
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-weight: 700;
	}

	.diagnostic-body {
		min-width: 0;
		padding: 0.75rem 1rem 0.85rem;
	}
</style>
