/**
 * Onset stores hold every lead bin of one issue date per chunk. Playing the issue
 * dates for one bin needs the other axis: one frame per issue date, so the field
 * layer can blend from each forecast into the next.
 */
import type { FieldFrames } from './fieldStore';

const DAY_MS = 86_400_000;

function isoDay(iso: string): number {
	return Math.round(Date.parse(`${iso}T00:00:00Z`) / DAY_MS);
}

/** The store's index for each issue date, in the order given; -1 where it has none. */
export function storeIssueOrder(storeIssueDays: number[], issueDates: string[]): number[] {
	const index = new Map(storeIssueDays.map((day, i) => [day, i]));
	return issueDates.map((iso) => index.get(isoDay(iso)) ?? -1);
}

/** One lead bin from each issue date's frames, stacked so frame i is issue date i. */
export function binAcrossIssues(perIssue: FieldFrames[], bin: number): FieldFrames {
	const [first] = perIssue;
	if (!first) throw new RangeError('There are no issue dates to stack');
	if (bin < 0 || bin >= first.steps) throw new RangeError(`There is no lead bin ${bin}`);
	const cells = first.grid.nx * first.grid.ny;
	const codes = new (first.codes.constructor as Uint8ArrayConstructor)(perIssue.length * cells);
	perIssue.forEach((frames, i) =>
		codes.set(frames.codes.subarray(bin * cells, (bin + 1) * cells), i * cells)
	);
	return { ...first, codes, steps: perIssue.length };
}

export type FrameCell = { frame: number; lat: number; lon: number };

/** The frames with the given cells muted: drawn in one flat colour, not their value. */
export function muteCells(frames: FieldFrames, cells: FrameCell[]): FieldFrames {
	const { lon0, lat0, dlon, dlat, nx, ny } = frames.grid;
	const muted = frames.muted?.slice() ?? new Uint8Array(frames.codes.length);
	for (const { frame, lat, lon } of cells) {
		const x = Math.round((lon - lon0) / dlon);
		const y = Math.round((lat - lat0) / dlat);
		if (x >= 0 && x < nx && y >= 0 && y < ny && frame >= 0 && frame < frames.steps)
			muted[(frame * ny + y) * nx + x] = 1;
	}
	return { ...frames, muted };
}
