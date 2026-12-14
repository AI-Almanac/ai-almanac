// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

import { hideOnViewportChange } from '../src/lib/viewport';

describe('hideOnViewportChange', () => {
	it('hides on scroll anywhere and on resize, until stopped', () => {
		const hide = vi.fn();
		const stop = hideOnViewportChange(hide);
		const panel = document.createElement('div');
		document.body.append(panel);

		panel.dispatchEvent(new Event('scroll'));
		window.dispatchEvent(new Event('resize'));
		expect(hide).toHaveBeenCalledTimes(2);

		stop();
		window.dispatchEvent(new Event('scroll'));
		expect(hide).toHaveBeenCalledTimes(2);
		panel.remove();
	});
});
