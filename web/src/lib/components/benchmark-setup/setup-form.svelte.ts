import { failureMessage } from '#lib/api/core.js';
import {
	getDatasets,
	getModelsScoredWith,
	getOnsetRules,
	submitChatBenchmark,
	updateChatBenchmarkConfig,
	type BenchmarkRunSpec,
	type BenchmarkValidation,
	type Dataset,
	type Job,
	type JobParams,
	type ModelConfig,
	type FocusAreaValue,
	type GuardrailThresholds,
	type OnsetRuleParamSpec,
	type OnsetRuleSpec,
	type Region,
	type RompDefaults
} from '#lib/api/index.js';
import type { BenchmarkStore } from '#lib/benchmarks.svelte.js';
import {
	DEFAULT_ONSET_RULE,
	detectVerificationPreset,
	LEGACY_FLAT_KEYS,
	usesThresholdForRule,
	validateOnsetRuleClient,
	VERIFICATION_PRESETS,
	type VerificationPresetId
} from '#lib/onset-rules.js';
import { gridsMatch } from '#lib/source-coverage.js';

export type SharedParamValue =
	| string
	| number
	| boolean
	| FocusAreaValue
	| Record<string, unknown>
	| [number, number][]
	| number[]
	| null;

/** An earlier benchmark's setup, for a new one to begin from. */
export type BenchmarkStart = {
	/** The region it was filed under, if any. */
	regionId?: string | null;
	datasetId: string;
	modelIds: string[];
	forecastWindowDays?: number | null;
	sharedParams: Record<string, SharedParamValue>;
};
type ModelOverrideValue = string | boolean | number;
type ModelOverrides = Record<string, Record<string, ModelOverrideValue>>;

function numberParam(value: unknown): number | undefined {
	if (value === null || value === undefined || value === '') return undefined;
	const parsed = Number(value);
	return Number.isFinite(parsed) ? parsed : undefined;
}

function stringParam(value: unknown): string | undefined {
	return typeof value === 'string' && value.trim() ? value.trim() : undefined;
}

function focusAreaParam(value: unknown): FocusAreaValue | undefined {
	return value !== null && typeof value === 'object' && ('lat_min' in value || 'units' in value)
		? (value as FocusAreaValue)
		: undefined;
}

function booleanParam(value: unknown): boolean | undefined {
	return typeof value === 'boolean' ? value : undefined;
}

function recordParam(value: unknown): Record<string, unknown> | undefined {
	if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
		return value as Record<string, unknown>;
	}
	return undefined;
}

function tupleListParam(value: unknown): [number, number][] | undefined {
	if (!Array.isArray(value) || value.length === 0) return undefined;
	const tuples: [number, number][] = [];
	for (const item of value) {
		if (!Array.isArray(item) || item.length !== 2) return undefined;
		const a = Number(item[0]);
		const b = Number(item[1]);
		if (!Number.isFinite(a) || !Number.isFinite(b)) return undefined;
		tuples.push([a, b]);
	}
	return tuples;
}

function numberListParam(value: unknown): number[] | undefined {
	if (!Array.isArray(value) || value.length === 0) return undefined;
	const nums: number[] = [];
	for (const item of value) {
		const n = Number(item);
		if (!Number.isFinite(n)) return undefined;
		nums.push(n);
	}
	return nums;
}

function coerceRuleParamValue(raw: unknown, spec?: OnsetRuleParamSpec): unknown {
	if (raw === undefined || raw === '') return undefined;
	if (raw === null) return null;
	if (spec?.type === 'bool') return Boolean(raw);
	if (typeof raw === 'boolean') return raw;
	const num = Number(raw);
	return Number.isFinite(num) ? num : raw;
}

// The shared parameters under "How onset is detected".
const ONSET_PARAM_KEYS = [
	'wet_threshold',
	'wet_init',
	'wet_spell',
	'dry_spell',
	'dry_extent',
	'nc_mask',
	'thresh_file',
	'thresh_var',
	'mok',
	'fallback_date',
	'ref_model',
	'ref_model_dir',
	'ref_model_source_id'
] as const;

function hasValue(value: unknown): boolean {
	return value !== undefined && value !== null && value !== '';
}

// Number inputs write strings, so 1998 and '1998' are the same value.
function sameValue(a: unknown, b: unknown): boolean {
	if (typeof a === 'object' || typeof b === 'object')
		return JSON.stringify(a) === JSON.stringify(b);
	return String(a ?? '') === String(b ?? '');
}

function differsFromDefaults(
	current: Record<string, unknown>,
	defaults: Record<string, unknown>
): boolean {
	return Object.keys(current).some((key) => !sameValue(current[key], defaults[key]));
}

/**
 * Owns benchmark-setup state for the manual form and the chat-assisted flow.
 * Components read fields and call the action methods; all selection and
 * validation state lives here rather than being threaded through props.
 */
export class BenchmarkSetupForm {
	regions = $state<Region[]>([]);
	datasets = $state<Dataset[]>([]);
	parameterDefaults = $state<RompDefaults | null>(null);
	guardrails = $state<GuardrailThresholds | null>(null);
	onsetRules = $state<OnsetRuleSpec[]>([]);
	dataLoaded = $state(false);

	spec = $state<BenchmarkRunSpec | null>(null);
	validation = $state<BenchmarkValidation | null>(null);
	models = $state<ModelConfig[]>([]);
	selectedRegionId = $state('');
	selectedDatasetId = $state('');
	selectedModelIds = $state<string[]>([]);
	forecastWindowDays = $state<number | null>(30);
	sharedAdvancedParams = $state<Record<string, SharedParamValue>>({});
	perModelOverrides = $state<ModelOverrides>({});
	// Each selected model's overrides as first seeded, so changing the dataset
	// (which moves the clamped defaults) doesn't count as a user edit.
	private seededDefaults = $state<Record<string, Record<string, unknown>>>({});
	submitting = $state(false);
	syncingConfig = $state(false);
	manualConfigDirty = $state(false);
	error = $state<string | null>(null);
	chatSessionId = $state<string | null>(null);

	readonly selectedRegion = $derived(
		this.regions.find((region) => region.id === this.selectedRegionId) ?? null
	);
	readonly selectedDataset = $derived(
		this.datasets.find((dataset) => dataset.id === this.selectedDatasetId) ?? null
	);
	readonly availableModels = $derived(this.models.filter((model) => this.onObservationGrid(model)));
	readonly otherGridModels = $derived(
		this.models.filter((model) => !this.onObservationGrid(model))
	);
	readonly selectedModels = $derived(
		this.models.filter((model) => this.selectedModelIds.includes(model.id))
	);
	readonly activeOnsetRuleName = $derived(
		stringParam(this.sharedAdvancedParams.onset_rule) ?? DEFAULT_ONSET_RULE
	);
	readonly activeOnsetRuleSpec = $derived(
		this.onsetRules.find((rule) => rule.name === this.activeOnsetRuleName)
	);
	readonly activeOnsetRuleParams = $derived.by((): Record<string, unknown> => {
		const params = this.sharedAdvancedParams;
		const merged: Record<string, unknown> = {};
		if (this.activeOnsetRuleName === DEFAULT_ONSET_RULE) {
			for (const key of ['wet_threshold', ...LEGACY_FLAT_KEYS]) {
				if (params[key] !== undefined && params[key] !== '') merged[key] = params[key];
			}
		}
		const ruleParams = recordParam(params.onset_rule_params);
		if (ruleParams) {
			for (const [k, v] of Object.entries(ruleParams)) {
				if (v !== undefined && v !== '') merged[k] = v;
			}
		}
		return merged;
	});
	readonly onsetValidationErrors = $derived(
		validateOnsetRuleClient(
			this.activeOnsetRuleName,
			this.activeOnsetRuleParams,
			this.activeOnsetRuleSpec,
			this.forecastWindowDays,
			this.selectedModels,
			this.parameterDefaults
		)
	);
	readonly verificationPreset = $derived<VerificationPresetId>(
		detectVerificationPreset(
			this.forecastWindowDays,
			this.sharedAdvancedParams.verification_window_list,
			this.sharedAdvancedParams.tolerance_days_list,
			this.sharedAdvancedParams.day_bins
		)
	);
	readonly onsetCustomised = $derived.by(() => {
		if (this.activeOnsetRuleName !== DEFAULT_ONSET_RULE) return true;
		const ruleParams = recordParam(this.sharedAdvancedParams.onset_rule_params);
		if (ruleParams && Object.values(ruleParams).some(hasValue)) return true;
		return ONSET_PARAM_KEYS.some((key) => hasValue(this.sharedAdvancedParams[key]));
	});
	readonly yearsCustomised = $derived(
		this.selectedModelIds.some((id) =>
			differsFromDefaults(
				this.perModelOverrides[id] ?? {},
				this.seededDefaults[id] ?? this.defaultModelOverride(id)
			)
		)
	);
	readonly canRun = $derived(
		Boolean(
			this.selectedDatasetId &&
			this.selectedModelIds.length > 0 &&
			!(this.validation?.errors.length ?? 0) &&
			this.onsetValidationErrors.length === 0
		)
	);
	readonly runState = $derived(
		this.submitting ? 'running' : this.canRun ? 'runnable' : (this.spec?.status ?? 'collecting')
	);

	private modelsRequestToken = 0;
	private onsetRulesLoaded = false;

	constructor(
		private getStore: () => BenchmarkStore,
		private onSubmitted: (runId: string, chatSessionId: string | null) => void
	) {}

	ensureOnsetRules = async () => {
		if (this.onsetRules.length > 0 || this.onsetRulesLoaded) return;
		this.onsetRulesLoaded = true;
		try {
			this.onsetRules = await getOnsetRules();
		} catch {
			// Fall back to default rule metadata when offline or unavailable.
		}
	};

	applySpec = (nextSpec: BenchmarkRunSpec, nextValidation?: BenchmarkValidation | null) => {
		this.spec = nextSpec;
		this.validation = nextValidation ?? this.validation;
		const datasetChanged = (nextSpec.dataset_id ?? '') !== this.selectedDatasetId;
		this.selectedRegionId = nextSpec.region_id ?? '';
		this.selectedDatasetId = nextSpec.dataset_id ?? '';
		this.selectedModelIds = nextSpec.model_ids;
		this.forecastWindowDays = nextSpec.forecast_window_days ?? null;
		const advanced = nextSpec.advanced_params ?? {};
		this.sharedAdvancedParams = Object.fromEntries(
			Object.entries(advanced).filter(([key]) => key !== 'per_model_params')
		) as Record<string, SharedParamValue>;
		this.perModelOverrides = (advanced.per_model_params as ModelOverrides | null) ?? {};
		if (datasetChanged) return this.loadModels(this.selectedDatasetId);
	};

	/**
	 * Begin from an earlier benchmark's setup. Observations and models that are no
	 * longer offered are left for the user to choose again.
	 */
	startFrom = async (start: BenchmarkStart) => {
		const known = <T extends { id: string }>(items: T[], id: string | null | undefined) =>
			id && items.some((item) => item.id === id) ? id : '';
		this.selectedRegionId = known(this.regions, start.regionId);
		this.selectedDatasetId = known(this.datasets, start.datasetId);
		this.selectedModelIds = start.modelIds;
		if (start.forecastWindowDays !== undefined) {
			this.forecastWindowDays = start.forecastWindowDays;
		}
		this.sharedAdvancedParams = { ...start.sharedParams };
		await this.loadModels(this.selectedDatasetId);
		this.dropUnavailableModels();
	};

	private markManualConfigDirty() {
		this.manualConfigDirty = true;
		this.validation = null;
	}

	/** The models offered are the ones with data where the chosen observations have it. */
	private async loadModels(datasetId: string) {
		const token = ++this.modelsRequestToken;
		if (!datasetId) {
			this.models = [];
			return;
		}
		const fetchedModels = await getModelsScoredWith(datasetId);
		if (token !== this.modelsRequestToken) return;
		this.models = fetchedModels;
		this.dropUnavailableModels();
		for (const modelId of this.selectedModelIds) {
			if (this.perModelOverrides[modelId]) continue;
			this.seedOverride(modelId, this.defaultModelOverride(modelId, fetchedModels));
		}
	}

	observationsAdded = async (id: string) => {
		const previous = this.selectedDatasetId;
		try {
			const datasets = await getDatasets();
			if (!datasets.some((dataset) => dataset.id === id)) {
				this.error = 'The new observations are not ready to use. Check the record in Data.';
				return;
			}
			this.datasets = datasets;
			if (this.selectedDatasetId === previous) await this.setDatasetId(id);
		} catch (e) {
			this.error = `Observations were added. Could not refresh the benchmark choices. ${failureMessage(e)}`;
		}
	};

	/** Reload the models offered with the chosen observations, and select a newly added one if it fits. */
	modelAdded = async (id: string) => {
		try {
			await this.loadModels(this.selectedDatasetId);
		} catch (e) {
			this.error = `Your model was added, but the model list couldn't be refreshed: ${failureMessage(e)}`;
			return;
		}
		const offered = this.availableModels.some((model) => model.id === id);
		if (offered && !this.selectedModelIds.includes(id)) this.toggleModel(id);
	};

	toggleModel = (id: string) => {
		if (this.selectedModelIds.includes(id)) {
			this.selectedModelIds = this.selectedModelIds.filter((modelId) => modelId !== id);
			const { [id]: _removed, ...remaining } = this.perModelOverrides;
			this.perModelOverrides = remaining;
			this.markManualConfigDirty();
			return;
		}
		this.selectedModelIds = [...this.selectedModelIds, id];
		this.seedOverride(id, this.defaultModelOverride(id));
		this.markManualConfigDirty();
	};

	private seedOverride(modelId: string, defaults: Record<string, unknown>) {
		this.seededDefaults = { ...this.seededDefaults, [modelId]: defaults };
		this.perModelOverrides = {
			...this.perModelOverrides,
			[modelId]: defaults as ModelOverrides[string]
		};
	}

	private defaultModelOverride(modelId: string, modelList = this.models) {
		const cfg = modelList.find((model) => model.id === modelId);
		if (!cfg) return {};
		const obsStart = this.selectedDataset?.obs_year_start ?? null;
		const obsEnd = this.selectedDataset?.obs_year_end ?? null;
		const clampYear = (year: number) => {
			let nextYear = year;
			if (obsStart !== null) nextYear = Math.max(nextYear, obsStart);
			if (obsEnd !== null) nextYear = Math.min(nextYear, obsEnd);
			return nextYear;
		};
		const clampDate = (date: string) => `${clampYear(Number(date.slice(0, 4)))}${date.slice(4)}`;
		return {
			start_date: clampDate(cfg.start_date),
			end_date: clampDate(cfg.end_date),
			start_year_clim: clampYear(cfg.start_year_clim),
			end_year_clim: clampYear(cfg.end_year_clim),
			init_days: cfg.init_days,
			...(cfg.date_filter_year != null && { date_filter_year: cfg.date_filter_year }),
			parallel: !cfg.probabilistic,
			probabilistic: cfg.probabilistic,
			members: cfg.members ?? '',
			model_var: cfg.model_var !== 'tp' ? cfg.model_var : '',
			file_pattern: cfg.file_pattern !== '{}.nc' ? cfg.file_pattern : ''
		};
	}

	setSharedParam = (key: string, value: SharedParamValue) => {
		this.sharedAdvancedParams = { ...this.sharedAdvancedParams, [key]: value };
		this.markManualConfigDirty();
	};

	setOnsetRule = (ruleName: string) => {
		const next: Record<string, SharedParamValue> = {
			...this.sharedAdvancedParams,
			onset_rule: ruleName === DEFAULT_ONSET_RULE ? null : ruleName,
			onset_rule_params: null
		};
		if (ruleName !== DEFAULT_ONSET_RULE) {
			for (const key of LEGACY_FLAT_KEYS) delete next[key];
		}
		if (usesThresholdForRule(ruleName, this.onsetRules) === 'ignored') {
			delete next.wet_threshold;
			delete next.thresh_file;
			delete next.thresh_var;
		}
		this.sharedAdvancedParams = next;
		this.markManualConfigDirty();
	};

	setOnsetRuleParam = (paramName: string, value: unknown) => {
		const next: Record<string, SharedParamValue> = { ...this.sharedAdvancedParams };
		if (
			this.activeOnsetRuleName === DEFAULT_ONSET_RULE &&
			(LEGACY_FLAT_KEYS as readonly string[]).includes(paramName)
		) {
			next[paramName] = value as SharedParamValue;
			const existing = recordParam(next.onset_rule_params);
			if (existing && paramName in existing) {
				const { [paramName]: _removed, ...rest } = existing;
				next.onset_rule_params = Object.keys(rest).length > 0 ? rest : null;
			}
		} else {
			const existing = { ...(recordParam(next.onset_rule_params) ?? {}) };
			if (value === '' || value === undefined) {
				delete existing[paramName];
			} else {
				existing[paramName] = value;
			}
			next.onset_rule_params = Object.keys(existing).length > 0 ? existing : null;
		}
		this.sharedAdvancedParams = next;
		this.markManualConfigDirty();
	};

	applyVerificationPreset = (presetId: Exclude<VerificationPresetId, 'custom'>) => {
		const preset = VERIFICATION_PRESETS.find((p) => p.id === presetId);
		if (!preset) return;
		this.forecastWindowDays = preset.forecastWindowDays;
		const copyTuples = (tuples: [number, number][] | null): [number, number][] | null =>
			tuples ? tuples.map(([a, b]): [number, number] => [a, b]) : null;
		this.sharedAdvancedParams = {
			...this.sharedAdvancedParams,
			verification_window_list: copyTuples(preset.verification_window_list),
			tolerance_days_list: preset.tolerance_days_list ? [...preset.tolerance_days_list] : null,
			day_bins: copyTuples(preset.day_bins)
		};
		this.markManualConfigDirty();
	};

	setReferenceModelSourceId = (sourceId: string) => {
		const next: Record<string, SharedParamValue> = {
			...this.sharedAdvancedParams,
			ref_model_source_id: sourceId || null
		};
		delete next.ref_model;
		delete next.ref_model_dir;
		this.sharedAdvancedParams = next;
		this.markManualConfigDirty();
	};

	setOverride = (modelId: string, key: string, value: ModelOverrideValue) => {
		this.perModelOverrides = {
			...this.perModelOverrides,
			[modelId]: { ...(this.perModelOverrides[modelId] ?? {}), [key]: value }
		};
		this.markManualConfigDirty();
	};

	getOverride = <T>(modelId: string, key: string, fallback: T): T => {
		const value = this.perModelOverrides[modelId]?.[key];
		return value !== undefined ? (value as T) : fallback;
	};

	// A dataset's filing region can change without changing the chosen scoring area.
	setRegionId = (id: string) => {
		if (id === this.selectedRegionId) return;
		const area = focusAreaParam(this.sharedAdvancedParams.focus_area);
		const iso = this.selectedRegion?.boundary_iso;
		if (area && 'units' in area && !area.iso && iso) {
			this.sharedAdvancedParams = { ...this.sharedAdvancedParams, focus_area: { ...area, iso } };
		}
		this.selectedRegionId = id;
		this.markManualConfigDirty();
	};

	// Observations decide which models are offered, and the region the run starts in.
	// Models already picked stay picked where they still fit.
	setDatasetId = (id: string) => {
		if (id === this.selectedDatasetId) return;
		this.selectedDatasetId = id;
		const dataset = this.datasets.find((item) => item.id === id);
		this.setRegionId(dataset?.region ?? '');
		if (dataset?.obs_file_pattern)
			this.setSharedParam('obs_file_pattern', dataset.obs_file_pattern);
		this.dropUnavailableModels();
		this.markManualConfigDirty();
		return this.loadModels(id);
	};

	/** Whether a model can be scored against the selected observations without regridding. */
	private onObservationGrid(model: ModelConfig): boolean {
		return gridsMatch(this.selectedDataset?.grid_step_deg, model.grid_step_deg);
	}

	private dropUnavailableModels() {
		const available = new Set(this.availableModels.map((model) => model.id));
		this.selectedModelIds = this.selectedModelIds.filter((id) => available.has(id));
		this.perModelOverrides = Object.fromEntries(
			Object.entries(this.perModelOverrides).filter(([id]) => available.has(id))
		);
		const refSourceId = stringParam(this.sharedAdvancedParams.ref_model_source_id);
		if (refSourceId && !available.has(refSourceId)) {
			this.sharedAdvancedParams = {
				...this.sharedAdvancedParams,
				ref_model_source_id: null
			};
		}
	}

	setForecastWindowDays = (days: number | null) => {
		this.forecastWindowDays = days;
		this.markManualConfigDirty();
	};

	private sharedAdvancedPatch(includeNullClears = false): Record<string, unknown> {
		const params = this.sharedAdvancedParams;
		const previous = this.spec?.advanced_params ?? {};
		const activeRule = stringParam(params.onset_rule) ?? DEFAULT_ONSET_RULE;
		const isLegacy = activeRule === DEFAULT_ONSET_RULE;
		const usesThreshold = usesThresholdForRule(activeRule, this.onsetRules);

		const rawRuleParams = recordParam(params.onset_rule_params);
		const specsByName = new Map(
			(this.activeOnsetRuleSpec?.params ?? []).map((spec) => [spec.name, spec])
		);
		let cleanedRuleParams: Record<string, unknown> | undefined;
		if (rawRuleParams) {
			const entries: [string, unknown][] = [];
			for (const [key, val] of Object.entries(rawRuleParams)) {
				const coerced = coerceRuleParamValue(val, specsByName.get(key));
				if (coerced !== undefined) entries.push([key, coerced]);
			}
			if (entries.length > 0) cleanedRuleParams = Object.fromEntries(entries);
		}

		const threshFile = usesThreshold !== 'ignored' ? stringParam(params.thresh_file) : undefined;
		const refSourceId = stringParam(params.ref_model_source_id);
		const verificationWindowList = tupleListParam(params.verification_window_list);
		const toleranceDaysList = numberListParam(params.tolerance_days_list);
		const dayBins = tupleListParam(params.day_bins);

		const resolved: Record<string, unknown> = {
			obs: stringParam(params.obs),
			obs_file_pattern: stringParam(params.obs_file_pattern),
			obs_var: stringParam(params.obs_var),
			onset_rule: !isLegacy ? activeRule : undefined,
			onset_rule_params: cleanedRuleParams,
			wet_threshold: usesThreshold !== 'ignored' ? numberParam(params.wet_threshold) : undefined,
			wet_init: isLegacy ? numberParam(params.wet_init) : undefined,
			wet_spell: isLegacy ? numberParam(params.wet_spell) : undefined,
			dry_spell: isLegacy ? numberParam(params.dry_spell) : undefined,
			dry_extent: isLegacy ? numberParam(params.dry_extent) : undefined,
			mok: stringParam(params.mok),
			fallback_date: stringParam(params.fallback_date),
			onset_percentage_threshold: numberParam(params.onset_percentage_threshold),
			verification_window_list: verificationWindowList,
			tolerance_days_list: toleranceDaysList,
			day_bins: dayBins,
			nc_mask: stringParam(params.nc_mask),
			focus_area: focusAreaParam(params.focus_area),
			thresh_file: threshFile,
			thresh_var: threshFile ? stringParam(params.thresh_var) : undefined,
			ref_model_source_id: refSourceId,
			ref_model: refSourceId ? undefined : stringParam(params.ref_model),
			ref_model_dir: refSourceId ? undefined : stringParam(params.ref_model_dir)
		};

		const patch: Record<string, unknown> = {};
		for (const [key, value] of Object.entries(resolved)) {
			if (value !== undefined) {
				patch[key] = value;
			} else if (includeNullClears && (key in params || key in previous)) {
				// Cleared keys must reach the chat server as explicit null so the merge drops them.
				patch[key] = null;
			}
		}
		return patch;
	}

	private perModelPatch() {
		const overrides: Record<string, Partial<JobParams>> = {};
		for (const modelId of this.selectedModelIds) {
			const raw = this.perModelOverrides[modelId] ?? {};
			const probabilistic = booleanParam(raw.probabilistic);
			overrides[modelId] = {
				...(stringParam(raw.start_date) && { start_date: stringParam(raw.start_date) }),
				...(stringParam(raw.end_date) && { end_date: stringParam(raw.end_date) }),
				...(numberParam(raw.start_year_clim) !== undefined && {
					start_year_clim: numberParam(raw.start_year_clim)
				}),
				...(numberParam(raw.end_year_clim) !== undefined && {
					end_year_clim: numberParam(raw.end_year_clim)
				}),
				...(stringParam(raw.init_days) && { init_days: stringParam(raw.init_days) }),
				...(numberParam(raw.date_filter_year) !== undefined && {
					date_filter_year: numberParam(raw.date_filter_year)
				}),
				...(probabilistic !== undefined && { probabilistic }),
				parallel: probabilistic ? false : Boolean(raw.parallel ?? true),
				...(stringParam(raw.members) && { members: stringParam(raw.members) }),
				...(probabilistic &&
					numberParam(raw.onset_percentage_threshold) !== undefined && {
						onset_percentage_threshold: numberParam(raw.onset_percentage_threshold)
					}),
				...(stringParam(raw.model_var) && { model_var: stringParam(raw.model_var) }),
				...(stringParam(raw.file_pattern) && { file_pattern: stringParam(raw.file_pattern) })
			};
		}
		return overrides;
	}

	private configPatch(): Partial<BenchmarkRunSpec> {
		const modelParams = this.perModelPatch();
		return {
			intent: this.spec?.intent ?? '',
			region_id: this.selectedRegionId || null,
			dataset_id: this.selectedDatasetId || null,
			model_ids: this.selectedModelIds,
			event_type: this.spec?.event_type ?? 'monsoon_onset',
			forecast_window_days: this.forecastWindowDays,
			advanced_params: {
				...this.sharedAdvancedPatch(true),
				...(Object.keys(modelParams).length > 0 && { per_model_params: modelParams })
			}
		};
	}

	syncBenchmarkConfig = async ({ showErrors = true } = {}) => {
		if (!this.chatSessionId) return null;
		this.syncingConfig = true;
		if (showErrors) this.error = null;
		try {
			const updated = await updateChatBenchmarkConfig(this.chatSessionId, this.configPatch());
			this.applySpec(updated.benchmark_config, updated.benchmark_validation);
			this.manualConfigDirty = false;
			if (showErrors && updated.benchmark_validation.errors.length > 0) {
				this.error = updated.benchmark_validation.errors[0];
			}
			return updated;
		} catch (e) {
			if (showErrors) this.error = failureMessage(e);
			return null;
		} finally {
			this.syncingConfig = false;
		}
	};

	handleSessionReady = (id: string) => {
		this.chatSessionId = id;
		if (this.manualConfigDirty) void this.syncBenchmarkConfig({ showErrors: false });
	};

	runBenchmark = async () => {
		if (!this.canRun) {
			this.error = 'The benchmark plan is missing required fields.';
			return;
		}
		this.submitting = true;
		this.error = null;
		try {
			if (!this.chatSessionId) {
				const result = await this.getStore().submitRuns({
					datasetId: this.selectedDatasetId,
					modelNames: this.selectedModelIds,
					sharedParams: {
						...(this.selectedRegionId && { region: this.selectedRegionId }),
						event_type: this.spec?.event_type ?? 'monsoon_onset',
						...(this.forecastWindowDays !== null && {
							max_forecast_day: this.forecastWindowDays
						}),
						...(this.sharedAdvancedPatch(false) as Partial<JobParams>)
					},
					perModelOverrides: this.perModelPatch()
				});
				this.handleBenchmarkSubmitted(result.runId, result.jobs, null);
				return;
			}
			const updated = await this.syncBenchmarkConfig({ showErrors: true });
			if (!updated) {
				this.submitting = false;
				return;
			}
			if (!updated.benchmark_validation.can_run) {
				this.error =
					updated.benchmark_validation.errors[0] ??
					'The benchmark plan is missing required fields.';
				this.submitting = false;
				return;
			}
			const response = await submitChatBenchmark(this.chatSessionId);
			this.applySpec(response.benchmark_config, response.benchmark_validation);
			this.handleBenchmarkSubmitted(response.run_id, response.jobs, this.chatSessionId);
		} catch (e) {
			this.error = failureMessage(e);
			this.submitting = false;
		}
	};

	handleBenchmarkSubmitted = (runId: string, jobs: Job[], sessionId: string | null) => {
		this.submitting = false;
		this.getStore().acceptSubmittedJobs(runId, jobs);
		this.onSubmitted(runId, sessionId);
	};
}
