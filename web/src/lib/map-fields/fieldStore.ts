/**
 * Reads quantized forecast fields from a map store: a Zarr v3 group the server
 * writes per model (`src/ai_almanac/server/services/map_store`). Each variable
 * holds integer codes shaped issue × step × lat × lon; one read returns every
 * step of one issue date, ready to upload to the GPU or to look values up.
 */
import * as zarr from 'zarrita';

export const STORE_FORMAT = 'almanac-fields/1';
const NODATA = 0;
// At least every issue date of every variable, so a pass over all issue dates
// (onset playback) never evicts the frames it is about to read again.
const MIN_CACHED_FRAMES = 24;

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
	frames(variable: string, issueIndex: number): Promise<FieldFrames>;
};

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

/** The value of the cell containing (lon, lat) at a step; null outside the grid or where missing. */
export function valueAt(
	frames: FieldFrames,
	lon: number,
	lat: number,
	step: number
): number | null {
	const { lon0, lat0, dlon, dlat, nx, ny } = frames.grid;
	const i = Math.round((lon - lon0) / dlon);
	const j = Math.round((lat - lat0) / dlat);
	if (i < 0 || j < 0 || i >= nx || j >= ny || step < 0 || step >= frames.steps) return null;
	return decodeCode(frames.codes[step * nx * ny + j * nx + i], frames.descriptor.encoding);
}

/** Whether a step has any value (a short rollout leaves its last lead days empty). */
export function stepHasData(frames: FieldFrames, step: number): boolean {
	const size = frames.grid.nx * frames.grid.ny;
	return frames.codes.subarray(step * size, (step + 1) * size).some((code) => code !== NODATA);
}

/**
 * The value below which `quantile` of every step's cells lie: a colour scale's top
 * that a few extreme cells cannot stretch. Null when there is no data at all.
 */
export function robustMax(frames: FieldFrames, quantile = 0.98): number | null {
	const counts = new Map<number, number>();
	let total = 0;
	for (const code of frames.codes) {
		if (code === NODATA) continue;
		counts.set(code, (counts.get(code) ?? 0) + 1);
		total++;
	}
	if (total === 0) return null;
	let seen = 0;
	for (const code of [...counts.keys()].sort((a, b) => a - b)) {
		seen += counts.get(code)!;
		if (seen >= quantile * total) return decodeCode(code, frames.descriptor.encoding);
	}
	return null;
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
	const cache = new Map<string, Promise<FieldFrames>>();
	const cachedFrames = Math.max(MIN_CACHED_FRAMES, issueDays.length * variables.length);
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

	async function read(variable: string, issueIndex: number): Promise<FieldFrames> {
		const descriptor = descriptors.get(variable);
		if (!descriptor) throw new MapStoreError(`This map has no ${variable} layer.`);
		const chunk = await zarr.get(await codesArray(variable), [issueIndex, null, null, null]);
		return {
			descriptor,
			grid,
			codes: chunk.data as Uint8Array | Uint16Array,
			steps: chunk.shape[0]
		};
	}

	return {
		issueDays,
		grid,
		descriptors,
		frames(variable, issueIndex) {
			const key = `${variable}/${issueIndex}`;
			let pending = cache.get(key);
			if (!pending) {
				pending = read(variable, issueIndex);
				pending.catch(() => cache.delete(key));
				cache.set(key, pending);
				if (cache.size > cachedFrames) cache.delete(cache.keys().next().value!);
			}
			return pending;
		}
	};
}
