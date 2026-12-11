import { describe, expect, it } from 'vitest';

import type { ModelConfig, OnsetRuleSpec } from '../src/lib/api';
import {
	computeRuleLookahead,
	detectVerificationPreset,
	onsetRuleDisplayName,
	summarizeOnsetProvenance,
	validateOnsetRuleClient,
	VERIFICATION_PRESETS
} from '../src/lib/onset-rules';

const LEGACY_SPEC: OnsetRuleSpec = {
	name: 'legacy',
	display_name: 'Standard wet spell',
	description: 'Standard rule',
	is_default: true,
	uses_threshold: 'required',
	settings: [
		{
			name: 'wet_threshold',
			type: 'float',
			default: 1.0,
			min: 0,
			max: null,
			unit: 'mm',
			doc: null,
			choices: null,
			label: 'Onset threshold',
			short_label: 'onset threshold'
		}
	],
	params: [
		{
			name: 'wet_init',
			type: 'float',
			default: 1.0,
			min: 0,
			max: 50,
			unit: 'mm',
			doc: null,
			choices: null,
			label: 'Rain that counts as a wet day',
			short_label: 'wet day rain'
		},
		{
			name: 'wet_spell',
			type: 'int',
			default: 3,
			min: 1,
			max: 30,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'Wet spell length',
			short_label: 'wet spell'
		},
		{
			name: 'dry_spell',
			type: 'int',
			default: 0,
			min: 0,
			max: 30,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'Dry spell that cancels onset',
			short_label: 'dry spell'
		},
		{
			name: 'dry_extent',
			type: 'int',
			default: 0,
			min: 0,
			max: 90,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'Days checked for a dry spell',
			short_label: 'dry spell check'
		}
	]
};

const MORON_SPEC: OnsetRuleSpec = {
	name: 'moron_robertson',
	display_name: 'Moron–Robertson',
	description: 'Moron–Robertson rule',
	is_default: false,
	uses_threshold: 'optional',
	settings: [],
	params: [
		{
			name: 'wet_day_mm',
			type: 'float',
			default: 1.0,
			min: 0,
			max: 50,
			unit: 'mm',
			doc: null,
			choices: null,
			label: 'Rain needed on the first day',
			short_label: 'first day rain'
		},
		{
			name: 'wet_days',
			type: 'int',
			default: 5,
			min: 1,
			max: 30,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'Wet spell length',
			short_label: 'wet spell'
		},
		{
			name: 'threshold',
			type: 'float | None',
			default: null,
			min: 0,
			max: 500,
			unit: 'mm',
			doc: null,
			choices: null,
			label: 'Wet spell rain total',
			short_label: 'onset threshold'
		},
		{
			name: 'follow_days',
			type: 'int',
			default: 30,
			min: 0,
			max: 90,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'Days checked for a dry spell',
			short_label: 'dry spell check'
		},
		{
			name: 'dry_window',
			type: 'int',
			default: 10,
			min: 1,
			max: 60,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'Dry spell length',
			short_label: 'dry spell'
		},
		{
			name: 'dry_min_mm',
			type: 'float',
			default: 5.0,
			min: 0,
			max: 200,
			unit: 'mm',
			doc: null,
			choices: null,
			label: 'Rain below which a spell is dry',
			short_label: 'dry day rain'
		}
	]
};

const TWO_STAGE_SPEC: OnsetRuleSpec = {
	name: 'two_stage',
	display_name: 'Two-stage',
	description: 'Two-stage rule',
	is_default: false,
	uses_threshold: 'ignored',
	settings: [],
	params: [
		{
			name: 'stage1_days',
			type: 'int',
			default: 10,
			min: 1,
			max: 60,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'First stage length',
			short_label: 'first stage'
		},
		{
			name: 'stage1_mm',
			type: 'float',
			default: 10.0,
			min: 0,
			max: 500,
			unit: 'mm',
			doc: null,
			choices: null,
			label: 'First stage rain',
			short_label: 'first stage rain'
		},
		{
			name: 'stage2_days',
			type: 'int',
			default: 20,
			min: 1,
			max: 90,
			unit: 'days',
			doc: null,
			choices: null,
			label: 'Second stage length',
			short_label: 'second stage'
		},
		{
			name: 'stage2_mm',
			type: 'float',
			default: 20.0,
			min: 0,
			max: 1000,
			unit: 'mm',
			doc: null,
			choices: null,
			label: 'Second stage rain',
			short_label: 'second stage rain'
		},
		{
			name: 'inclusive',
			type: 'bool',
			default: true,
			min: null,
			max: null,
			unit: null,
			doc: null,
			choices: null,
			label: 'Totals may equal the amounts',
			short_label: 'totals may equal'
		}
	]
};

function model(overrides: Partial<ModelConfig> = {}): ModelConfig {
	return {
		id: 'aifs',
		display_name: 'AIFS',
		region: 'india',
		model_type: 'graph',
		model_dir: '/models/aifs',
		model_var: 'tp',
		unit_cvt: null,
		file_pattern: '{}.nc',
		probabilistic: false,
		members: null,
		init_days: '0,3',
		start_date: '2015-05-01',
		end_date: '2024-09-30',
		start_year_clim: 2015,
		end_year_clim: 2024,
		forecast_steps: 45,
		...overrides
	};
}

describe('computeRuleLookahead', () => {
	it('mirrors Standard wet spell (legacy) lookahead with and without dry check', () => {
		expect(computeRuleLookahead('legacy', { wet_spell: 3, dry_extent: 0 })).toBe(2);
		expect(computeRuleLookahead('legacy', { wet_spell: 5, dry_extent: 5 })).toBe(4);
		expect(computeRuleLookahead('legacy', { wet_spell: 3, dry_extent: 10 })).toBe(9);
	});

	it('mirrors Two-stage lookahead', () => {
		expect(computeRuleLookahead('two_stage', {})).toBe(29);
		expect(computeRuleLookahead('two_stage', { stage1_days: 7, stage2_days: 14 })).toBe(20);
	});

	it('mirrors Moron–Robertson lookahead with and without dry veto', () => {
		expect(computeRuleLookahead('moron_robertson', {})).toBe(29);
		expect(computeRuleLookahead('moron_robertson', { wet_days: 5, follow_days: 0 })).toBe(4);
		expect(computeRuleLookahead('moron_robertson', { wet_days: 5, follow_days: 20 })).toBe(19);
	});

	it('returns null for an unknown rule', () => {
		expect(computeRuleLookahead('custom_unknown', {})).toBeNull();
	});
});

describe('validateOnsetRuleClient', () => {
	it('enforces parameter bounds', () => {
		const errs = validateOnsetRuleClient('legacy', { wet_spell: 35 }, LEGACY_SPEC, 30, [model()]);
		expect(errs).toEqual(['Wet spell length must be at most 30 days.']);
	});

	it('enforces legacy cross-field rules without exposing internal identifiers', () => {
		const shortExtent = validateOnsetRuleClient(
			'legacy',
			{ wet_spell: 3, dry_spell: 7, dry_extent: 5 },
			LEGACY_SPEC,
			30,
			[model()]
		);
		expect(shortExtent).toHaveLength(1);
		expect(shortExtent[0]).not.toMatch(/legacy/i);

		const zeroDrySpell = validateOnsetRuleClient(
			'legacy',
			{ wet_spell: 3, dry_spell: 0, dry_extent: 10 },
			LEGACY_SPEC,
			30,
			[model()]
		);
		expect(zeroDrySpell).toHaveLength(1);
		expect(zeroDrySpell[0]).toMatch(/at least 1 day/);
	});

	it('enforces Moron–Robertson follow_days >= dry_window when follow_days > 0', () => {
		const errs = validateOnsetRuleClient(
			'moron_robertson',
			{ follow_days: 5, dry_window: 10 },
			MORON_SPEC,
			30,
			[model({ forecast_steps: 60 })]
		);
		expect(errs).toHaveLength(1);
		expect(errs[0]).toMatch(/at least the dry spell length/);

		// follow_days = 0 disables the veto and is valid.
		expect(
			validateOnsetRuleClient(
				'moron_robertson',
				{ follow_days: 0, dry_window: 10 },
				MORON_SPEC,
				30,
				[model({ forecast_steps: 45 })]
			)
		).toEqual([]);
	});

	it('catches lookahead >= maxForecastDay and insufficient model forecast_steps', () => {
		const tooLong = validateOnsetRuleClient(
			'two_stage',
			{ stage1_days: 15, stage2_days: 20 },
			TWO_STAGE_SPEC,
			30,
			[model({ forecast_steps: 60 })]
		);
		expect(tooLong).toHaveLength(1);
		expect(tooLong[0]).toContain('Two-stage');
		expect(tooLong[0]).toContain('34 more days');

		const modelTooShort = validateOnsetRuleClient(
			'two_stage',
			{ stage1_days: 10, stage2_days: 10 },
			TWO_STAGE_SPEC,
			30,
			[model({ display_name: 'FuXi', forecast_steps: 42 })]
		);
		expect(modelTooShort).toHaveLength(1);
		expect(modelTooShort[0]).toContain('FuXi forecasts run 42 days');
		expect(modelTooShort[0]).toContain('needs 49');
	});
});

describe('verification presets and provenance', () => {
	it('detects standard, weekly, extended, and custom verification presets', () => {
		expect(detectVerificationPreset(30, null, null, null)).toBe('standard_15');
		const weekly = VERIFICATION_PRESETS.find((p) => p.id === 'operational_weekly')!;
		expect(
			detectVerificationPreset(
				weekly.forecastWindowDays,
				weekly.verification_window_list,
				weekly.tolerance_days_list,
				weekly.day_bins
			)
		).toBe('operational_weekly');
		expect(detectVerificationPreset(45, null, null, null)).toBe('extended_45');
		expect(detectVerificationPreset(20, [[1, 10]], [2], [[1, 10]])).toBe('custom');
	});

	it('maps internal rule names to user-facing display names and detects fingerprint mismatches', () => {
		expect(onsetRuleDisplayName('legacy')).toBe('Standard wet spell');
		expect(onsetRuleDisplayName('two_stage')).toBe('Two-stage');
		expect(onsetRuleDisplayName('moron_robertson')).toBe('Moron–Robertson');

		const same = summarizeOnsetProvenance([
			{ onset_rule: 'legacy', onset_rule_fingerprint: 'abc123' },
			{ onset_rule: 'legacy', onset_rule_fingerprint: 'abc123' }
		]);
		expect(same).toEqual({
			ruleLabel: 'Standard wet spell',
			distinctRules: ['Standard wet spell'],
			mismatch: false,
			partialProvenance: false
		});

		const mismatched = summarizeOnsetProvenance([
			{ onset_rule: 'legacy', onset_rule_fingerprint: 'abc123' },
			{ onset_rule: 'two_stage', onset_rule_fingerprint: 'def456' }
		]);
		expect(mismatched.mismatch).toBe(true);
		expect(mismatched.distinctRules).toEqual(['Standard wet spell', 'Two-stage']);
	});

	it('flags mismatch when distinct rules lack fingerprints and flags partial provenance alongside non-default rules', () => {
		const noFingerprintMismatch = summarizeOnsetProvenance([
			{ onset_rule: 'legacy' },
			{ onset_rule: 'two_stage' }
		]);
		expect(noFingerprintMismatch.mismatch).toBe(true);
		expect(noFingerprintMismatch.distinctRules).toEqual(['Standard wet spell', 'Two-stage']);

		const partialWithCustomRule = summarizeOnsetProvenance([
			{ onset_rule: null, onset_rule_fingerprint: null },
			{ onset_rule: 'two_stage', onset_rule_fingerprint: 'fp-two-stage' }
		]);
		expect(partialWithCustomRule.mismatch).toBe(false);
		expect(partialWithCustomRule.partialProvenance).toBe(true);
		expect(partialWithCustomRule.ruleLabel).toBe('Two-stage');

		const partialWithLegacy = summarizeOnsetProvenance([
			{ onset_rule: null, onset_rule_fingerprint: null },
			{ onset_rule: 'legacy', onset_rule_fingerprint: 'fp-legacy' }
		]);
		expect(partialWithLegacy.mismatch).toBe(false);
		expect(partialWithLegacy.partialProvenance).toBe(false);
	});

	it('uses romp.yaml fallback default dry_spell = 7 when offline rule spec is absent', () => {
		const errs = validateOnsetRuleClient('legacy', { wet_spell: 3, dry_extent: 5 }, undefined, 30, [
			model()
		]);
		expect(errs).toHaveLength(1);
		expect(errs[0]).toContain('(5)');
		expect(errs[0]).toContain('(7)');
	});
});
