import { describe, expect, it } from 'vitest';

import { formatDayOfYear } from '../src/lib/doy';

describe('formatDayOfYear', () => {
	it.each([
		{ doy: 1, expected: 'Jan 1' },
		{ doy: 31, expected: 'Jan 31' },
		{ doy: 32, expected: 'Feb 1' },
		{ doy: 59, expected: 'Feb 28' },
		{ doy: 60, expected: 'Mar 1' },
		{ doy: 152, expected: 'Jun 1' },
		{ doy: 155, expected: 'Jun 4' },
		{ doy: 155.4, expected: 'Jun 4' },
		{ doy: 155.6, expected: 'Jun 5' },
		{ doy: 365, expected: 'Dec 31' },
		{ doy: 366, expected: 'Dec 31' }
	])('formats day $doy as $expected (non-leap reference year)', ({ doy, expected }) => {
		expect(formatDayOfYear(doy)).toBe(expected);
	});

	it('returns an em dash for non-finite values', () => {
		expect(formatDayOfYear(Number.NaN)).toBe('—');
		expect(formatDayOfYear(Number.POSITIVE_INFINITY)).toBe('—');
	});
});
