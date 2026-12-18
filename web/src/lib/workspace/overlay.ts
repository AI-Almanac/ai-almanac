import { autoUpdate, computePosition, offset, shift, size } from 'svelte-floating-ui/dom';

/**
 * Keyboard manners for something that opens over the page (a panel over the
 * stage, a popover): focus moves into it, Escape closes it, and focus goes back
 * to whatever opened it.
 */
export type OverlayOptions = {
	onClose: () => void;
	/** What opened it; whatever had focus when it opened, unless said. */
	opener?: HTMLElement | null;
	/** A click anywhere else closes it too. */
	closeOnOutsideClick?: boolean;
};

function focusedElement(): HTMLElement | null {
	return document.activeElement instanceof HTMLElement ? document.activeElement : null;
}

/** Focus went nowhere in particular, so handing it back takes it from nothing. */
function focusIsAdrift(node: HTMLElement): boolean {
	const focused = document.activeElement;
	return !focused || focused === document.body || node.contains(focused);
}

/** Keep a header editor within the viewport as its contents or trigger move. */
export function placePopover(node: HTMLElement, opener: HTMLElement | null) {
	let stop: (() => void) | undefined;
	let revision = 0;
	function destroy() {
		revision++;
		stop?.();
		stop = undefined;
	}

	function update(target: HTMLElement | null) {
		destroy();
		if (!target) return;
		const current = revision;
		const gutter = 12;
		stop = autoUpdate(target, node, () => {
			void computePosition(target, node, {
				strategy: 'fixed',
				placement: 'bottom-start',
				middleware: [
					offset(6),
					shift({ padding: gutter }),
					size({
						padding: gutter,
						apply({ availableHeight }) {
							if (current !== revision) return;
							node.style.maxHeight = `max(0rem, calc(${availableHeight}px - var(--popover-bottom, 0rem)))`;
						}
					})
				]
			}).then(({ x, y }) => {
				if (current !== revision) return;
				node.style.left = `${x}px`;
				node.style.top = `${y}px`;
			});
		});
	}
	update(opener);
	return { update, destroy };
}

export function overlay(node: HTMLElement, options: OverlayOptions) {
	const opener = options.opener ?? focusedElement();
	if (!node.hasAttribute('tabindex')) node.tabIndex = -1;
	node.focus();

	function closeOnEscape(event: KeyboardEvent) {
		if (event.key !== 'Escape' || event.defaultPrevented) return;
		event.preventDefault();
		event.stopPropagation();
		options.onClose();
	}

	function closeFromOutside(event: MouseEvent) {
		const target = event.target as Node;
		if (!node.contains(target) && !opener?.contains(target)) options.onClose();
	}

	node.addEventListener('keydown', closeOnEscape);
	if (options.closeOnOutsideClick) document.addEventListener('click', closeFromOutside, true);

	return {
		destroy() {
			node.removeEventListener('keydown', closeOnEscape);
			document.removeEventListener('click', closeFromOutside, true);
			if (opener?.isConnected && focusIsAdrift(node)) opener.focus();
		}
	};
}
