import type { CellCoverage, JobMetrics, WindowMetrics } from '#lib/api/jobs.js';
import { CLIMATOLOGY_ONSET_METRIC } from './components/metric-map/lensSelection';

export function coveredPlaces(coverage: CellCoverage) {
	return Object.keys(coverage.by_area).filter((name) => coverage.by_area[name] > 0);
}

export function uncoveredPlaces(coverage: CellCoverage) {
	return Object.keys(coverage.by_area).filter((name) => coverage.by_area[name] === 0);
}

export function coverageWords(coverage: CellCoverage): string {
	const places = coveredPlaces(coverage);
	if (!places.length) return 'No scored cells';
	const where = places.length > 3 ? `${places.length} areas` : places.join(', ');
	const only = uncoveredPlaces(coverage).length ? ' only' : '';
	return `${where}${only} · ${coverage.cells} ${coverage.cells === 1 ? 'cell' : 'cells'}`;
}

export function metricCoverage(row: WindowMetrics, metric: string) {
	return row.coverage_by_metric?.[metric] ?? row.coverage;
}

export function sameCoverage(a?: CellCoverage | null, b?: CellCoverage | null) {
	if (!a || !b) return !a && !b;
	return (
		a.cell_signature === b.cell_signature &&
		a.cells === b.cells &&
		Object.keys(a.by_area).length === Object.keys(b.by_area).length &&
		Object.entries(a.by_area).every(([name, count]) => b.by_area[name] === count)
	);
}

export function rowsShareCoverage(rows: (WindowMetrics | undefined)[], metric: string) {
	if (rows.some((row) => row?.metrics[metric] && row.coverage_unavailable)) return false;
	const coverage = rows.flatMap((row) =>
		row?.metrics[metric] ? [metricCoverage(row, metric)] : []
	);
	return coverage.every((item) => sameCoverage(item, coverage[0]));
}

/** A legacy archive may label its only forecast differently from the registered model. */
export function modelWindow(
	metrics: JobMetrics | undefined,
	model: string | null | undefined,
	window: string,
	reference?: string | null
) {
	const rows = metrics?.windows.filter((row) => row.window === window) ?? [];
	const exact = rows.find((row) => row.model === model);
	if (exact || model === 'climatology') return exact;
	const candidates = rows.filter(
		(row) => row.model !== 'climatology' && row.model !== reference?.trim()
	);
	return candidates.length === 1 ? candidates[0] : undefined;
}

export function coverageNotice(metrics: JobMetrics[], window: string) {
	if (
		metrics.some((job) =>
			job.windows.some((row) => row.window === window && row.coverage_unavailable)
		)
	) {
		return 'The original run did not record which cells were scored.';
	}
	const rows = metrics.flatMap((job) =>
		job.windows.filter((row) => row.window === window && row.coverage)
	);
	const first = rows[0]?.coverage;
	if (!first) return null;
	const varied = rows.some((row) => !sameCoverage(first, row.coverage));
	const label = varied
		? 'Scored cells differ. ' +
			rows.map((row) => `${row.model} · ${coverageWords(row.coverage!)}`).join(' / ')
		: coverageWords(first);
	const missing = Object.keys(first.by_area).filter((name) =>
		rows.every((row) => row.coverage?.by_area[name] === 0)
	);
	const note = missing.length ? `${label}. No scored cells in ${missing.join(', ')}.` : `${label}.`;
	const exceptions = rows.flatMap((row) => {
		const error = row.coverage_by_metric?.mean_mae;
		return error ? [`${row.model} (${error.cells} ${error.cells === 1 ? 'cell' : 'cells'})`] : [];
	});
	return exceptions.length
		? `${note} Onset error uses fewer cells for ${[...new Set(exceptions)].join(', ')}.`
		: note;
}

export function mapCoverage(
	metrics: JobMetrics[],
	jobId: string,
	model: string,
	window: string,
	metric: string
) {
	if (metric === CLIMATOLOGY_ONSET_METRIC) return undefined;
	const row = modelWindow(
		metrics.find((job) => job.job_id === jobId),
		model,
		window
	);
	return row && metricCoverage(row, metric);
}
