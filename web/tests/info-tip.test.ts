// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';

import InfoTip from '../src/lib/components/InfoTip.svelte';

describe('InfoTip', () => {
	it('shows on focus and hides when the page scrolls', async () => {
		render(InfoTip, { props: { text: 'What this measures.' } });
		await fireEvent.focus(screen.getByRole('note', { name: 'What this measures.' }));
		// jsdom keeps a popover hidden until the browser opens it, so query hidden nodes too.
		expect(screen.getByRole('tooltip', { hidden: true }).textContent).toContain(
			'What this measures.'
		);

		await fireEvent.scroll(window);
		expect(screen.queryByRole('tooltip', { hidden: true })).toBeNull();
	});
});
