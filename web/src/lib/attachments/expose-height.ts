import type { Attachment } from 'svelte/attachments';

/**
 * Keeps a CSS custom property on the element equal to its own height, so
 * descendants can size themselves to it. Unlike a size container, this leaves
 * position: fixed descendants (full screen maps, tooltips) tied to the viewport.
 */
export function exposeHeight(property: `--${string}`): Attachment<HTMLElement> {
	return (node) => {
		const observer = new ResizeObserver(([entry]) => {
			node.style.setProperty(property, `${entry.contentRect.height}px`);
		});
		observer.observe(node);
		return () => observer.disconnect();
	};
}
