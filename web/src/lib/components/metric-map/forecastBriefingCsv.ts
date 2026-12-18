/** Pure RFC 4180 CSV briefing table generator for onset forecasts. */
import type { BlendForecastData, BlendForecastPoint, BlendForecastView } from '#lib/api/index.js';
import { usesNamedAreas } from '#lib/components/blend-map/adm3.js';
import { argmax, binDateLabel, onsetHasPassed, windowDelta, type OnsetBins } from '#lib/onset.js';

export type ForecastBriefingCsvArgs = {
	data: BlendForecastData;
	bins: OnsetBins;
	selectedDate: string;
	selectedBin: number;
	cellConsensus: (number | null)[];
};

function csvCell(value: string | number): string {
	const text = String(value);
	if (/[",\r\n]/.test(text)) return `"${text.replace(/"/g, '""')}"`;
	return text;
}

function csvRow(cells: (string | number)[]): string {
	return cells.map(csvCell).join(',');
}

function binColumnName(label: string): string {
	const slug = label
		.toLowerCase()
		.replace(/[^a-z0-9]+/g, '_')
		.replace(/^_+|_+$/g, '');
	return `${slug}_pct`;
}

function formatSignedPct(delta: number): string {
	const pct = Math.round(delta * 100);
	if (pct === 0) return '0';
	return pct > 0 ? `+${pct}` : `${pct}`;
}

type IndexedPoint = { point: BlendForecastPoint; idx: number };

function sortPoints(points: BlendForecastPoint[], named: boolean): IndexedPoint[] {
	const indexed = points.map((point, idx) => ({ point, idx }));
	if (named) {
		return indexed.sort((a, b) =>
			(a.point.id ?? '').toLowerCase().localeCompare((b.point.id ?? '').toLowerCase(), 'en')
		);
	}
	return indexed.sort((a, b) =>
		a.point.lat !== b.point.lat ? b.point.lat - a.point.lat : a.point.lon - b.point.lon
	);
}

export function buildForecastBriefingCsv(args: ForecastBriefingCsvArgs): string {
	const { data, bins, selectedDate, selectedBin, cellConsensus } = args;
	const named = usesNamedAreas(data.points);
	const dateIdx = data.issue_dates.indexOf(selectedDate);
	const prevDate = dateIdx > 0 ? data.issue_dates[dateIdx - 1] : null;

	const deltaHeader = `${binColumnName(bins.labels[selectedBin] ?? 'selected_window').replace(/_pct$/, '')}_delta_pct`;
	const header: string[] = [
		...(named ? ['location'] : ['lat', 'lon']),
		'issue_date',
		'status',
		'most_likely_window',
		'most_likely_dates',
		'most_likely_prob_pct',
		...bins.labels.map(binColumnName),
		...(prevDate ? [deltaHeader, 'compared_to_issue_date'] : [])
	];

	const lines = [csvRow(header)];
	const sorted = sortPoints(data.points, named);

	for (const { point, idx } of sorted) {
		const row = dateIdx >= 0 ? (point.probs[dateIdx] ?? []) : [];
		const prevRow = prevDate ? (point.probs[dateIdx - 1] ?? null) : null;
		const passed = onsetHasPassed(selectedDate, cellConsensus[idx] ?? null);
		const binProbs = bins.labels.map((_, b) => row[b] ?? 0);
		const bestIdx = argmax(binProbs);
		const bestProb = binProbs[bestIdx] ?? 0;
		const hasSummary = !passed && bestProb > 0;

		const cells: (string | number)[] = [
			...(named ? [point.id ?? `${point.lat},${point.lon}`] : [point.lat, point.lon]),
			selectedDate,
			passed ? 'Peak onset window passed' : 'Active',
			hasSummary ? bins.labels[bestIdx] : '',
			hasSummary ? binDateLabel(bins, selectedDate, bestIdx) : '',
			hasSummary ? Math.round(bestProb * 100) : '',
			...binProbs.map((p) => (passed ? '' : Math.round(p * 100)))
		];

		if (prevDate) {
			const delta = passed
				? null
				: windowDelta(bins, selectedDate, row, prevDate, prevRow, selectedBin).delta;
			cells.push(delta === null ? '' : formatSignedPct(delta), prevDate);
		}

		lines.push(csvRow(cells));
	}

	return lines.join('\n');
}

function filenamePart(value: string) {
	return value
		.normalize('NFKD')
		.replace(/[\u0300-\u036f]/g, '')
		.toLowerCase()
		.replace(/[^a-z0-9]+/g, '-')
		.replace(/^-+|-+$/g, '');
}

export function forecastBriefingFilename(
	area: string | null | undefined,
	selectedDate: string,
	view: BlendForecastView,
	windowLabel: string,
	format: 'csv' | 'zip'
): string {
	const place = filenamePart(area ?? '') || 'onset';
	const product = format === 'zip' ? 'briefing-pack' : 'forecast';
	const blend = view.model === 'daily_model' ? 'day-level-blend' : 'week-level-blend';
	return `${place}-${product}-${selectedDate}-${view.resolution}-${filenamePart(windowLabel)}-${blend}.${format}`;
}

export function downloadForecastCsv(filename: string, csv: string): void {
	const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
	const url = URL.createObjectURL(blob);
	const link = document.createElement('a');
	link.href = url;
	link.download = filename;
	link.click();
	setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
