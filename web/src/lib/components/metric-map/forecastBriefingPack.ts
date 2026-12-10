/**
 * Pure forecast briefing pack builder: summary statistics, printable HTML
 * bulletin, metadata manifest, and self-contained ZIP archive packager.
 */
import type {
	BlendForecastData,
	BlendForecastModel,
	BlendForecastPoint,
	BlendForecastResolution
} from '#lib/api/index.js';
import { usesNamedAreas } from '#lib/components/blend-map/adm3.js';
import { buildForecastBriefingCsv } from '#lib/components/metric-map/forecastBriefingCsv.js';
import { buildZip } from '#lib/export/zip.js';
import {
	argmax,
	binDateLabel,
	fmtDate,
	fmtDelta,
	fmtProb,
	onsetHasPassed,
	windowDelta,
	type OnsetBins
} from '#lib/onset.js';

export type BriefingPackArgs = {
	data: BlendForecastData;
	bins: OnsetBins;
	selectedDate: string;
	selectedBin: number;
	cellConsensus: (number | null)[];
	title: string;
	subtitle: string;
	area: string | null | undefined;
	resolution: BlendForecastResolution;
	blendModel: BlendForecastModel;
	colorMode: 'window' | 'expected' | 'change';
	mapPngBytes: Uint8Array;
	exportedAt?: Date;
};

export type BriefingSummaryArgs = Pick<
	BriefingPackArgs,
	'data' | 'bins' | 'selectedDate' | 'selectedBin' | 'cellConsensus'
>;

export type BriefingWindowCount = {
	label: string;
	dates: string;
	count: number;
};

export type BriefingTopShift = {
	location: string;
	current: number;
	previous: number;
	delta: number;
};

export type BriefingSummary = {
	totalLocations: number;
	activeLocations: number;
	passedLocations: number;
	prevDate: string | null;
	windowDistribution: BriefingWindowCount[];
	topShifts: BriefingTopShift[];
};

type ActiveLocationRow = {
	location: string;
	windowLabel: string;
	windowDates: string;
	prob: number | null;
};

const PREVIEW_ROW_LIMIT = 40;
const TOP_SHIFT_LIMIT = 5;
const PACK_FILES = ['bulletin.html', 'map.png', 'forecast.csv', 'metadata.json'] as const;

function escapeHtml(value: string): string {
	return value
		.replace(/&/g, '&amp;')
		.replace(/</g, '&lt;')
		.replace(/>/g, '&gt;')
		.replace(/"/g, '&quot;')
		.replace(/'/g, '&#39;');
}

function pointLabel(point: BlendForecastPoint, named: boolean): string {
	if (named && point.id) return point.id;
	return `${point.lat.toFixed(2)}, ${point.lon.toFixed(2)}`;
}

function sortPoints(
	points: BlendForecastPoint[],
	named: boolean
): { point: BlendForecastPoint; idx: number }[] {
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

function formatExportTimestamp(date: Date): string {
	return `${date.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
}

function formatBlendModelLabel(model: BlendForecastModel): string {
	if (model === 'weekly_model') return 'Weekly blend';
	if (model === 'daily_model') return 'Daily blend';
	return model;
}

export function buildBriefingSummary(args: BriefingSummaryArgs): BriefingSummary {
	const { data, bins, selectedDate, selectedBin, cellConsensus } = args;
	const named = usesNamedAreas(data.points);
	const dateIdx = data.issue_dates.indexOf(selectedDate);
	const prevDate = dateIdx > 0 ? data.issue_dates[dateIdx - 1] : null;

	const windowCounts = new Array<number>(bins.labels.length).fill(0);
	const shifts: BriefingTopShift[] = [];
	let activeLocations = 0;
	let passedLocations = 0;

	for (let idx = 0; idx < data.points.length; idx++) {
		const point = data.points[idx];
		const passed = onsetHasPassed(selectedDate, cellConsensus[idx] ?? null);
		if (passed) {
			passedLocations++;
			continue;
		}
		activeLocations++;

		const row = dateIdx >= 0 ? (point.probs[dateIdx] ?? []) : [];
		const binProbs = bins.labels.map((_, b) => row[b] ?? 0);
		const bestIdx = argmax(binProbs);
		const maxProb = binProbs[bestIdx] ?? 0;
		if (maxProb > 0) {
			windowCounts[bestIdx]++;
		}

		if (prevDate && selectedBin < bins.laterIndex) {
			const prevRow = point.probs[dateIdx - 1] ?? null;
			const result = windowDelta(bins, selectedDate, row, prevDate, prevRow, selectedBin);
			if (
				result.delta !== null &&
				result.previous !== null &&
				Math.round(result.delta * 100) !== 0
			) {
				shifts.push({
					location: pointLabel(point, named),
					current: result.current,
					previous: result.previous,
					delta: result.delta
				});
			}
		}
	}

	const windowDistribution: BriefingWindowCount[] = [];
	for (let b = 0; b < bins.labels.length; b++) {
		if (windowCounts[b] > 0) {
			windowDistribution.push({
				label: bins.labels[b],
				dates: binDateLabel(bins, selectedDate, b),
				count: windowCounts[b]
			});
		}
	}

	shifts.sort(
		(a, b) => Math.abs(b.delta) - Math.abs(a.delta) || a.location.localeCompare(b.location, 'en')
	);

	return {
		totalLocations: data.points.length,
		activeLocations,
		passedLocations,
		prevDate,
		windowDistribution,
		topShifts: shifts.slice(0, TOP_SHIFT_LIMIT)
	};
}

function buildActivePreviewRows(args: BriefingSummaryArgs): ActiveLocationRow[] {
	const { data, bins, selectedDate, cellConsensus } = args;
	const named = usesNamedAreas(data.points);
	const dateIdx = data.issue_dates.indexOf(selectedDate);
	const sorted = sortPoints(data.points, named);
	const rows: ActiveLocationRow[] = [];

	for (const { point, idx } of sorted) {
		if (onsetHasPassed(selectedDate, cellConsensus[idx] ?? null)) continue;
		const row = dateIdx >= 0 ? (point.probs[dateIdx] ?? []) : [];
		const binProbs = bins.labels.map((_, b) => row[b] ?? 0);
		const bestIdx = argmax(binProbs);
		const bestProb = binProbs[bestIdx] ?? 0;
		rows.push({
			location: pointLabel(point, named),
			windowLabel: bestProb > 0 ? bins.labels[bestIdx] : '—',
			windowDates: bestProb > 0 ? binDateLabel(bins, selectedDate, bestIdx) : '',
			prob: bestProb > 0 ? bestProb : null
		});
	}

	return rows;
}

function renderSummaryStrip(summary: BriefingSummary, onsetThreshold: number | null): string {
	const cards: { label: string; value: string }[] = [
		{ label: 'Active locations', value: String(summary.activeLocations) },
		{ label: 'Peak onset passed', value: String(summary.passedLocations) },
		{ label: 'Total locations', value: String(summary.totalLocations) }
	];
	if (onsetThreshold !== null) {
		cards.push({ label: 'Onset threshold', value: `${onsetThreshold} mm` });
	}
	return `<section class="summary-strip" aria-label="Executive summary">
${cards
	.map(
		(card) =>
			`\t<div class="stat-card"><div class="stat-label">${escapeHtml(card.label)}</div><div class="stat-value">${escapeHtml(card.value)}</div></div>`
	)
	.join('\n')}
</section>`;
}

function renderWindowDistribution(summary: BriefingSummary): string {
	if (summary.windowDistribution.length === 0) {
		return `<section class="block">
	<h2>Peak onset window distribution</h2>
	<p class="muted">No active locations with non-zero onset probability for this issue date.</p>
</section>`;
	}

	const denom = Math.max(1, summary.activeLocations);
	const rows = summary.windowDistribution
		.map((item) => {
			const sharePct = Math.round((item.count / denom) * 100);
			return `\t\t<tr>
			<td><strong>${escapeHtml(item.label)}</strong> <span class="muted">(${escapeHtml(item.dates)})</span></td>
			<td class="num">${item.count}</td>
			<td class="num">${sharePct}%</td>
		</tr>`;
		})
		.join('\n');

	return `<section class="block">
	<h2>Peak onset window distribution</h2>
	<table>
		<thead>
			<tr><th>Onset window</th><th class="num">Locations</th><th class="num">Share of active</th></tr>
		</thead>
		<tbody>
${rows}
		</tbody>
	</table>
</section>`;
}

function renderTopShifts(
	summary: BriefingSummary,
	bins: OnsetBins,
	selectedDate: string,
	selectedBin: number
): string {
	if (summary.topShifts.length === 0 || !summary.prevDate) return '';
	const windowLabel = bins.labels[selectedBin] ?? '';
	const windowDates = binDateLabel(bins, selectedDate, selectedBin);

	const rows = summary.topShifts
		.map((shift) => {
			const cls = shift.delta > 0 ? 'delta-pos' : 'delta-neg';
			return `\t\t<tr>
			<td>${escapeHtml(shift.location)}</td>
			<td class="num">${escapeHtml(fmtProb(shift.previous))}</td>
			<td class="num">${escapeHtml(fmtProb(shift.current))}</td>
			<td class="num ${cls}">${escapeHtml(fmtDelta(shift.delta))}</td>
		</tr>`;
		})
		.join('\n');

	return `<section class="block">
	<h2>Largest probability shifts</h2>
	<p class="muted">Change in ${escapeHtml(windowLabel)} (${escapeHtml(windowDates)}) probability compared to ${escapeHtml(fmtDate(summary.prevDate))} (${escapeHtml(summary.prevDate)}).</p>
	<table>
		<thead>
			<tr><th>Location</th><th class="num">Previous</th><th class="num">Current</th><th class="num">Shift</th></tr>
		</thead>
		<tbody>
${rows}
		</tbody>
	</table>
</section>`;
}

function renderActiveLocationsPreview(rows: ActiveLocationRow[]): string {
	if (rows.length === 0) return '';
	const preview = rows.slice(0, PREVIEW_ROW_LIMIT);
	const truncatedNote =
		rows.length > PREVIEW_ROW_LIMIT
			? `<p class="muted">Showing first ${PREVIEW_ROW_LIMIT} of ${rows.length} active locations. Full table is available in <code>forecast.csv</code>.</p>`
			: `<p class="muted">${rows.length} active ${rows.length === 1 ? 'location' : 'locations'}. Full data table is available in <code>forecast.csv</code>.</p>`;

	const body = preview
		.map((item) => {
			const windowCell = item.windowDates
				? `${escapeHtml(item.windowLabel)} <span class="muted">(${escapeHtml(item.windowDates)})</span>`
				: escapeHtml(item.windowLabel);
			const probCell = item.prob !== null ? escapeHtml(fmtProb(item.prob)) : '—';
			return `\t\t<tr>
			<td>${escapeHtml(item.location)}</td>
			<td>${windowCell}</td>
			<td class="num">${probCell}</td>
		</tr>`;
		})
		.join('\n');

	return `<section class="block">
	<h2>Active locations</h2>
	${truncatedNote}
	<table>
		<thead>
			<tr><th>Location</th><th>Most likely window</th><th class="num">Probability</th></tr>
		</thead>
		<tbody>
${body}
		</tbody>
	</table>
</section>`;
}

export function buildBriefingHtml(
	args: Omit<BriefingPackArgs, 'mapPngBytes'>,
	summary?: BriefingSummary
): string {
	const resolvedSummary = summary ?? buildBriefingSummary(args);
	const exportedAt = args.exportedAt ?? new Date();
	const activeRows = buildActivePreviewRows(args);
	const comparisonPart = resolvedSummary.prevDate
		? ` · Compared to ${escapeHtml(fmtDate(resolvedSummary.prevDate))} (${escapeHtml(resolvedSummary.prevDate)})`
		: '';

	return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${escapeHtml(args.title)}</title>
<style>
	:root {
		color-scheme: light;
		--ink: #14181f;
		--muted: #556070;
		--border: #d8dee6;
		--surface: #f7f9fb;
		--pos: #0f766e;
		--neg: #c23b22;
	}
	* { box-sizing: border-box; }
	body {
		margin: 0;
		padding: 2rem 1.5rem 3rem;
		font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
		color: var(--ink);
		background: #ffffff;
		line-height: 1.5;
	}
	main {
		max-width: 900px;
		margin: 0 auto;
	}
	header {
		border-bottom: 2px solid var(--ink);
		padding-bottom: 1rem;
		margin-bottom: 1.5rem;
	}
	header h1 {
		margin: 0 0 0.25rem;
		font-size: 1.65rem;
		line-height: 1.2;
		letter-spacing: -0.015em;
	}
	.subtitle {
		margin: 0 0 0.4rem;
		font-size: 1rem;
		color: var(--muted);
	}
	.timestamp {
		margin: 0;
		font-size: 0.82rem;
		color: var(--muted);
	}
	.summary-strip {
		display: flex;
		flex-wrap: wrap;
		gap: 0.75rem;
		margin-bottom: 1.5rem;
	}
	.stat-card {
		flex: 1 1 160px;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 6px;
		padding: 0.75rem 1rem;
	}
	.stat-label {
		font-size: 0.78rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--muted);
	}
	.stat-value {
		font-size: 1.35rem;
		font-weight: 600;
		margin-top: 0.15rem;
	}
	.map-figure {
		margin: 0 0 1.75rem;
		border: 1px solid var(--border);
		border-radius: 6px;
		overflow: hidden;
		background: var(--surface);
	}
	.map-figure img {
		display: block;
		width: 100%;
		height: auto;
	}
	.map-figure figcaption {
		padding: 0.6rem 0.9rem;
		font-size: 0.82rem;
		color: var(--muted);
		border-top: 1px solid var(--border);
	}
	.block {
		margin-bottom: 1.75rem;
	}
	h2 {
		font-size: 1.1rem;
		margin: 0 0 0.5rem;
		letter-spacing: -0.01em;
	}
	.muted {
		color: var(--muted);
		font-size: 0.88rem;
		margin-top: 0;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.9rem;
	}
	th, td {
		text-align: left;
		padding: 0.45rem 0.6rem;
		border-bottom: 1px solid var(--border);
	}
	th {
		font-size: 0.78rem;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--muted);
		background: var(--surface);
	}
	.num {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	.delta-pos { color: var(--pos); font-weight: 600; }
	.delta-neg { color: var(--neg); font-weight: 600; }
	code {
		font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
		font-size: 0.85em;
	}
	footer {
		margin-top: 2rem;
		padding-top: 0.9rem;
		border-top: 1px solid var(--border);
		font-size: 0.82rem;
		color: var(--muted);
	}
	@media print {
		body { padding: 0; }
		.map-figure, .stat-card, table { break-inside: avoid; }
		tr { break-inside: avoid; }
	}
</style>
</head>
<body>
<main>
	<header>
		<h1>${escapeHtml(args.title)}</h1>
		<p class="subtitle">${escapeHtml(args.subtitle)}</p>
		<p class="timestamp">Exported ${escapeHtml(formatExportTimestamp(exportedAt))}</p>
	</header>
	${renderSummaryStrip(resolvedSummary, args.data.onset_threshold)}
	<figure class="map-figure">
		<img src="map.png" alt="${escapeHtml(args.title)} map" />
		<figcaption>Forecast map (<code>map.png</code>) and full location data (<code>forecast.csv</code>) sit alongside <code>bulletin.html</code> in this briefing pack.</figcaption>
	</figure>
	${renderWindowDistribution(resolvedSummary)}
	${renderTopShifts(resolvedSummary, args.bins, args.selectedDate, args.selectedBin)}
	${renderActiveLocationsPreview(activeRows)}
	<footer>
		Issue date ${escapeHtml(fmtDate(args.selectedDate))} (${escapeHtml(args.selectedDate)})${comparisonPart} · Resolution: ${escapeHtml(args.resolution)} · Model: ${escapeHtml(formatBlendModelLabel(args.blendModel))}
	</footer>
</main>
</body>
</html>
`;
}

export function buildBriefingMetadata(
	args: Omit<BriefingPackArgs, 'mapPngBytes'>,
	summary?: BriefingSummary
): Record<string, unknown> {
	const resolvedSummary = summary ?? buildBriefingSummary(args);
	const exportedAt = args.exportedAt ?? new Date();
	return {
		area: args.area ?? null,
		title: args.title,
		subtitle: args.subtitle,
		issue_date: args.selectedDate,
		compared_to_issue_date: resolvedSummary.prevDate,
		resolution: args.resolution,
		blend_model: args.blendModel,
		color_mode: args.colorMode,
		selected_window: args.bins.labels[args.selectedBin] ?? null,
		onset_threshold_mm: args.data.onset_threshold,
		total_locations: resolvedSummary.totalLocations,
		active_locations: resolvedSummary.activeLocations,
		passed_locations: resolvedSummary.passedLocations,
		exported_at: exportedAt.toISOString(),
		files: [...PACK_FILES]
	};
}

export function buildBriefingPackZip(args: BriefingPackArgs): Uint8Array {
	const exportedAt = args.exportedAt ?? new Date();
	const normalizedArgs = { ...args, exportedAt };
	const summary = buildBriefingSummary(normalizedArgs);
	const html = buildBriefingHtml(normalizedArgs, summary);
	const csv = buildForecastBriefingCsv({
		data: args.data,
		bins: args.bins,
		selectedDate: args.selectedDate,
		selectedBin: args.selectedBin,
		cellConsensus: args.cellConsensus
	});
	const metadata = buildBriefingMetadata(normalizedArgs, summary);

	return buildZip(
		[
			{ name: 'bulletin.html', data: html },
			{ name: 'map.png', data: args.mapPngBytes },
			{ name: 'forecast.csv', data: csv },
			{ name: 'metadata.json', data: `${JSON.stringify(metadata, null, 2)}\n` }
		],
		exportedAt
	);
}

export function forecastBriefingPackFilename(
	area: string | null | undefined,
	selectedDate: string,
	resolution: BlendForecastResolution
): string {
	const slug = (area ?? '')
		.normalize('NFKD')
		.replace(/[\u0300-\u036f]/g, '')
		.toLowerCase()
		.replace(/[^a-z0-9]+/g, '-')
		.replace(/^-+|-+$/g, '');
	return `${slug || 'onset'}-briefing-pack-${selectedDate}-${resolution}.zip`;
}

export function downloadBriefingPackZip(filename: string, zipBytes: Uint8Array): void {
	const blob = new Blob([new Uint8Array(zipBytes)], { type: 'application/zip' });
	const url = URL.createObjectURL(blob);
	const link = document.createElement('a');
	link.href = url;
	link.download = filename;
	link.click();
	setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
