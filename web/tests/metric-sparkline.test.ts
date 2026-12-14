import { describe, expect, it } from 'vitest';

import type { PortraitRow } from '../src/lib/metric-portrait';
import { buildRowSparkline, SPARKLINE_HEIGHT, SPARKLINE_WIDTH } from '../src/lib/metric-sparkline';

const MODELS = [
	{ key: 'm1', label: 'AIFS ENS', color: '#0f766e' },
	{ key: 'm2', label: 'GenCast', color: '#2166ac' }
];

function makeRow(
	valuesByWindow: Record<string, (number | null)[]>,
	referenceByWindow: Record<string, number | null> = {},
	models = MODELS
): PortraitRow {
	const cellsByWindow: PortraitRow['cellsByWindow'] = {};
	for (const [window, values] of Object.entries(valuesByWindow)) {
		cellsByWindow[window] = models.map((m, idx) => ({
			key: m.key,
			model: m.label,
			window,
			value: values[idx] ?? null,
			skill: null,
			rank: null,
			isBest: false,
			worseThanReference: false
		}));
	}
	return {
		metric: 'brier_skill_score',
		label: 'Brier Skill Score',
		group: 'probabilistic',
		unit: 'dimensionless',
		lowerIsBetter: false,
		cellsByWindow,
		referenceByWindow,
		referenceLabel: null,
		description: null,
		disagreeingWindows: [],
		disagrees: false
	};
}

const fmt = (_row: PortraitRow, val: number | null) => (val == null ? '—' : val.toFixed(2));

describe('buildRowSparkline', () => {
	it('computes [min, max] across all finite model and reference values and generates SVG segments', () => {
		const row = makeRow({ '1-15': [0.4, 0.2], '16-30': [0.1, 0.05] }, { '1-15': 0, '16-30': 0 });
		const spark = buildRowSparkline(row, ['1-15', '16-30'], MODELS, fmt, 'Traditional Climatology');

		expect(spark.hasData).toBe(true);
		expect(spark.width).toBe(SPARKLINE_WIDTH);
		expect(spark.height).toBe(SPARKLINE_HEIGHT);
		expect(spark.min).toBe(0);
		expect(spark.max).toBe(0.4);
		expect(spark.models).toHaveLength(2);
		expect(spark.models[0].segments).toHaveLength(1);
		expect(spark.models[0].segments[0]).toMatch(/^M [\d.]+ [\d.]+ L [\d.]+ [\d.]+$/);
		expect(spark.models[0].points).toHaveLength(2);
		// Higher value has a smaller SVG y coordinate (closer to top)
		expect(spark.models[0].points[0].y).toBeLessThan(spark.models[0].points[1].y);

		expect(spark.reference).not.toBeNull();
		expect(spark.reference!.segments).toHaveLength(1);
		expect(spark.reference!.label).toBe('Traditional Climatology');

		expect(spark.summaries).toHaveLength(2);
		expect(spark.summaries[0].label).toBe('Days 1–15');
		expect(spark.summaries[0].values).toEqual([
			{ key: 'm1', label: 'AIFS ENS', color: '#0f766e', value: 0.4, formatted: '0.40' },
			{ key: 'm2', label: 'GenCast', color: '#2166ac', value: 0.2, formatted: '0.20' },
			{
				key: '__reference__',
				label: 'Traditional Climatology',
				color: '#8a6f3d',
				value: 0,
				formatted: '0.00',
				isReference: true
			}
		]);
	});

	it('centers flat lines vertically when min equals max', () => {
		const row = makeRow({ '1-15': [0.5], '16-30': [0.5] }, { '1-15': 0.5, '16-30': 0.5 }, [
			MODELS[0]
		]);
		const spark = buildRowSparkline(row, ['1-15', '16-30'], [MODELS[0]], fmt);

		expect(spark.min).toBe(0.5);
		expect(spark.max).toBe(0.5);
		expect(spark.models[0].points[0].y).toBe(SPARKLINE_HEIGHT / 2);
		expect(spark.models[0].points[1].y).toBe(SPARKLINE_HEIGHT / 2);
		expect(spark.reference!.points[0].y).toBe(SPARKLINE_HEIGHT / 2);
	});

	it('omits models with zero finite values so deterministic models do not appear in probabilistic sparklines', () => {
		const row = makeRow({ '1-15': [0.3, null], '16-30': [0.15, null] }, { '1-15': 0, '16-30': 0 });
		const spark = buildRowSparkline(row, ['1-15', '16-30'], MODELS, fmt);

		expect(spark.models.map((m) => m.key)).toEqual(['m1']);
		expect(spark.summaries[0].values.map((v) => v.key)).toEqual(['m1', '__reference__']);
	});

	it('splits segments cleanly on null gaps while keeping isolated points', () => {
		const windows = ['1-5', '6-10', '11-15', '16-20', '21-25'];
		const row = makeRow(
			{
				'1-5': [0.8],
				'6-10': [0.6],
				'11-15': [null],
				'16-20': [0.4],
				'21-25': [0.2]
			},
			{},
			[MODELS[0]]
		);
		const spark = buildRowSparkline(row, windows, [MODELS[0]], fmt);

		expect(spark.models[0].segments).toHaveLength(2);
		expect(spark.models[0].points).toHaveLength(4);
		expect(spark.reference).toBeNull();
		expect(spark.summaries[2].values[0].formatted).toBe('—');
		expect(spark.models[0].points.every((pt) => !pt.isolated)).toBe(true);
	});

	it('marks points with no neighbouring value as isolated so they can still be drawn', () => {
		const windows = ['1-15', '16-30', '31-45', '46-60'];
		const row = makeRow({ '1-15': [0.4], '16-30': [null], '31-45': [0.2], '46-60': [null] }, {}, [
			MODELS[0]
		]);
		const spark = buildRowSparkline(row, windows, [MODELS[0]], fmt);

		expect(spark.models[0].segments).toEqual([]);
		expect(spark.models[0].points.map((pt) => pt.isolated)).toEqual([true, true]);
	});

	it('handles a single isolated point surrounded by nulls without creating a broken path segment', () => {
		const row = makeRow({ '1-5': [null], '6-10': [0.42], '11-15': [null] }, {}, [MODELS[0]]);
		const spark = buildRowSparkline(row, ['1-5', '6-10', '11-15'], [MODELS[0]], fmt);

		expect(spark.models[0].segments).toEqual([]);
		expect(spark.models[0].points).toHaveLength(1);
		expect(spark.models[0].points[0].window).toBe('6-10');
	});

	it('draws a zero line only when the row crosses zero', () => {
		const crossing = makeRow({ '1-15': [0.2, 0.1], '16-30': [-0.1, -0.2] });
		const spark = buildRowSparkline(crossing, ['1-15', '16-30'], MODELS, fmt);
		expect(spark.zeroY).not.toBeNull();
		expect(spark.zeroY!).toBeGreaterThan(spark.models[0].points[0].y);
		expect(spark.zeroY!).toBeLessThan(spark.models[0].points[1].y);

		const positive = makeRow({ '1-15': [0.4, 0.2], '16-30': [0.3, 0.1] });
		expect(buildRowSparkline(positive, ['1-15', '16-30'], MODELS, fmt).zeroY).toBeNull();
	});

	it('returns hasData=false when no finite values exist', () => {
		const row = makeRow({ '1-15': [null, null], '16-30': [null, null] }, {});
		const spark = buildRowSparkline(row, ['1-15', '16-30'], MODELS, fmt);

		expect(spark.hasData).toBe(false);
		expect(spark.min).toBeNull();
		expect(spark.max).toBeNull();
		expect(spark.models).toEqual([]);
		expect(spark.reference).toBeNull();
	});
});
