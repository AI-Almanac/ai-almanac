// @vitest-environment jsdom
import { OBSCURED_BY_LIGHTBOX } from '../src/lib/figure-lightbox';
import { fireEvent, render, screen } from '@testing-library/svelte';
import { expect, it, vi } from 'vitest';
import FigureLightbox from '../src/lib/components/FigureLightbox.svelte';

it('protects a fullscreen map until the figure preview closes', async () => {
	const map = document.createElement('div');
	map.className = 'map-root fullscreen';
	document.body.append(map);
	const original = Object.getOwnPropertyDescriptor(HTMLDialogElement.prototype, 'showModal');
	// jsdom versions without a top layer still deliver the native close event.
	if (!original)
		Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
			configurable: true,
			value(this: HTMLDialogElement) {
				this.open = true;
			}
		});
	try {
		const onclose = vi.fn();
		const view = render(FigureLightbox, { figures: [], index: 0, onclose });
		const dialog = await screen.findByRole('dialog', { name: 'Figure preview' });
		expect(map.classList.contains(OBSCURED_BY_LIGHTBOX)).toBe(true);
		await fireEvent(dialog, new Event('close'));
		expect(onclose).toHaveBeenCalledOnce();
		view.unmount();
		expect(map.classList.contains(OBSCURED_BY_LIGHTBOX)).toBe(false);
		expect(document.body.classList.contains('figure-lightbox-open')).toBe(false);
	} finally {
		map.remove();
		if (!original) Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal');
	}
});
