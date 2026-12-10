import { describe, expect, it } from 'vitest';

import {
	ColourBandsError,
	bandColour,
	bandRamp,
	bandsTop,
	colourBands
} from '../src/lib/map-fields/colourBands';

const bands = colourBands([5, 10, 25], ['#aaaaaa', '#bbbbbb', '#cccccc']);

describe('colour bands', () => {
	it('colours a value by the class it falls in, whatever else is on the map', () => {
		expect(bandColour(bands, 7)).toBe('#aaaaaa');
		expect(bandColour(bands, 10)).toBe('#bbbbbb');
		expect(bandColour(bands, 24.9)).toBe('#bbbbbb');
	});

	it('gives the open-ended last class everything above its edge', () => {
		expect(bandColour(bands, 25)).toBe('#cccccc');
		expect(bandColour(bands, 900)).toBe('#cccccc');
	});

	it('samples the same classes along the ramp a field layer draws with', () => {
		const ramp = bandRamp(bands);
		const top = bandsTop(bands);
		expect(top).toBeGreaterThan(25);
		expect(ramp(12 / top)).toBe('#bbbbbb');
		expect(ramp(1)).toBe('#cccccc');
	});

	it('refuses classes that do not rise or do not match their colours', () => {
		expect(() => colourBands([5, 5], ['#aaaaaa', '#bbbbbb'])).toThrow(ColourBandsError);
		expect(() => colourBands([5, 10], ['#aaaaaa'])).toThrow(ColourBandsError);
	});
});
