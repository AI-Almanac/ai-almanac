import { modelDisplayName } from '#lib/model-names.js';

import type { MapViewMode, RunDef } from './types';

export { modelDisplayName };

export function isHigherBetterMetric(metricValue: string): boolean {
	return metricValue === 'acc';
}

export function isNeutralDeltaMetric(metricValue: string): boolean {
	return metricValue === 'bias';
}

export function modelRunLabel(run: RunDef) {
	return run.displayName || modelDisplayName(run.modelName);
}

export function viewModeDescription(mode: MapViewMode) {
	if (mode === 'single') return 'Values for the selected model and lead time.';
	if (mode === 'baseline') return 'Compare the selected model with Traditional Climatology.';
	if (mode === 'difference')
		return 'The map subtracts the comparison values from the selected model’s values.';
	return 'Drag the divider to compare two models or lead times.';
}
