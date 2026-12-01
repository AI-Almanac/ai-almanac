import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';

import CellInspector from '../src/lib/components/CellInspector.svelte';
import { WEEKLY_BINS } from '../src/lib/onset';

// Two forecasts place onset on Jun 2; the three after it ring Week 1, the way a
// blend does once the rains are under way. Those three count as issued after onset.
const ISSUE_DATES = [
	'2025-05-01',
	'2025-05-15',
	'2025-05-29',
	'2025-06-12',
	'2025-06-26',
	'2025-07-10'
];
const PROBS = [
	[0, 0, 0, 0, 1],
	[0, 0, 1, 0, 0],
	[1, 0, 0, 0, 0],
	[1, 0, 0, 0, 0],
	[1, 0, 0, 0, 0],
	[1, 0, 0, 0, 0]
];

function renderInspector(
	selectedDate: string,
	overrides?: { issueDates?: string[]; probs?: number[][] }
) {
	return render(CellInspector, {
		point: { lat: 9, lon: 38, probs: overrides?.probs ?? PROBS },
		bins: WEEKLY_BINS,
		issueDates: overrides?.issueDates ?? ISSUE_DATES,
		onsetName: 'Rainy season onset',
		selectedDate,
		soonestColor: 'yellow',
		onClose: () => {}
	});
}

describe('CellInspector', () => {
	it.each([
		{ case: 'notes', date: '2025-07-10', noticeShown: true },
		{ case: 'does not note', date: '2025-05-15', noticeShown: false }
	])(
		'$case that a forecast issued after onset does not describe a new onset',
		({ date, noticeShown }) => {
			renderInspector(date);
			const summary = screen.getByRole('region', { name: 'Selected forecast' });
			expect(within(summary).queryByText(/new onset/i) !== null).toBe(noticeShown);
		}
	);

	it('folds forecasts issued after onset until asked to show them', async () => {
		renderInspector('2025-05-15');
		expect(
			screen.getByText(/3 forecasts issued after onset likely began \(Jun 12 – Jul 10\)/)
		).toBeTruthy();
		expect(screen.queryByText('Jun 12')).toBeNull();

		await fireEvent.click(screen.getByRole('button', { name: 'Show' }));

		expect(screen.getByText('Jun 12')).toBeTruthy();
		expect(screen.getByText('Jul 10')).toBeTruthy();
	});

	it('shows the calendar-matched shift vs previous issue date (Week 1 vs prior Week 2)', () => {
		// 7 days apart: Week 1 of May 8 (May 9–May 15) matches Week 2 of May 1 (May 9–May 15).
		renderInspector('2025-05-08', {
			issueDates: ['2025-05-01', '2025-05-08'],
			probs: [
				[0.1, 0.25, 0.3, 0.2, 0.15],
				[0.6, 0.15, 0.1, 0.1, 0.05]
			]
		});
		const summary = screen.getByRole('region', { name: 'Selected forecast' });
		const shift = summary.querySelector('.summary-shift');
		expect(shift).not.toBeNull();
		expect(shift?.textContent).toContain('Shift vs May 1:');
		expect(shift?.textContent).toContain('+35%');
		expect(shift?.textContent).toContain('(25% → 60%)');
		expect(shift?.querySelector('.shift-delta')?.classList.contains('positive')).toBe(true);
	});

	it('notes when the peak window newly entered the 4-week horizon', () => {
		// May 1 horizon ends May 29; Week 4 of May 15 (Jun 6–Jun 12) was beyond it.
		renderInspector('2025-05-15', {
			issueDates: ['2025-05-01', '2025-05-15'],
			probs: [
				[0, 0, 0, 0, 1],
				[0.05, 0.05, 0.1, 0.7, 0.1]
			]
		});
		const summary = screen.getByRole('region', { name: 'Selected forecast' });
		expect(within(summary).getByText('New to 4-week horizon since May 1')).toBeTruthy();
	});

	it('omits the shift line on the earliest issue date', () => {
		renderInspector('2025-05-01');
		const summary = screen.getByRole('region', { name: 'Selected forecast' });
		expect(summary.querySelector('.summary-shift')).toBeNull();
		expect(within(summary).queryByText(/Shift vs|New to 4-week horizon/i)).toBeNull();
	});
});
