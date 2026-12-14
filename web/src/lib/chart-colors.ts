/**
 * Shared series colors for uPlot charts.
 *
 * MaeSeriesChart and the blends page's chart each carried their own MODEL_COLORS
 * array with divergent contents, so the same model rendered in different colors
 * depending on which chart you were looking at. Both now import from here.
 *
 * uPlot needs concrete color strings at construction time, so these cannot be
 * CSS custom properties.
 */

/** Assigned to model series in order, cycling if there are more models. */
export const MODEL_COLORS = [
	'#0f766e',
	'#2166ac',
	'#b2182b',
	'#6b5b95',
	'#d06f1a',
	'#2d7d46',
	'#9333ea',
	'#0891b2'
] as const;

/** Climatology / reference series — drawn dashed to read as a baseline. */
export const BASELINE_COLOR = '#8a6f3d';

/** The blended model, drawn heavier than its constituents. */
export const BLEND_COLOR = '#1f2937';

/** The day-level blend, when a job trains one alongside the week-level blend. */
export const DAY_BLEND_COLOR = '#be185d';

/** Axis strokes, gridlines, and other chart chrome. */
export const AXIS_STROKE = '#6a7779';
export const GRID_STROKE = 'rgba(31, 43, 52, 0.1)';

/** A highlighted span behind the curves; mirrors --color-accent-glow, which canvas cannot read. */
export const HIGHLIGHT_FILL = 'rgba(47, 111, 99, 0.08)';

/** No-skill / parity reference lines (BSS = 0, AUC = 0.5). */
export const REFERENCE_STROKE = 'rgba(31, 43, 52, 0.35)';

/** Color for the nth model series, cycling through MODEL_COLORS. */
export function modelColor(index: number): string {
	return MODEL_COLORS[index % MODEL_COLORS.length];
}
