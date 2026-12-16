// @vitest-environment jsdom
import { render } from '@testing-library/svelte';
import type uPlot from 'uplot';
import { describe, expect, it, vi } from 'vitest';

const plots = vi.hoisted(() => [] as FakePlot[]);

type FakePlot = {
	opts: { hooks: { drawClear?: ((plot: unknown) => void)[] }; series: uPlot.Series[] };
	data: uPlot.AlignedData;
	redraw: ReturnType<typeof vi.fn>;
};

vi.mock('uplot', () => ({
	default: class {
		opts: FakePlot['opts'];
		data: uPlot.AlignedData;
		redraw = vi.fn();
		destroy = vi.fn();
		setSize = vi.fn();
		over = document.createElement('div');
		constructor(opts: FakePlot['opts'], data: uPlot.AlignedData) {
			this.opts = opts;
			this.data = data;
			plots.push(this);
		}
	}
}));
vi.mock('uplot/dist/uPlot.min.css', () => ({}));

import SkillCurveChart from '../src/lib/components/SkillCurveChart.svelte';

globalThis.ResizeObserver ??= class {
	observe() {}
	disconnect() {}
	unobserve() {}
} as unknown as typeof ResizeObserver;

const LEADS = [
	{ label: '1-5', day: 3 },
	{ label: '16-20', day: 18 }
];
const SERIES = [{ key: 'm', label: 'AIFS ENS', color: '#0f766e', values: [0.2, 0.1] }];

function drawClear(span: { from: number; to: number } | null) {
	const plot = plots.at(-1)!;
	const ctx = { save: vi.fn(), restore: vi.fn(), fillRect: vi.fn(), fillStyle: '' };
	const fakePlot = {
		ctx,
		bbox: { left: 0, top: 0, width: 600, height: 200 },
		valToPos: (value: number) => value * 10
	};
	plot.opts.hooks.drawClear?.forEach((hook) => hook(fakePlot));
	return { ctx, span };
}

it('passes null scores, disabled gap spanning and enabled markers to uPlot', () => {
	const values = [null, 0.78, null, 0.72, 0.88];
	render(SkillCurveChart, {
		props: {
			title: 'Area Under ROC Curve',
			leads: ['Week 1', 'Week 2', 'Week 3', 'Week 4', 'Later'].map((label, day) => ({
				label,
				day
			})),
			series: [{ ...SERIES[0], values }],
			spanGaps: false,
			caption: ''
		}
	});

	const plot = plots.at(-1)!;
	expect(plot.data[1]).toEqual(values);
	expect(plot.opts.series[1]).toMatchObject({
		show: true,
		spanGaps: false,
		points: { show: true }
	});
});

describe('SkillCurveChart highlight', () => {
	it('shades the selected lead span and repaints when it changes', async () => {
		const view = render(SkillCurveChart, {
			props: {
				title: 'Brier Skill Score by lead time',
				leads: LEADS,
				series: SERIES,
				caption: '',
				highlightSpan: { from: 1, to: 15 }
			}
		});
		const { ctx } = drawClear({ from: 1, to: 15 });
		// Half a day past each end: 0.5 → 15.5 lead days at 10px per day.
		expect(ctx.fillRect).toHaveBeenCalledWith(5, 0, 150, 200);

		const plot = plots.at(-1)!;
		plot.redraw.mockClear();
		await view.rerender({ highlightSpan: { from: 16, to: 30 } });
		// The test harness swaps every prop at once, so it also rebuilds the chart;
		// the repaint on the existing chart is what a real parent relies on.
		expect(plot.redraw).toHaveBeenCalledWith(false, false);
	});

	it('draws nothing without a span', () => {
		render(SkillCurveChart, {
			props: { title: 'AUC', leads: LEADS, series: SERIES, caption: '' }
		});
		expect(drawClear(null).ctx.fillRect).not.toHaveBeenCalled();
	});
});
