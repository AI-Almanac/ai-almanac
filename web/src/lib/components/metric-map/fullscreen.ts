import { OBSCURED_BY_LIGHTBOX } from '#lib/figure-lightbox.js';

export function watchFullscreen(
	shown: boolean,
	root: HTMLElement | undefined | null,
	inspector: { selected: unknown; close(): void },
	close: () => void
) {
	if (!shown) {
		close();
		return;
	}
	function exitFullscreen(event: KeyboardEvent) {
		if (
			event.key !== 'Escape' ||
			event.defaultPrevented ||
			root?.classList.contains(OBSCURED_BY_LIGHTBOX)
		)
			return;
		if (inspector.selected) inspector.close();
		else close();
	}
	window.addEventListener('keydown', exitFullscreen);
	return () => window.removeEventListener('keydown', exitFullscreen);
}
