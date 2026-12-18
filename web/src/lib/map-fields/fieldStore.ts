/**
 * Reads quantized forecast fields from a map store: a Zarr v3 group the server
 * writes per model (`src/ai_almanac/server/services/map_store`). Each variable
 * holds integer codes shaped issue × step × lat × lon; one read returns every
 * step of one issue date, ready to upload to the GPU or to look values up.
 */
import * as zarr from 'zarrita';
import { frameCache } from './frameCache';

export const STORE_FORMAT = 'almanac-fields/1';
const NODATA = 0;
// Room for every issue date of a regional store (onset playback reads them all
// again each pass) and a handful of global frames, which are ~47 MB each.
export const FRAME_CACHE_BYTES = 256 * 1024 * 1024;

export type FieldEncoding = {
	dtype: 'uint8' | 'uint16';
	transform: 'linear' | 'sqrt';
	min: number;
	max: number;
};

export type FieldDescriptor = {
	name: string;
	label: string;
	units: string;
	kind: 'scalar' | 'category';
	encoding: FieldEncoding;
	display: { colormap: string; smooth: boolean };
	step: { unit: 'day' | 'week'; values: number[] };
};

/** Cell centres: column i is at lon0 + i·dlon, row j at lat0 + j·dlat (south to north). */
export type RegularGrid = {
	lon0: number;
	lat0: number;
	dlon: number;
	dlat: number;
	nx: number;
	ny: number;
};

/** One variable's every step for one issue date; codes are step-major, then lat, then lon. */
export type FieldFrames = {
	descriptor: FieldDescriptor;
	grid: RegularGrid;
	codes: Uint8Array | Uint16Array;
	steps: number;
	/** 1 where a cell draws muted instead of showing its value; laid out like `codes`. */
	muted?: Uint8Array;
};

export type FieldStore = {
	/** Issue dates as days since 1970-01-01, oldest first. */
	issueDays: number[];
	grid: RegularGrid;
	descriptors: Map<string, FieldDescriptor>;
	frames(variable: string, issueIndex: number, point?: GridPoint): Promise<FieldFrames>;
};

export type GridPoint = { lon: number; lat: number };

export class MapStoreError extends Error {}

function isNumberList(value: unknown): value is number[] {
	return Array.isArray(value) && value.every((v) => typeof v === 'number');
}

/** A variable's stored descriptor, or MapStoreError when it is not one this page can draw. */
export function parseDescriptor(name: string, attrs: Record<string, unknown>): FieldDescriptor {
	const encoding = attrs.encoding as Partial<FieldEncoding> | undefined;
	const step = attrs.step as Partial<FieldDescriptor['step']> | undefined;
	const display = attrs.display as Partial<FieldDescriptor['display']> | undefined;
	const readable =
		encoding &&
		(encoding.dtype === 'uint8' || encoding.dtype === 'uint16') &&
		(encoding.transform === 'linear' || encoding.transform === 'sqrt') &&
		typeof encoding.min === 'number' &&
		typeof encoding.max === 'number' &&
		step &&
		(step.unit === 'day' || step.unit === 'week') &&
		isNumberList(step.values);
	if (!readable)
		throw new MapStoreError(`The map's ${name} layer is in a form this page cannot draw.`);
	return {
		name,
		label: String(attrs.label ?? name),
		units: String(attrs.units ?? ''),
		kind: attrs.kind === 'category' ? 'category' : 'scalar',
		encoding: encoding as FieldEncoding,
		display: { colormap: String(display?.colormap ?? ''), smooth: display?.smooth !== false },
		step: step as FieldDescriptor['step']
	};
}

export function regularGrid(lats: ArrayLike<number>, lons: ArrayLike<number>): RegularGrid {
	const spacing = (values: ArrayLike<number>) =>
		values.length > 1 ? (values[values.length - 1] - values[0]) / (values.length - 1) : 1;
	return {
		lon0: lons[0],
		lat0: lats[0],
		dlon: spacing(lons),
		dlat: spacing(lats),
		nx: lons.length,
		ny: lats.length
	};
}

/** Whether the columns go once round the globe, so the last column borders the first. */
export function wrapsLongitude({ dlon, nx }: RegularGrid): boolean {
	const step = Math.abs(dlon);
	return Math.abs(nx * step - 360) < step / 2;
}

/** The longitude moved by whole turns onto the copy of the world nearest the grid's
 * middle, so a field drawn on every copy reads the same cells on each. */
function nearGrid(grid: RegularGrid, lon: number): number {
	const middle = grid.lon0 + ((grid.nx - 1) * grid.dlon) / 2;
	return lon - 360 * Math.round((lon - middle) / 360);
}

/** The column whose cell holds a longitude; may fall outside 0..nx-1 on a grid that does not wrap. */
export function columnOf(grid: RegularGrid, lon: number): number {
	const i = Math.round((nearGrid(grid, lon) - grid.lon0) / grid.dlon);
	return wrapsLongitude(grid) ? ((i % grid.nx) + grid.nx) % grid.nx : i;
}

export function rowOf(grid: RegularGrid, lat: number): number {
	return Math.round((lat - grid.lat0) / grid.dlat);
}

export function codeTop(encoding: FieldEncoding): number {
	return encoding.dtype === 'uint8' ? 255 : 65535;
}

/** The physical value a code stands for; null for "no data". */
export function decodeCode(code: number, encoding: FieldEncoding): number | null {
	if (code === NODATA) return null;
	const unit = (code - 1) / (codeTop(encoding) - 1);
	const shaped = encoding.transform === 'sqrt' ? unit * unit : unit;
	return encoding.min + shaped * (encoding.max - encoding.min);
}

/** Index within a single lead, or -1 outside the grid (including a cropped tooltip tile). */
export function cellIndex(grid: RegularGrid, lon: number, lat: number): number {
	const i = columnOf(grid, lon);
	const j = rowOf(grid, lat);
	return i < 0 || j < 0 || i >= grid.nx || j >= grid.ny ? -1 : j * grid.nx + i;
}

/** The value of the cell containing (lon, lat) at a step; null outside the grid or where missing. */
export function valueAt(
	frames: FieldFrames,
	lon: number,
	lat: number,
	step: number
): number | null {
	const { nx, ny } = frames.grid;
	const cell = cellIndex(frames.grid, lon, lat);
	if (cell < 0 || step < 0 || step >= frames.steps) return null;
	return decodeCode(frames.codes[step * nx * ny + cell], frames.descriptor.encoding);
}

/** Whether a step has any value: a rollout too short to fill a lead week leaves it empty. */
export function stepHasData(frames: FieldFrames, step: number): boolean {
	return filledSteps(frames)[step] ?? false;
}

// Asked on every frame of playback; an empty step is a full scan of the grid, so each
// set of frames is scanned once.
const filledStepsOf = new WeakMap<FieldFrames, boolean[]>();

function filledSteps(frames: FieldFrames): boolean[] {
	let filled = filledStepsOf.get(frames);
	if (!filled) {
		const size = frames.grid.nx * frames.grid.ny;
		filled = Array.from({ length: frames.codes.length / size }, (_, step) =>
			frames.codes.subarray(step * size, (step + 1) * size).some((code) => code !== NODATA)
		);
		filledStepsOf.set(frames, filled);
	}
	return filled;
}

type Location = zarr.Location<zarr.FetchStore>;

async function readAxis(root: Location, name: string): Promise<number[]> {
	const chunk = await zarr.get(await zarr.open(root.resolve(name), { kind: 'array' }));
	return Array.from(chunk.data as ArrayLike<number>, Number);
}

/** Open a store and the named variables' descriptors. `init` carries auth headers. */
export async function openFieldStore(
	url: string,
	variables: string[],
	fetch?: (request: Request) => Promise<Response>
): Promise<FieldStore> {
	const root = zarr.root(new zarr.FetchStore(url, { fetch }));
	const group = await zarr.open(root, { kind: 'group' });
	if (group.attrs.format !== STORE_FORMAT) {
		throw new MapStoreError('This map was saved in a format this page cannot read.');
	}
	const [issueDays, lats, lons, groups] = await Promise.all([
		readAxis(root, 'issue'),
		readAxis(root, 'lat'),
		readAxis(root, 'lon'),
		Promise.all(variables.map((name) => zarr.open(root.resolve(name), { kind: 'group' })))
	]);
	const grid = regularGrid(lats, lons);
	const descriptors = new Map(
		variables.map((name, k) => [name, parseDescriptor(name, groups[k].attrs)])
	);
	const cache = frameCache<FieldFrames>(FRAME_CACHE_BYTES, (frames) => frames.codes.byteLength);
	// A tooltip needs one spatial tile across the leads. Keep its last tile without
	// displacing a full issue that the reader may be about to return to.
	const tiles = frameCache<FieldFrames>(1, () => 1);
	const openCodes = (variable: string) =>
		zarr.open(root.resolve(`${variable}/0`), { kind: 'array' });
	const arrays = new Map<string, ReturnType<typeof openCodes>>();

	function codesArray(variable: string): ReturnType<typeof openCodes> {
		let array = arrays.get(variable);
		if (!array) {
			array = openCodes(variable);
			array.catch(() => arrays.delete(variable));
			arrays.set(variable, array);
		}
		return array;
	}

	async function read(
		variable: string,
		issueIndex: number,
		point?: GridPoint
	): Promise<FieldFrames> {
		const descriptor = descriptors.get(variable);
		if (!descriptor) throw new MapStoreError(`This map has no ${variable} layer.`);
		const array = await codesArray(variable);
		const [, , height, width] = array.chunks;
		const key = `${variable}/${issueIndex}`;
		if (!point || (height >= grid.ny && width >= grid.nx)) {
			return cache.get(key, async () => {
				const chunk = await zarr.get(array, [issueIndex, null, null, null]);
				return {
					descriptor,
					grid,
					codes: chunk.data as FieldFrames['codes'],
					steps: chunk.shape[0]
				};
			});
		}
		const cell = cellIndex(grid, point.lon, point.lat);
		if (cell < 0) throw new MapStoreError('This point is outside the forecast.');
		const x = Math.floor((cell % grid.nx) / width) * width;
		const y = Math.floor(cell / grid.nx / height) * height;
		const nx = Math.min(width, grid.nx - x);
		const ny = Math.min(height, grid.ny - y);
		return tiles.get(`${key}/${y}/${x}`, async () => {
			const chunk = await zarr.get(array, [
				issueIndex,
				null,
				zarr.slice(y, y + ny),
				zarr.slice(x, x + nx)
			]);
			return {
				descriptor,
				grid: { ...grid, lon0: lons[x], lat0: lats[y], nx, ny },
				codes: chunk.data as FieldFrames['codes'],
				steps: chunk.shape[0]
			};
		});
	}

	return {
		issueDays,
		grid,
		descriptors,
		frames: read
	};
}
