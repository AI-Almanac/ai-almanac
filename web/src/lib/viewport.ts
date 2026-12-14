/**
 * Calls `hide` on any scroll (in any scroll container) or resize, for popups
 * placed once in viewport coordinates. Returns the cleanup that stops listening.
 */
export function hideOnViewportChange(hide: () => void): () => void {
	const options = { capture: true, passive: true } as const;
	window.addEventListener('scroll', hide, options);
	window.addEventListener('resize', hide, options);
	return () => {
		window.removeEventListener('scroll', hide, options);
		window.removeEventListener('resize', hide, options);
	};
}
