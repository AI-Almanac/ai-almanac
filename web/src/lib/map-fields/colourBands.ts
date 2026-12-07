/**
 * A field coloured in fixed classes: each colour covers the values from its edge
 * up to the next, and the last class has no upper edge. The classes never move
 * between dates or windows, so one colour always means one amount, and small
 * differences inside a class draw as one colour instead of as texture.
 */

export type ColourBands = {
	/** Lower edge of each class, ascending; values below the first draw faded. */
	edges: readonly number[];
	colours: readonly string[];
};

export class ColourBandsError extends Error {}

export function colourBands(edges: readonly number[], colours: readonly string[]): ColourBands {
	if (edges.length === 0 || edges.length !== colours.length)
		throw new ColourBandsError('Each colour class needs exactly one lower edge');
	if (edges.some((edge, i) => i > 0 && edge <= edges[i - 1]))
		throw new ColourBandsError('Colour class edges must rise');
	return { edges, colours };
}

/**
 * The top of the colour ramp: one class width past the last edge, so the open-ended
 * last class still gets a span of the ramp of its own.
 */
export function bandsTop(bands: ColourBands): number {
	const { edges } = bands;
	const last = edges[edges.length - 1];
	const width = edges.length > 1 ? last - edges[edges.length - 2] : last;
	return last + width;
}

/** The colour a value draws in; below the first edge it takes the first class. */
export function bandColour(bands: ColourBands, value: number): string {
	let k = 0;
	while (k + 1 < bands.edges.length && value >= bands.edges[k + 1]) k++;
	return bands.colours[k];
}

/** The ramp a field layer samples, from 0 at t = 0 to `bandsTop` at t = 1. */
export function bandRamp(bands: ColourBands): (t: number) => string {
	const top = bandsTop(bands);
	return (t) => bandColour(bands, t * top);
}
