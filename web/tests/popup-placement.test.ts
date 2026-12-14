import { describe, expect, it } from 'vitest';

import { placePopup } from '../src/lib/popup-placement';

const anchor = (left: number, top: number) => ({ left, width: 16, top, bottom: top + 16 });

describe('placePopup', () => {
	it('centres a short popup over its anchor', () => {
		const placement = placePopup(anchor(400, 300), 100, 1200);
		expect(placement.left + 100 / 2).toBe(400 + 16 / 2);
		expect(placement).toMatchObject({ top: 294, below: false });
	});

	it('keeps the popup inside the viewport near either edge', () => {
		expect(placePopup(anchor(2, 300), 240, 1200).left).toBe(8);
		expect(placePopup(anchor(1190, 300), 240, 1200).left).toBe(1200 - 240 - 8);
	});

	it('opens below an anchor too close to the top', () => {
		expect(placePopup(anchor(400, 40), 100, 1200)).toMatchObject({ top: 62, below: true });
	});
});
