import { getMetricDefinitions, type MetricDefinition } from '#lib/api/index.js';

export type MetricOption = {
	value: string;
	label: string;
};

export type MetricDomain = 'onset' | 'rainfall';

export const METRIC_DOMAIN_LABEL: Record<MetricDomain, string> = {
	onset: 'Onset timing',
	rainfall: 'Daily rainfall'
};

const FALLBACK_ORDER = ['false_alarm_rate', 'miss_rate', 'mean_mae', 'rmse', 'mae', 'bias', 'acc'];
const ONSET_METRICS = new Set(['false_alarm_rate', 'miss_rate', 'mean_mae']);
const RAINFALL_METRICS = new Set(['rmse', 'mae', 'bias', 'acc']);

let cachedDefinitions: Promise<MetricDefinition[]> | null = null;

export function loadMetricDefinitions(): Promise<MetricDefinition[]> {
	cachedDefinitions ??= getMetricDefinitions();
	return cachedDefinitions;
}

export function metricMap(definitions: MetricDefinition[]): Map<string, MetricDefinition> {
	return new Map(definitions.map((definition) => [definition.id, definition]));
}

export function isAnnualMaeMetric(metric: string): boolean {
	return /^mae_\d{4}$/.test(metric);
}

export function metricLabel(
	metric: string,
	definitions: MetricDefinition[] | Map<string, MetricDefinition>
): string {
	const definition =
		definitions instanceof Map ? definitions.get(metric) : metricMap(definitions).get(metric);
	if (definition) return definition.label;
	const annual = metric.match(/^mae_(\d{4})$/);
	if (annual) return `Mean absolute error ${annual[1]}`;
	return metric
		.split('_')
		.map((part) => part.charAt(0).toUpperCase() + part.slice(1))
		.join(' ');
}

export function metricUnit(
	metric: string,
	apiUnit: string | null | undefined,
	definitions: MetricDefinition[] | Map<string, MetricDefinition>
): string {
	const definition =
		definitions instanceof Map ? definitions.get(metric) : metricMap(definitions).get(metric);
	return (
		definition?.unit ??
		apiUnit ??
		(metric === 'false_alarm_rate' || metric === 'miss_rate' ? 'fraction' : 'days')
	);
}

export function isPercentageMetric(metric: string, unit?: string | null): boolean {
	if (metric === 'false_alarm_rate' || metric === 'miss_rate') return true;
	return unit === '%' || (unit === 'fraction' && metric !== 'auc');
}

export function displayMetricUnit(metric: string, unit: string | null | undefined): string | null {
	// Percentages carry their own sign in the formatted value.
	if (isPercentageMetric(metric, unit)) return null;
	if (!unit || unit === 'dimensionless' || (metric === 'auc' && unit === 'fraction')) return null;
	return unit;
}

export function metricDomain(metric: string, unit?: string | null): MetricDomain {
	if (RAINFALL_METRICS.has(metric)) return 'rainfall';
	if (ONSET_METRICS.has(metric) || isAnnualMaeMetric(metric)) return 'onset';
	if (unit === 'mm' || unit === 'mm/day') return 'rainfall';
	return 'onset';
}

export function formatMetricValue(
	value: number | null | undefined,
	unit: string | null | undefined
): string {
	if (value == null) return '—';
	if (unit === 'fraction' || unit === '%') return `${(value * 100).toFixed(1)}%`;
	if (unit === 'days') return `${value.toFixed(1)} d`;
	if (unit === 'mm') return `${value.toFixed(2)} mm`;
	if (unit === 'dimensionless' || unit == null) return value.toFixed(3);
	return `${value.toFixed(2)} ${unit}`;
}

export function formatMetricDelta(
	value: number | null | undefined,
	unit: string | null | undefined
): string {
	if (value == null) return '—';
	const formatted = formatMetricValue(Math.abs(value), unit);
	return `${value >= 0 ? '+' : '-'}${formatted}`;
}

export function metricSortValue(
	metric: string,
	definitions: MetricDefinition[] | Map<string, MetricDefinition>
): number {
	const ids =
		definitions instanceof Map
			? [...definitions.keys()]
			: definitions.map((definition) => definition.id);
	const index = ids.indexOf(metric);
	if (index >= 0) return index;
	const fallbackIndex = FALLBACK_ORDER.indexOf(metric);
	if (fallbackIndex >= 0) return ids.length + fallbackIndex;
	if (isAnnualMaeMetric(metric))
		return ids.length + FALLBACK_ORDER.length + 1000 + Number(metric.slice(4));
	return ids.length + FALLBACK_ORDER.length + 2000;
}

export function orderMetricKeys(
	metrics: Iterable<string>,
	definitions: MetricDefinition[] | Map<string, MetricDefinition>
): string[] {
	return [...metrics].sort((a, b) => {
		const byOrder = metricSortValue(a, definitions) - metricSortValue(b, definitions);
		return byOrder || a.localeCompare(b);
	});
}

export function lowerIsBetter(
	metric: string,
	definitions: MetricDefinition[] | Map<string, MetricDefinition>
): boolean | null {
	if (metric === 'bias') return null;
	if (metric === 'reliability') return true;
	const definition =
		definitions instanceof Map ? definitions.get(metric) : metricMap(definitions).get(metric);
	return definition?.lower_is_better ?? null;
}

export function metricOptions(
	metrics: Iterable<string>,
	definitions: MetricDefinition[] | Map<string, MetricDefinition>
): MetricOption[] {
	return orderMetricKeys(metrics, definitions)
		.filter((metric) => !isAnnualMaeMetric(metric))
		.map((metric) => ({ value: metric, label: metricLabel(metric, definitions) }));
}

/** A "start-end" lead window as lead days; null for "all" or anything else. */
export function parseLeadWindow(window: string): { from: number; to: number } | null {
	const match = /^\s*(\d+)\s*-\s*(\d+)\s*$/.exec(window);
	return match ? { from: Number(match[1]), to: Number(match[2]) } : null;
}

export function windowLabel(window: string): string {
	if (window === 'all') return 'All days';
	return `Days ${window.replace('-', '–')}`;
}
