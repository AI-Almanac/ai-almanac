/**
 * Client-side onset definition helpers: display names, lookahead computation,
 * parameter/cross-field/horizon validation, verification schedule presets, and
 * provenance comparison. Mirrors `src/ai_almanac/server/services/onset_rules.py`.
 */
import type {
	ModelConfig,
	OnsetRuleParamSpec,
	OnsetRuleSpec,
	RompDefaults
} from '#lib/api/index.js';

export const DEFAULT_ONSET_RULE = 'legacy';

export const LEGACY_FLAT_KEYS = ['wet_init', 'wet_spell', 'dry_spell', 'dry_extent'] as const;

const FALLBACK_DISPLAY_NAMES: Record<string, string> = {
	legacy: 'Standard wet spell',
	moron_robertson: 'Moron–Robertson',
	two_stage: 'Two-stage'
};

const FALLBACK_USES_THRESHOLD: Record<string, 'required' | 'optional' | 'ignored'> = {
	legacy: 'required',
	moron_robertson: 'optional',
	two_stage: 'ignored'
};

function wordsFromId(identifier: string): string {
	const words = identifier.replace(/_/g, ' ').trim();
	return words ? words.charAt(0).toUpperCase() + words.slice(1) : identifier;
}

export function onsetRuleDisplayName(
	ruleName: string | null | undefined,
	rules?: OnsetRuleSpec[]
): string {
	const key = ruleName?.trim() || DEFAULT_ONSET_RULE;
	const spec = rules?.find((rule) => rule.name === key);
	if (spec?.display_name) return spec.display_name;
	return FALLBACK_DISPLAY_NAMES[key] ?? wordsFromId(key);
}

export function usesThresholdForRule(
	ruleName: string | null | undefined,
	rules?: OnsetRuleSpec[]
): 'required' | 'optional' | 'ignored' {
	const key = ruleName?.trim() || DEFAULT_ONSET_RULE;
	const spec = rules?.find((rule) => rule.name === key);
	if (spec?.uses_threshold) return spec.uses_threshold;
	return FALLBACK_USES_THRESHOLD[key] ?? 'optional';
}

function finiteNumber(value: unknown, fallback: number): number {
	if (value === null || value === undefined || value === '') return fallback;
	const parsed = Number(value);
	return Number.isFinite(parsed) ? parsed : fallback;
}

/**
 * Days after a candidate onset day that the onset definition reads to confirm
 * onset. Returns null for unknown rules without a client mirror.
 */
export function computeRuleLookahead(
	ruleName: string,
	params: Record<string, unknown>,
	defaults?: RompDefaults | null
): number | null {
	const key = ruleName?.trim() || DEFAULT_ONSET_RULE;
	if (key === 'legacy') {
		const wetSpell = finiteNumber(params.wet_spell, defaults?.wet_spell ?? 3);
		const dryExtent = finiteNumber(params.dry_extent, defaults?.dry_extent ?? 0);
		const dryCheckOn = dryExtent > wetSpell;
		return (dryCheckOn ? dryExtent : wetSpell) - 1;
	}
	if (key === 'two_stage') {
		const stage1Days = finiteNumber(params.stage1_days, 10);
		const stage2Days = finiteNumber(params.stage2_days, 20);
		return stage1Days + stage2Days - 1;
	}
	if (key === 'moron_robertson') {
		const wetDays = finiteNumber(params.wet_days, 5);
		const followDays = finiteNumber(params.follow_days, 30);
		const vetoDays = followDays > 0 ? followDays : 0;
		return Math.max(wetDays, vetoDays) - 1;
	}
	return null;
}

function validateParamSpec(spec: OnsetRuleParamSpec, rawValue: unknown): string | null {
	if (rawValue === undefined || rawValue === '') return null;
	const [baseType, optional] = spec.type.split(' | ');
	const isNullable = optional === 'None';

	if (rawValue === null) {
		return isNullable ? null : `${spec.label} is required.`;
	}

	if (baseType === 'bool') {
		if (typeof rawValue !== 'boolean') return `${spec.label} must be true or false.`;
		return null;
	}

	const num = typeof rawValue === 'number' ? rawValue : Number(rawValue);
	if (!Number.isFinite(num)) {
		return `${spec.label} must be a valid number.`;
	}
	if (baseType === 'int' && !Number.isInteger(num)) {
		return `${spec.label} must be a whole number.`;
	}
	if (spec.choices && spec.choices.length > 0 && !spec.choices.includes(num)) {
		return `${spec.label} must be one of ${spec.choices.join(', ')}.`;
	}
	if (spec.min != null && num < spec.min) {
		return `${spec.label} must be at least ${spec.min}${spec.unit ? ` ${spec.unit}` : ''}.`;
	}
	if (spec.max != null && num > spec.max) {
		return `${spec.label} must be at most ${spec.max}${spec.unit ? ` ${spec.unit}` : ''}.`;
	}
	return null;
}

function resolvedDefault(
	spec: OnsetRuleParamSpec | undefined,
	defaults: RompDefaults | null | undefined,
	fallback: number
): number {
	if (spec?.default != null && Number.isFinite(Number(spec.default))) {
		return Number(spec.default);
	}
	if (spec && defaults && spec.name in defaults) {
		const d = defaults[spec.name as keyof RompDefaults];
		if (d != null && Number.isFinite(Number(d))) return Number(d);
	}
	return fallback;
}

/**
 * Validate onset definition parameter bounds, cross-field invariants, and
 * lookahead compatibility with `maxForecastDay` and selected models' horizons.
 */
export function validateOnsetRuleClient(
	ruleName: string,
	params: Record<string, unknown>,
	ruleSpec: OnsetRuleSpec | undefined,
	maxForecastDay: number | null,
	selectedModels: ModelConfig[],
	defaults?: RompDefaults | null
): string[] {
	const key = ruleName?.trim() || DEFAULT_ONSET_RULE;
	const displayName = ruleSpec?.display_name ?? onsetRuleDisplayName(key);
	const errors: string[] = [];

	const allSpecs = [...(ruleSpec?.params ?? []), ...(ruleSpec?.settings ?? [])];
	const specByName = new Map(allSpecs.map((spec) => [spec.name, spec]));

	for (const spec of allSpecs) {
		if (!(spec.name in params)) continue;
		const err = validateParamSpec(spec, params[spec.name]);
		if (err) errors.push(err);
	}

	if (errors.length > 0) return errors;

	// Cross-field checks mirroring backend `_cross_field_errors`
	if (key === 'legacy') {
		const wetSpell = finiteNumber(
			params.wet_spell,
			resolvedDefault(specByName.get('wet_spell'), defaults, defaults?.wet_spell ?? 3)
		);
		const drySpell = finiteNumber(
			params.dry_spell,
			resolvedDefault(specByName.get('dry_spell'), defaults, defaults?.dry_spell ?? 7)
		);
		const dryExtent = finiteNumber(
			params.dry_extent,
			resolvedDefault(specByName.get('dry_extent'), defaults, defaults?.dry_extent ?? 0)
		);
		if (dryExtent > 0 && dryExtent < drySpell) {
			errors.push(
				`Days checked for a dry spell (${dryExtent}) must be at least the cancelling dry spell length (${drySpell}), or 0 to disable.`
			);
		}
		if (dryExtent > wetSpell && drySpell < 1) {
			errors.push(
				`Dry spell check is enabled (${dryExtent} > ${wetSpell} days), so the cancelling dry spell length must be at least 1 day.`
			);
		}
	} else if (key === 'moron_robertson') {
		const followDays = finiteNumber(
			params.follow_days,
			resolvedDefault(specByName.get('follow_days'), defaults, 30)
		);
		const dryWindow = finiteNumber(
			params.dry_window,
			resolvedDefault(specByName.get('dry_window'), defaults, 10)
		);
		if (followDays > 0 && followDays < dryWindow) {
			errors.push(
				`Days checked for a dry spell (${followDays}) must be at least the dry spell length (${dryWindow}), or 0 to disable.`
			);
		}
	}

	if (errors.length > 0) return errors;

	// Lookahead fit checks mirroring backend `onset_fit_errors`
	const resolvedParams: Record<string, unknown> = {};
	for (const spec of allSpecs) {
		const val = params[spec.name];
		resolvedParams[spec.name] = val === undefined || val === '' ? spec.default : val;
	}
	for (const [k, v] of Object.entries(params)) {
		if (!(k in resolvedParams) && v !== undefined && v !== '') {
			resolvedParams[k] = v;
		}
	}

	const lookahead = computeRuleLookahead(key, resolvedParams, defaults);
	if (lookahead != null && maxForecastDay != null && maxForecastDay > 0) {
		if (lookahead >= maxForecastDay) {
			errors.push(
				`The ${displayName} onset definition needs ${lookahead} more days after a candidate onset day to confirm it, which must be fewer than the ${maxForecastDay} forecast days scored. Shorten its windows.`
			);
		} else {
			const needed = maxForecastDay + lookahead;
			for (const model of selectedModels) {
				const steps = model.forecast_steps;
				if (steps == null) continue;
				if (steps < maxForecastDay) {
					errors.push(
						`${model.display_name} forecasts run ${steps} days, fewer than the ${maxForecastDay} forecast days scored.`
					);
				} else if (steps < needed) {
					errors.push(
						`${model.display_name} forecasts run ${steps} days, but scoring ${maxForecastDay} forecast days with the ${displayName} onset definition needs ${needed} (${maxForecastDay} scored + ${lookahead} lookahead). Shorten the definition's windows so lookahead is at most ${steps - maxForecastDay} days.`
					);
				}
			}
		}
	}

	return errors;
}

// ---- Verification schedule presets -------------------------------------------

export type VerificationPresetId = 'standard_15' | 'operational_weekly' | 'extended_45' | 'custom';

export type VerificationPreset = {
	id: Exclude<VerificationPresetId, 'custom'>;
	label: string;
	summary: string;
	forecastWindowDays: number;
	verification_window_list: [number, number][] | null;
	tolerance_days_list: number[] | null;
	day_bins: [number, number][] | null;
};

export const VERIFICATION_PRESETS: readonly VerificationPreset[] = [
	{
		id: 'standard_15',
		label: 'Standard 15-day windows',
		summary: 'Days 1–30 · Windows 1–15, 16–30 · Default tolerances & 5-day bins',
		forecastWindowDays: 30,
		verification_window_list: null,
		tolerance_days_list: null,
		day_bins: null
	},
	{
		id: 'operational_weekly',
		label: 'Operational weekly (Weeks 1–4)',
		summary: 'Days 1–28 · Windows 1–7, 8–14, 15–21, 22–28 · Tolerances ±2–5 days',
		forecastWindowDays: 28,
		verification_window_list: [
			[1, 7],
			[8, 14],
			[15, 21],
			[22, 28]
		],
		tolerance_days_list: [2, 3, 4, 5],
		day_bins: [
			[1, 7],
			[8, 14],
			[15, 21],
			[22, 28]
		]
	},
	{
		id: 'extended_45',
		label: 'Extended 45-day',
		summary: 'Days 1–45 · Windows 1–15, 16–30, 31–45 · Tolerances ±3, 5, 7 days',
		forecastWindowDays: 45,
		verification_window_list: [
			[1, 15],
			[16, 30],
			[31, 45]
		],
		tolerance_days_list: [3, 5, 7],
		day_bins: [
			[1, 5],
			[6, 10],
			[11, 15],
			[16, 20],
			[21, 25],
			[26, 30],
			[31, 35],
			[36, 40],
			[41, 45]
		]
	}
];

function jsonEqual(a: unknown, b: unknown): boolean {
	return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

export function detectVerificationPreset(
	forecastWindowDays: number | null,
	verificationWindowList: unknown,
	toleranceDaysList: unknown,
	dayBins: unknown
): VerificationPresetId {
	for (const preset of VERIFICATION_PRESETS) {
		if (
			forecastWindowDays === preset.forecastWindowDays &&
			jsonEqual(verificationWindowList, preset.verification_window_list) &&
			jsonEqual(toleranceDaysList, preset.tolerance_days_list) &&
			jsonEqual(dayBins, preset.day_bins)
		) {
			return preset.id;
		}
	}
	// Legacy 45-day runs without explicit window lists still map cleanly to Extended 45-day.
	if (
		forecastWindowDays === 45 &&
		verificationWindowList == null &&
		toleranceDaysList == null &&
		dayBins == null
	) {
		return 'extended_45';
	}
	return 'custom';
}

// ---- Provenance comparison ---------------------------------------------------

export type OnsetProvenanceEntry = {
	onset_rule?: string | null;
	onset_rule_fingerprint?: string | null;
};

export type OnsetProvenanceSummary = {
	ruleLabel: string | null;
	distinctRules: string[];
	mismatch: boolean;
	partialProvenance: boolean;
};

export function summarizeOnsetProvenance(
	entries: OnsetProvenanceEntry[],
	rules?: OnsetRuleSpec[]
): OnsetProvenanceSummary {
	const fingerprints = new Set<string>();
	const ruleLabels = new Set<string>();
	const rawRules = new Set<string>();
	let missingCount = 0;

	for (const entry of entries) {
		const hasFingerprint = Boolean(entry.onset_rule_fingerprint);
		const rawRule = entry.onset_rule?.trim() || '';
		if (hasFingerprint) {
			fingerprints.add(entry.onset_rule_fingerprint!);
		}
		if (rawRule) {
			rawRules.add(rawRule);
			ruleLabels.add(onsetRuleDisplayName(rawRule, rules));
		}
		if (!hasFingerprint && !rawRule) {
			missingCount += 1;
		}
	}

	const distinctRules = [...ruleLabels];
	const mismatch = fingerprints.size > 1 || distinctRules.length > 1;
	const partialProvenance =
		missingCount > 0 && [...rawRules].some((rule) => rule !== DEFAULT_ONSET_RULE);
	const ruleLabel = distinctRules.length > 0 ? distinctRules.join(' / ') : null;
	return { ruleLabel, distinctRules, mismatch, partialProvenance };
}
