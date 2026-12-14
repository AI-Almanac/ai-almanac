/**
 * The metrics × models portrait: every metric against every model, at every
 * lead-time window, at once.
 *
 * The point of this view is that cross-metric disagreement becomes geometric
 * rather than announced — if the best cell in the Brier Skill Score row is a
 * different column from the best cell in the Area Under ROC Curve row, you see
 * it without being told. That only works if the shading is comparable, so the
 * rules here are strict:
 *
 * - **Normalize within a (row, window) cell group.** Never across rows: each
 *   metric has its own unit and direction (`lower_is_better` in romp.yaml).
 *   And never across windows: skill degrades with lead time, so pooling both
 *   windows would make the shading mostly encode lead time and drown out the
 *   model-vs-model difference, which is the comparison the view exists for.
 * - Climatology is a pinned reference, per window, never ranked as a competitor.
 * - There is deliberately no aggregate score or overall-rank row. A single
 *   summary number is the thing this view exists to avoid.
 *
 * Kept out of the component so it can be unit tested.
 */
import type {
	JobMetrics,
	JobSkillScores,
	MetricDefinition,
	ReliabilityBin
} from '#lib/api/index.js';
import { isPercentageMetric, lowerIsBetter, parseLeadWindow } from '#lib/metric-metadata.js';
import { modelDisplayName } from '#lib/model-names.js';

/** Per-year MAE variables are a series, not a portrait row. */
const ANNUAL_MAE_RE = /^mae_\d{4}$/;

/** Probabilistic rows, in romp.yaml declaration order. */
const PROBABILISTIC_ROWS = [
	'brier_skill_score',
	'ranked_probability_skill_score',
	'auc',
	'brier_score',
	'ranked_probability_score'
] as const;

export const CLIMATOLOGY_LABEL = 'Traditional Climatology';

export type PortraitCell = {
	/** Column identity — the job id, since models are one-per-job here. */
	key: string;
	model: string;
	window: string;
	value: number | null;
	/**
	 * Skill relative to this row's climatology reference, on a common scale where
	 * 0 means "matches climatology" and 1 means "perfect". Negative is worse than
	 * climatology. This is the only quantity the cell shading encodes.
	 *
	 * Null when the row has no reference on disk (Ranked Probability Score), in
	 * which case the cell is deliberately left unshaded rather than guessed at.
	 */
	skill: number | null;
	/** 1-based within this row and window; ties share a rank. Null when unranked. */
	rank: number | null;
	isBest: boolean;
	/** Worse than the climatology reference for this row and window. */
	worseThanReference: boolean;
};

export type PortraitRow = {
	metric: string;
	label: string;
	group: 'spatial' | 'probabilistic';
	unit: string | null;
	lowerIsBetter: boolean | null;
	/** Keyed by window, each in `columns` order. */
	cellsByWindow: Record<string, PortraitCell[]>;
	/** Reference value per window, named by `referenceLabel`. */
	referenceByWindow: Record<string, number | null>;
	/**
	 * What this row is measured against. Probabilistic scores are always scored
	 * against climatology, so this can differ from the run's reference model.
	 */
	referenceLabel: string | null;
	/** What the metric measures, from the metric definitions. */
	description: string | null;
	/** Windows in which this metric contradicts the consensus ordering. */
	disagreeingWindows: string[];
	disagrees: boolean;
};

export type PortraitColumn = {
	key: string;
	model: string;
	label: string;
};

export type Portrait = {
	windows: string[];
	columns: PortraitColumn[];
	rows: PortraitRow[];
	/** The runs' reference model, or "Baseline" when they differ. Rows name their own reference. */
	referenceLabel: string;
	/** True when jobs in this comparison use more than one distinct reference model. */
	mixedReferences: boolean;
	/** Metrics the suite does not compute, surfaced so absence stays visible. */
	notComputed: string[];
};

export type PortraitModel = {
	key: string;
	model: string;
	label: string;
	refModel?: string | null;
};

export type PortraitInput = {
	comparable?: boolean;
	windows: string[];
	models: PortraitModel[];
	metricsByJob: Record<string, JobMetrics | undefined>;
	skillByJob: Record<string, JobSkillScores | undefined>;
	definitions: MetricDefinition[] | Map<string, MetricDefinition>;
};

/**
 * Rank values best-first, honoring direction. Ties share a rank; nulls are
 * unranked rather than sorted to the end, so a missing value never reads as
 * "worst".
 */
export function rankValues(values: (number | null)[], lower: boolean | null): (number | null)[] {
	const present = values
		.map((value, index) => ({ value, index }))
		.filter((entry): entry is { value: number; index: number } => entry.value != null);
	if (present.length === 0) return values.map(() => null);
	// Direction unknown (romp.yaml leaves it null for e.g. bias) — don't guess.
	if (lower == null) return values.map(() => null);

	const sorted = [...present].sort((a, b) => (lower ? a.value - b.value : b.value - a.value));
	const ranks: (number | null)[] = values.map(() => null);
	let rank = 0;
	let previous: number | null = null;
	sorted.forEach((entry, offset) => {
		if (previous === null || entry.value !== previous) rank = offset + 1;
		previous = entry.value;
		ranks[entry.index] = rank;
	});
	return ranks;
}

/** How a metric's values map onto skill, read from its definition. */
export type SkillScale = {
	lowerIsBetter: boolean | null;
	/** The value is already a skill score against climatology (0 = no skill). */
	isSkillScore: boolean;
	/** The score of a forecast with no skill. */
	noSkill: number;
};

export function skillScaleFor(
	metric: string,
	definitions: MetricDefinition[] | Map<string, MetricDefinition>
): SkillScale {
	const definition =
		definitions instanceof Map ? definitions.get(metric) : definitions.find((d) => d.id === metric);
	return {
		lowerIsBetter: lowerIsBetter(metric, definitions),
		isSkillScore: definition?.skill_score === true,
		noSkill: definition?.no_skill ?? 0
	};
}

/**
 * Express a value as skill relative to its reference, on one common scale:
 * `0` matches the reference, `1` is perfect, negative is worse than the
 * reference. This is the single quantity the portrait's shading encodes.
 *
 * Why this rather than rank-within-row: climatology is a meaningful zero, so
 * distance from it is an absolute statement that holds for a single model. Rank
 * is relative and says nothing when only one model ran — which is the common
 * case — and using color for both made the two indistinguishable.
 *
 * Returns null when the row has no reference, so the cell stays unshaded rather
 * than being assigned a severity it cannot support.
 */
export function skillAgainstReference(
	value: number | null,
	reference: number | null,
	scale: SkillScale
): number | null {
	if (value == null) return null;
	if (scale.isSkillScore) return value;
	if (reference == null || scale.lowerIsBetter == null) return null;

	if (scale.lowerIsBetter) {
		// Brier, Miss Rate, MAE, ... — the standard skill-score form.
		// A zero reference would make the ratio meaningless.
		if (reference === 0) return null;
		return 1 - value / reference;
	}

	if (value >= reference) return gainTowardPerfect(value, reference);
	return shortfallTowardChance(value, reference, scale.noSkill);
}

/**
 * A gain is measured against the room left between the reference and a perfect
 * score of 1. Measuring it against the reference's height above chance instead
 * saturates the ramp whenever climatology sits near chance — the usual case for
 * the Area Under ROC Curve, where climatology discriminates almost nothing.
 */
function gainTowardPerfect(value: number, reference: number): number | null {
	const room = 1 - reference;
	return room > 0 ? (value - reference) / room : null;
}

/**
 * A shortfall is measured against how far the reference sits above chance, so
 * falling to chance reads as -1. Dividing by (1 - reference) instead would push
 * a modest shortfall from a strong reference past -1. A reference already at
 * chance leaves no headroom, so the raw drop is the shortfall.
 */
function shortfallTowardChance(value: number, reference: number, chance: number): number {
	const headroom = reference - chance;
	return headroom > 0 ? (value - reference) / headroom : value - reference;
}

/**
 * Each of these measures one side of the hit / false-alarm trade-off: a model
 * that calls onset more often misses less and false-alarms more. They routinely
 * rank models in opposite orders, so they neither vote on the consensus nor get
 * flagged for departing from it; `onsetTradeOff` names that split instead.
 */
const ONSET_TRADE_OFF = { falseAlarms: 'false_alarm_rate', misses: 'miss_rate' } as const;
const TRADE_OFF_METRICS = new Set<string>(Object.values(ONSET_TRADE_OFF));

/**
 * A row's strict preference between two columns within one window: -1 if `a` is
 * better, 1 if `b` is, 0 when tied or either is unranked.
 *
 * A tie is genuinely "no opinion" and must never count as disagreement — a row
 * where two models score identically contradicts nothing.
 */
function preference(row: PortraitRow, window: string, a: string, b: string): number {
	const cells = row.cellsByWindow[window] ?? [];
	const ra = cells.find((cell) => cell.key === a)?.rank;
	const rb = cells.find((cell) => cell.key === b)?.rank;
	if (ra == null || rb == null || ra === rb) return 0;
	return ra < rb ? -1 : 1;
}

/**
 * Flag metrics that contradict the consensus ordering of the models.
 *
 * Computed **per window**, because models can legitimately agree at short range
 * and disagree at extended range — pooling the windows would hide exactly the
 * lead-time-dependent disagreement that's most worth seeing.
 *
 * Comparison is pairwise rather than whole-ordering: for each pair of models the
 * consensus is whichever direction most metrics prefer, and a row is flagged if
 * it strictly reverses at least one pair. Pairs where metrics split evenly have
 * no consensus and are skipped, so nothing is flagged for deviating from an
 * ordering that was arbitrary to begin with.
 *
 * Mutates `disagreeingWindows` / `disagrees` in place. Deliberately not an
 * aggregate score — it points at rows worth a second look and says nothing about
 * which model is better.
 */
export function markDisagreements(
	rows: PortraitRow[],
	windows: string[],
	columns: PortraitColumn[]
): PortraitRow[] {
	for (const row of rows) {
		row.disagreeingWindows = [];
		row.disagrees = false;
	}
	const voters = rows.filter((row) => !TRADE_OFF_METRICS.has(row.metric));
	// Ranking is meaningless with one model; there is no majority with one metric.
	if (columns.length < 2 || voters.length < 2) return rows;

	for (const window of windows) {
		const flagged = new Set<PortraitRow>();
		for (let i = 0; i < columns.length; i++) {
			for (let j = i + 1; j < columns.length; j++) {
				const [a, b] = [columns[i].key, columns[j].key];
				const votes = voters.map((row) => preference(row, window, a, b));
				const forA = votes.filter((vote) => vote === -1).length;
				const forB = votes.filter((vote) => vote === 1).length;
				if (forA === forB) continue; // no consensus on this pair
				const consensus = forA > forB ? -1 : 1;
				voters.forEach((row, index) => {
					if (votes[index] !== 0 && votes[index] !== consensus) flagged.add(row);
				});
			}
		}
		for (const row of flagged) row.disagreeingWindows.push(window);
	}

	for (const row of rows) row.disagrees = row.disagreeingWindows.length > 0;
	return rows;
}

/** The one reference every row is measured against, or "Reference" when rows differ. */
export function sharedReferenceLabel(rows: PortraitRow[]): string {
	const labels = new Set(rows.map((row) => row.referenceLabel).filter((label) => label != null));
	return labels.size === 1 ? [...labels][0] : 'Reference';
}

/** Rows that contradict the consensus model ordering within a single lead window. */
export function disagreeingMetricsForWindow(rows: PortraitRow[], window: string): PortraitRow[] {
	return rows.filter((row) => row.disagreeingWindows.includes(window));
}

export type OnsetTradeOff = { fewestFalseAlarms: string; fewestMisses: string };

function soleLeader(row: PortraitRow | undefined, window: string): string | null {
	const leaders = (row?.cellsByWindow[window] ?? []).filter((cell) => cell.isBest);
	return leaders.length === 1 ? leaders[0].model : null;
}

/**
 * The models that lead on each side of the false-alarm / miss trade-off, when
 * they differ. Null when one model leads both, or either side has no single
 * leader — there is no trade-off worth naming then.
 */
export function onsetTradeOff(rows: PortraitRow[], window: string): OnsetTradeOff | null {
	const leaderOf = (metric: string) =>
		soleLeader(
			rows.find((row) => row.metric === metric),
			window
		);
	const fewestFalseAlarms = leaderOf(ONSET_TRADE_OFF.falseAlarms);
	const fewestMisses = leaderOf(ONSET_TRADE_OFF.misses);
	if (!fewestFalseAlarms || !fewestMisses || fewestFalseAlarms === fewestMisses) return null;
	return { fewestFalseAlarms, fewestMisses };
}

function referenceName(model: PortraitModel): string {
	return model.refModel?.trim() || 'climatology';
}

function referenceDisplayName(name: string): string {
	return name.toLowerCase() === 'climatology' ? CLIMATOLOGY_LABEL : modelDisplayName(name);
}

function resolveReferenceLabel(models: PortraitModel[]): {
	referenceLabel: string;
	mixedReferences: boolean;
} {
	const names = new Map(
		models.map((model) => [referenceName(model).toLowerCase(), referenceName(model)])
	);
	if (names.size > 1) return { referenceLabel: 'Baseline', mixedReferences: true };
	const [name] = names.values();
	return { referenceLabel: referenceDisplayName(name ?? 'climatology'), mixedReferences: false };
}

/**
 * The label for a row whose reference values came from `sources`: one name
 * when they agree, both when a reference model fell back to climatology.
 */
function rowReferenceLabel(sources: Set<string>): string | null {
	if (sources.size === 0) return null;
	if (sources.size === 1) return [...sources][0];
	const model = [...sources].find((source) => source !== CLIMATOLOGY_LABEL);
	return `${model}, or climatology where it is missing`;
}

/** Exact-model spatial value for a window (used for reference lookups). */
function exactSpatialValue(
	metrics: JobMetrics | undefined,
	window: string,
	metric: string,
	model: string
): number | null {
	const match = metrics?.windows.find((w) => w.window === window && w.model === model);
	return match?.metrics[metric]?.mean ?? null;
}

/**
 * Region-mean of a spatial metric for one model and window.
 * Matches `w.model === model` first so a custom reference model that sorts
 * alphabetically before the forecast model is never picked instead; falls back
 * to the first non-reference window only for legacy runs whose NetCDF model
 * label differs from `job.model_name`.
 */
function spatialValue(
	metrics: JobMetrics | undefined,
	window: string,
	metric: string,
	model?: string,
	refModel?: string | null
): number | null {
	if (model) {
		const exact = metrics?.windows.find((w) => w.window === window && w.model === model);
		if (exact) return exact.metrics[metric]?.mean ?? null;
	}
	const refName = refModel?.trim() || 'climatology';
	const fallback = metrics?.windows.find(
		(w) => w.window === window && w.model !== 'climatology' && w.model !== refName
	);
	return fallback?.metrics[metric]?.mean ?? null;
}

type SourcedReference = { value: number; source: string };

/** Spatial reference for a window: the job's reference model, falling back to climatology. */
function spatialReference(
	metrics: JobMetrics | undefined,
	window: string,
	metric: string,
	refName: string
): SourcedReference | null {
	const direct = exactSpatialValue(metrics, window, metric, refName);
	if (direct != null) return { value: direct, source: referenceDisplayName(refName) };
	if (refName.toLowerCase() === 'climatology') return null;
	const climatology = exactSpatialValue(metrics, window, metric, 'climatology');
	return climatology == null ? null : { value: climatology, source: CLIMATOLOGY_LABEL };
}

/** Probabilistic overall score for one model and window. */
function overallValue(
	skill: JobSkillScores | undefined,
	window: string,
	metric: string
): number | null {
	const match = skill?.windows.find((w) => w.window === window);
	return match?.overall[metric] ?? null;
}

/**
 * Weighted mean absolute calibration error across probability bins:
 *   sum(n_k * |p_k - o_k|) / sum(n_k).
 * Lower is better (0 = perfect calibration). Returns null when no populated bins exist.
 */
export function calibrationError(bins: ReliabilityBin[] | undefined): number | null {
	if (!bins || bins.length === 0) return null;
	let weightedError = 0;
	let totalForecasts = 0;
	for (const bin of bins) {
		if (bin.n_forecasts > 0 && bin.mean_forecast_prob != null && bin.observed_frequency != null) {
			weightedError += bin.n_forecasts * Math.abs(bin.mean_forecast_prob - bin.observed_frequency);
			totalForecasts += bin.n_forecasts;
		}
	}
	return totalForecasts > 0 ? weightedError / totalForecasts : null;
}

/**
 * The climatology reference for a probabilistic row.
 *
 * Newer payloads include exact overall climatology Brier Score and Ranked
 * Probability Score; for legacy payloads without overall climatology BS, fall
 * back to averaging the per-bin climatology column.
 */
function probabilisticReference(
	skill: JobSkillScores | undefined,
	window: string,
	metric: string,
	scale: SkillScale
): number | null {
	if (scale.isSkillScore) return 0;
	const match = skill?.windows.find((w) => w.window === window);
	if (!match) return null;
	if (metric === 'auc') return match.overall.auc_ref ?? null;
	if (metric === 'brier_score') {
		if (match.overall.brier_score_climatology != null) {
			return match.overall.brier_score_climatology;
		}
		const values = match.bins
			.map((bin) => bin.brier_score_climatology)
			.filter((value): value is number => value != null);
		if (values.length === 0) return null;
		return values.reduce((sum, value) => sum + value, 0) / values.length;
	}
	if (metric === 'ranked_probability_score') {
		return match.overall.ranked_probability_score_climatology ?? null;
	}
	return null;
}

type RowReference = { byWindow: Record<string, number | null>; label: string | null };

const CALIBRATION_ERROR_DESCRIPTION =
	'Weighted mean absolute difference between forecast probability and observed onset frequency across probability bins. 0.000 = perfect calibration; lower is better.';

export function portraitNumber(metric: string, unit: string | null, value: number): string {
	const percent = isPercentageMetric(metric, unit);
	const decimals = percent || unit === 'days' ? 1 : unit === 'mm' || unit === 'mm/day' ? 2 : 3;
	const text = (percent ? value * 100 : value).toFixed(decimals);
	return Number(text) === 0 ? (0).toFixed(decimals) : text;
}

function buildRow(
	metric: string,
	group: 'spatial' | 'probabilistic',
	valuesByWindow: Record<string, (number | null)[]>,
	reference: RowReference,
	input: PortraitInput
): PortraitRow {
	const definition =
		input.definitions instanceof Map
			? input.definitions.get(metric)
			: input.definitions.find((d) => d.id === metric);
	const scale = skillScaleFor(metric, input.definitions);
	const lower = scale.lowerIsBetter;
	const referenceByWindow = reference.byWindow;

	const cellsByWindow: Record<string, PortraitCell[]> = {};
	for (const window of input.windows) {
		const values = valuesByWindow[window] ?? input.models.map(() => null);
		// Ranked within this window only. Rank no longer drives color — it only
		// marks the leader in bold — but it is still what disagreement detection
		// compares across rows.
		const displayed = values.map((value) =>
			value == null ? null : Number(portraitNumber(metric, definition?.unit ?? null, value))
		);
		const ranks = rankValues(displayed, input.comparable === false ? null : lower);
		const windowReference = referenceByWindow[window] ?? null;
		// With one model, or an all-tied group, "best" is not a claim worth making.
		const comparable = new Set(displayed.filter((v): v is number => v != null)).size >= 2;
		cellsByWindow[window] = input.models.map((model, index) => ({
			key: model.key,
			model: model.label,
			window,
			value: values[index],
			skill:
				input.comparable === false
					? null
					: skillAgainstReference(values[index], windowReference, scale),
			rank: ranks[index],
			isBest: comparable && ranks[index] === 1,
			worseThanReference:
				windowReference != null && values[index] != null && lower != null
					? lower
						? (values[index] as number) > windowReference
						: (values[index] as number) < windowReference
					: false
		}));
	}

	return {
		metric,
		label: metric === 'reliability' ? 'Mean Calibration Error' : (definition?.label ?? metric),
		group,
		unit: definition?.unit ?? (metric === 'reliability' ? 'dimensionless' : null),
		lowerIsBetter: lower,
		cellsByWindow,
		referenceByWindow,
		referenceLabel: reference.label,
		description:
			metric === 'reliability'
				? CALIBRATION_ERROR_DESCRIPTION
				: definition?.description?.trim() || null,
		disagreeingWindows: [],
		disagrees: false
	};
}

export function buildPortrait(input: PortraitInput): Portrait {
	const { windows, models, metricsByJob, skillByJob } = input;
	const { referenceLabel, mixedReferences } = resolveReferenceLabel(models);
	// Scores made under different onset definitions share no baseline either.
	const sharesReference = input.comparable !== false;

	// Spatial rows: whatever metrics appear in the NetCDF payloads, minus the
	// per-year MAE series.
	const spatialMetrics = [
		...new Set(
			models.flatMap((model) => {
				const refName = model.refModel?.trim() || 'climatology';
				return (metricsByJob[model.key]?.windows ?? [])
					.filter(
						(w) =>
							windows.includes(w.window) &&
							(w.model === model.model || (w.model !== 'climatology' && w.model !== refName))
					)
					.flatMap((w) => Object.keys(w.metrics));
			})
		)
	].filter((metric) => !ANNUAL_MAE_RE.test(metric));

	const rows: PortraitRow[] = [];

	for (const metric of spatialMetrics) {
		const valuesByWindow: Record<string, (number | null)[]> = {};
		const referenceByWindow: Record<string, number | null> = {};
		const sources = new Set<string>();
		for (const window of windows) {
			valuesByWindow[window] = models.map((model) =>
				spatialValue(metricsByJob[model.key], window, metric, model.model, model.refModel)
			);
			// Runs scored against different baselines share no single reference.
			const found =
				mixedReferences || !sharesReference
					? null
					: models
							.map((model) =>
								spatialReference(metricsByJob[model.key], window, metric, referenceName(model))
							)
							.find((ref) => ref != null);
			referenceByWindow[window] = found?.value ?? null;
			if (found) sources.add(found.source);
		}
		if (Object.values(valuesByWindow).some((values) => values.some((v) => v != null))) {
			const reference = { byWindow: referenceByWindow, label: rowReferenceLabel(sources) };
			rows.push(buildRow(metric, 'spatial', valuesByWindow, reference, input));
		}
	}

	for (const metric of PROBABILISTIC_ROWS) {
		const scale = skillScaleFor(metric, input.definitions);
		const valuesByWindow: Record<string, (number | null)[]> = {};
		const referenceByWindow: Record<string, number | null> = {};
		for (const window of windows) {
			valuesByWindow[window] = models.map((model) =>
				overallValue(skillByJob[model.key], window, metric)
			);
			referenceByWindow[window] = sharesReference
				? (models
						.map((model) => probabilisticReference(skillByJob[model.key], window, metric, scale))
						.find((value) => value != null) ?? null)
				: null;
		}
		if (!Object.values(valuesByWindow).some((values) => values.some((v) => v != null))) continue;
		const hasReference = Object.values(referenceByWindow).some((value) => value != null);
		const reference = {
			byWindow: referenceByWindow,
			label: hasReference ? CLIMATOLOGY_LABEL : null
		};
		rows.push(buildRow(metric, 'probabilistic', valuesByWindow, reference, input));
	}

	let hasReliability = false;
	const reliabilityByWindow: Record<string, (number | null)[]> = {};
	const reliabilityRefByWindow: Record<string, number | null> = {};
	for (const window of windows) {
		reliabilityByWindow[window] = models.map((model) => {
			const win = skillByJob[model.key]?.windows.find((w) => w.window === window);
			return calibrationError(win?.reliability);
		});
		reliabilityRefByWindow[window] = null;
	}
	if (Object.values(reliabilityByWindow).some((values) => values.some((v) => v != null))) {
		hasReliability = true;
		const reference = { byWindow: reliabilityRefByWindow, label: null };
		rows.push(buildRow('reliability', 'probabilistic', reliabilityByWindow, reference, input));
	}

	const columns: PortraitColumn[] = models.map(({ key, model, label }) => ({ key, model, label }));
	markDisagreements(rows, windows, columns);

	const notComputed = [
		...(hasReliability ? [] : ['Reliability']),
		'Continuous Ranked Probability Score',
		'Ensemble spread–skill ratio',
		'Rank histogram'
	];

	return {
		windows,
		columns,
		rows,
		referenceLabel,
		mixedReferences,
		// Named explicitly so a user can see that uncomputed dispersion/calibration
		// diagnostics are absent rather than passing.
		notComputed
	};
}

/**
 * Windows present across both payload families, ordered by lead day.
 *
 * `keys` scopes the search to the run set currently on screen. The caches are
 * module-level and accumulate across group switches without ever being pruned,
 * so iterating all of their values would carry a previously-viewed run set's
 * windows into this one and manufacture entire columns of em-dashes.
 */
export function portraitWindows(
	metricsByJob: Record<string, JobMetrics | undefined>,
	skillByJob: Record<string, JobSkillScores | undefined>,
	keys: string[]
): string[] {
	const windows = new Set<string>();
	for (const key of keys) {
		for (const w of metricsByJob[key]?.windows ?? []) {
			if (w.model !== 'climatology') windows.add(w.window);
		}
		for (const w of skillByJob[key]?.windows ?? []) windows.add(w.window);
	}
	return [...windows].sort((a, b) => leadStart(a) - leadStart(b) || a.localeCompare(b));
}

function leadStart(window: string): number {
	return parseLeadWindow(window)?.from ?? Number.MAX_SAFE_INTEGER;
}
