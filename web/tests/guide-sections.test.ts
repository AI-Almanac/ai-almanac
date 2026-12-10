import { describe, expect, it } from 'vitest';
import { guidePathForAlmanac, isCurrentGuidePage } from '../src/lib/guide/sections';

describe('guidePathForAlmanac', () => {
	it('sends old almanac addresses to the same page in the user guide', () => {
		expect(guidePathForAlmanac('')).toBe('/guide');
		expect(guidePathForAlmanac('models')).toBe('/guide/models');
		expect(guidePathForAlmanac('datasets/era5/')).toBe('/guide/datasets/era5');
	});
});

describe('isCurrentGuidePage', () => {
	it('marks a section current on its own pages, not on look-alike paths', () => {
		expect(isCurrentGuidePage('/guide/models', '/guide/models')).toBe(true);
		expect(isCurrentGuidePage('/guide/models/graphcast/', '/guide/models')).toBe(true);
		expect(isCurrentGuidePage('/guide/models-extra', '/guide/models')).toBe(false);
	});
});
