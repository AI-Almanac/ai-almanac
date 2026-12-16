// @vitest-environment jsdom
import { expect, it, vi } from 'vitest';
import { watchFullscreen } from '../src/lib/components/metric-map/fullscreen';
import { OBSCURED_BY_LIGHTBOX } from '../src/lib/figure-lightbox';

it('leaves fullscreen when the map is hidden and stops handling Escape', () => {
	const root = document.createElement('div');
	const close = vi.fn();
	const inspector = { selected: false, close: vi.fn() };
	const stop = watchFullscreen(true, root, inspector, close);
	stop?.();
	watchFullscreen(false, root, inspector, close);
	window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
	expect(close).toHaveBeenCalledOnce();
});

it('lets the lightbox and selected cell handle Escape before the map', () => {
	const root = document.createElement('div');
	const close = vi.fn();
	const inspector = { selected: true, close: vi.fn() };
	const stop = watchFullscreen(true, root, inspector, close);
	const escape = () => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
	try {
		root.classList.add(OBSCURED_BY_LIGHTBOX);
		escape();
		expect(inspector.close).not.toHaveBeenCalled();
		root.classList.remove(OBSCURED_BY_LIGHTBOX);
		escape();
		expect(inspector.close).toHaveBeenCalledOnce();
		expect(close).not.toHaveBeenCalled();
		inspector.selected = false;
		escape();
		expect(close).toHaveBeenCalledOnce();
	} finally {
		stop?.();
	}
});
