// ---- App config: capabilities, metric definitions, ROMP defaults -------------
import type { components } from '../api-types.gen';
import { request } from './core';

export type OnsetRuleSpec = components['schemas']['OnsetRuleSpec'];
export type OnsetRuleParamSpec = components['schemas']['OnsetRuleParamSpec'];

export type MetricDefinition = {
	id: string;
	label: string;
	abbreviation: string;
	unit: string | null;
	range?: [number, number];
	lower_is_better?: boolean;
	tolerance_dependent?: boolean;
	/** The value is already a skill score against climatology, so 0 is no skill. */
	skill_score?: boolean;
	/** The score of a forecast with no skill, when it is not 0 (0.5 for ROC area). */
	no_skill?: number;
	description: string;
};

export type RompDefaults = {
	obs: string;
	obs_file_pattern: string;
	obs_var: string;
	model_var: string;
	file_pattern: string;
	region: string;
	nc_mask: string | null;
	thresh_file: string | null;
	wet_threshold: number;
	wet_init: number;
	wet_spell: number;
	dry_spell: number;
	dry_extent: number;
	start_date: string;
	end_date: string;
	start_year_clim: number;
	end_year_clim: number;
	max_forecast_day: number;
	probabilistic: boolean;
	members: string;
	parallel: boolean;
	ref_model: string;
	ref_model_dir: string | null;
	init_days: string;
	date_filter_year: number | null;
};

export type AppCapabilities = {
	chat: boolean;
	// Whether new blends train the day-level blend alongside the week-level one.
	day_level_blend?: boolean;
	// Whether the current user can create and manage automatic forecast schedules.
	forecast_scheduling?: boolean;
	local_forecast_unsupported?: boolean;
};

export async function getMetricDefinitions() {
	return request<MetricDefinition[]>('/config/metrics');
}

export async function getRompDefaults() {
	return request<RompDefaults>('/config/romp-defaults');
}

export async function getOnsetRules(): Promise<OnsetRuleSpec[]> {
	return request<OnsetRuleSpec[]>('/config/onset-rules');
}

export async function getCapabilities(): Promise<AppCapabilities> {
	return request<AppCapabilities>('/config/capabilities');
}

/** The thresholds the platform enforces. Read-only: they are a platform setting. */
export type GuardrailThresholds = {
	min_onset_years: number;
	min_training_years: number;
	blend_member_warn: number;
	small_sample_years: number;
	presatellite_end_year: number;
};

export async function getGuardrailThresholds(): Promise<GuardrailThresholds> {
	return request<GuardrailThresholds>('/config/guardrails');
}
