export type PopupPlacement = { left: number; top: number; below: boolean };

const EDGE = 8;
const GAP = 6;
/** Below this distance from the top of the viewport there is no room above. */
const ROOM_ABOVE = 110;

type AnchorRect = Pick<DOMRect, 'left' | 'width' | 'top' | 'bottom'>;

/**
 * Centres a popup of `width` over its anchor, kept inside the viewport, and
 * above it unless the anchor sits too close to the top. `top` is the anchor
 * edge the popup attaches to; a popup placed above translates up by its height.
 */
export function placePopup(
	anchor: AnchorRect,
	width: number,
	viewportWidth: number
): PopupPlacement {
	const centre = anchor.left + anchor.width / 2;
	const left = Math.min(
		Math.max(EDGE, centre - width / 2),
		Math.max(EDGE, viewportWidth - width - EDGE)
	);
	const below = anchor.top < ROOM_ABOVE;
	return { left, top: below ? anchor.bottom + GAP : anchor.top - GAP, below };
}
