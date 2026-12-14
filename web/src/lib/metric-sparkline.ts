/**
 * Pure SVG geometry and hover-summary builder for inline multi-model row sparklines.
 *
 * Each row in the All Metrics portrait scales to its own [min, max] range across
 * all finite model and reference values so every metric's cross-window trajectory
 * stays readable regardless of unit. Models with zero finite values in a row
 * (e.g. deterministic models on probabilistic rows) are omitted from that row's
 * sparkline.
 */
import { BASELINE_COLOR } from '#lib/chart-colors.js';
import { windowLabel } from '#lib/metric-metadata.js';
import type { PortraitRow } from '#lib/metric-portrait.js';

export const SPARKLINE_WIDTH = 128;
export const SPARKLINE_HEIGHT = 30;
const PAD_X = 10;
const PAD_Y = 5;

export type SparklineModelInput = {
	key: string;
	label: string;
	color: string;
};

export type SparklinePoint = {
	windowIndex: number;
	window: string;
	x: number;
	y: number;
	value: number;
	formatted: string;
	/** No neighbouring window has a value, so no segment passes through this point. */
	isolated: boolean;
};

export type SparklineModelSeries = {
	key: string;
	label: string;
	color: string;
	/** Contiguous SVG path strings (`M x y L ...`), split across null/missing gaps. */
	segments: string[];
	/** All finite points in window order (including isolated single points). */
	points: SparklinePoint[];
};

export type SparklineReferenceSeries = {
	label: string;
	color: string;
	segments: string[];
	points: SparklinePoint[];
};

export type SparklineWindowValue = {
	key: string;
	label: string;
	color: string;
	value: number | null;
	formatted: string;
	isReference?: boolean;
};

export type SparklineWindowSummary = {
	window: string;
	windowIndex: number;
	label: string;
	x: number;
	values: SparklineWindowValue[];
};

export type RowSparkline = {
	width: number;
	height: number;
	windows: string[];
	min: number | null;
	max: number | null;
	/** Y of the zero line when the row's values straddle zero (bias, skill scores); else null. */
	zeroY: number | null;
	models: SparklineModelSeries[];
	reference: SparklineReferenceSeries | null;
	summaries: SparklineWindowSummary[];
	hasData: boolean;
};

function isFiniteNumber(value: number | null | undefined): value is number {
	return typeof value === 'number' && Number.isFinite(value);
}

function roundCoord(value: number): number {
	return Math.round(value * 100) / 100;
}

function xForWindow(index: number, count: number): number {
	if (count <= 1) return roundCoord(SPARKLINE_WIDTH / 2);
	const plotW = SPARKLINE_WIDTH - PAD_X * 2;
	return roundCoord(PAD_X + (index / (count - 1)) * plotW);
}

function markIsolated(pointsByIndex: (SparklinePoint | null)[]): (SparklinePoint | null)[] {
	return pointsByIndex.map((pt, i) =>
		pt ? { ...pt, isolated: !pointsByIndex[i - 1] && !pointsByIndex[i + 1] } : null
	);
}

function buildSegments(pointsByIndex: (SparklinePoint | null)[]): string[] {
	const segments: string[] = [];
	let run: SparklinePoint[] = [];

	const flush = () => {
		if (run.length >= 2) {
			const d = run.map((pt, idx) => `${idx === 0 ? 'M' : 'L'} ${pt.x} ${pt.y}`).join(' ');
			segments.push(d);
		}
		run = [];
	};

	for (const pt of pointsByIndex) {
		if (pt) {
			run.push(pt);
		} else {
			flush();
		}
	}
	flush();
	return segments;
}

export function buildRowSparkline(
	row: PortraitRow,
	windows: string[],
	models: SparklineModelInput[],
	formatValue: (row: PortraitRow, value: number | null) => string,
	referenceLabel = 'Baseline'
): RowSparkline {
	const rawModelValues = models.map((model) =>
		windows.map((window) => {
			const cell = row.cellsByWindow[window]?.find((c) => c.key === model.key);
			return isFiniteNumber(cell?.value) ? cell.value : null;
		})
	);

	const rawReferenceValues = windows.map((window) => {
		const ref = row.referenceByWindow[window];
		return isFiniteNumber(ref) ? ref : null;
	});

	const finiteValues: number[] = [];
	for (const series of rawModelValues) {
		for (const v of series) {
			if (v !== null) finiteValues.push(v);
		}
	}
	for (const v of rawReferenceValues) {
		if (v !== null) finiteValues.push(v);
	}

	const hasData = finiteValues.length > 0 && windows.length > 0;
	const min = hasData ? Math.min(...finiteValues) : null;
	const max = hasData ? Math.max(...finiteValues) : null;

	const plotH = SPARKLINE_HEIGHT - PAD_Y * 2;
	const yForValue = (value: number): number => {
		if (min === null || max === null) return roundCoord(SPARKLINE_HEIGHT / 2);
		const span = max - min;
		if (span === 0) return roundCoord(SPARKLINE_HEIGHT / 2);
		const pad = span * 0.1;
		const lo = min - pad;
		const hi = max + pad;
		const ratio = (value - lo) / (hi - lo);
		return roundCoord(PAD_Y + (1 - ratio) * plotH);
	};

	const modelSeries: SparklineModelSeries[] = [];
	const activeModelEntries: { model: SparklineModelInput; values: (number | null)[] }[] = [];

	models.forEach((model, modelIdx) => {
		const values = rawModelValues[modelIdx];
		if (!values.some((v) => v !== null)) return;

		activeModelEntries.push({ model, values });
		const pointsByIndex = markIsolated(
			values.map((val, windowIndex) => {
				if (val === null) return null;
				return {
					windowIndex,
					window: windows[windowIndex],
					x: xForWindow(windowIndex, windows.length),
					y: yForValue(val),
					value: val,
					formatted: formatValue(row, val),
					isolated: false
				};
			})
		);

		modelSeries.push({
			key: model.key,
			label: model.label,
			color: model.color,
			segments: buildSegments(pointsByIndex),
			points: pointsByIndex.filter((pt): pt is SparklinePoint => pt !== null)
		});
	});

	let reference: SparklineReferenceSeries | null = null;
	if (rawReferenceValues.some((v) => v !== null)) {
		const refPointsByIndex = markIsolated(
			rawReferenceValues.map((val, windowIndex) => {
				if (val === null) return null;
				return {
					windowIndex,
					window: windows[windowIndex],
					x: xForWindow(windowIndex, windows.length),
					y: yForValue(val),
					value: val,
					formatted: formatValue(row, val),
					isolated: false
				};
			})
		);
		reference = {
			label: referenceLabel,
			color: BASELINE_COLOR,
			segments: buildSegments(refPointsByIndex),
			points: refPointsByIndex.filter((pt): pt is SparklinePoint => pt !== null)
		};
	}

	const summaries: SparklineWindowSummary[] = windows.map((window, windowIndex) => {
		const values: SparklineWindowValue[] = activeModelEntries.map(({ model, values: vals }) => {
			const val = vals[windowIndex];
			return {
				key: model.key,
				label: model.label,
				color: model.color,
				value: val,
				formatted: formatValue(row, val)
			};
		});

		if (reference) {
			const refVal = rawReferenceValues[windowIndex];
			values.push({
				key: '__reference__',
				label: referenceLabel,
				color: BASELINE_COLOR,
				value: refVal,
				formatted: formatValue(row, refVal),
				isReference: true
			});
		}

		return {
			window,
			windowIndex,
			label: windowLabel(window),
			x: xForWindow(windowIndex, windows.length),
			values
		};
	});

	return {
		width: SPARKLINE_WIDTH,
		height: SPARKLINE_HEIGHT,
		windows: [...windows],
		min,
		max,
		zeroY: min !== null && max !== null && min < 0 && max > 0 ? yForValue(0) : null,
		models: modelSeries,
		reference,
		summaries,
		hasData
	};
}
