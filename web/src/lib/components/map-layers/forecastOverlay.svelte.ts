/**
 * The frames one overlay draws on a forecast's map: the chosen model's field for
 * the issue date and onset window on the map. Nothing is read until the overlay
 * is shown; then the model's store, then its frames, then the date playback is
 * moving towards and the dates either side, so stepping through dates never waits
 * on the network.
 */
import { mapStoreFetch, mapStoreUrl, type RainfallMapSource } from '#lib/api/index.js';
import {
	cellIndex,
	openFieldStore,
	wrapsLongitude,
	type FieldFrames,
	type FieldStore,
	type GridPoint
} from '#lib/map-fields/fieldStore.js';
import { frameCache } from '#lib/map-fields/frameCache.js';
import { storeIssueOrder } from '#lib/map-fields/onsetFrames.js';
import { dayToIso } from '#lib/onset.js';
import { leadFrame, sourcesWith, type MapOverlay, type OverlayLead } from './overlays';

// Dates either side of the shown one read ahead, enough to stay ahead of playback.
const PREFETCH_RADIUS = 3;

/** What the map wants drawn. The models come apart from it, since the map takes its issue dates from them. */
export type OverlayWanted = {
	shown: boolean;
	issueIso: string | null;
	/** The date playback is moving towards, when it is moving. */
	nextIssueIso: string | null;
	lead: OverlayLead | null;
};

/** Why a shown overlay draws nothing. */
export type OverlayGap = 'loading' | 'no-issue' | 'no-lead' | 'failed';

type OpenedStore = { url: string; store: FieldStore };
/** One model's variable: the field whose issue dates are read. */
type FieldKey = { url: string; variable: string };
/** Every issue date of one field read so far, by store index. */
type ReadDates = { field: string; byIssue: ReadonlyMap<number, FieldFrames> };

const fieldName = (key: FieldKey) => `${key.url}|${key.variable}`;

/** A full comparison supersedes any pending tooltip tile for this model and issue. */
function comparisonModel(
	source: RainfallMapSource,
	read: (point?: GridPoint) => Promise<FieldFrames | null>
) {
	let frames = $state.raw<FieldFrames | null>();
	let sample = $state.raw<{ point: GridPoint; tile: FieldFrames | null }>();
	let request = 0;
	let started = false;

	function readingAt({ lon, lat }: GridPoint) {
		if (frames !== undefined || !sample) return frames;
		const { point, tile } = sample;
		if (!tile) return point.lon === lon && point.lat === lat ? null : undefined;
		return cellIndex(tile.grid, lon, lat) >= 0 ? tile : undefined;
	}

	return {
		source,
		get frames() {
			return frames;
		},
		readingAt,
		async load(point?: GridPoint) {
			if (started) return;
			// Returning to the current tile also supersedes a pending read elsewhere.
			const current = ++request;
			if (point && readingAt(point)) return;
			started = !point;
			const result = await read(point).catch(() => null);
			if (current !== request) return;
			if (point) sample = { point, tile: result };
			else {
				sample = undefined;
				frames = result;
			}
		}
	};
}

/** Issue indices to read after `issue`: the date playback moves to, then the nearest first. */
export function prefetchOrder(
	issue: number,
	count: number,
	next = -1,
	radius = PREFETCH_RADIUS
): number[] {
	const order = next >= 0 && next !== issue ? [next] : [];
	for (let d = 1; d <= radius; d++) {
		if (issue + d < count && issue + d !== next) order.push(issue + d);
		if (issue - d >= 0 && issue - d !== next) order.push(issue - d);
	}
	return order;
}

/**
 * The read date nearest `issue`, no further than the read-ahead reaches: drawn in
 * its place while `issue` itself loads, so stepping a date never blanks the map.
 */
export function nearestRead(
	byIssue: ReadonlyMap<number, FieldFrames>,
	issue: number,
	radius = PREFETCH_RADIUS
): FieldFrames | null {
	let best: number | null = null;
	for (const read of byIssue.keys()) {
		const distance = Math.abs(read - issue);
		if (distance > radius) continue;
		if (best === null || distance < Math.abs(best - issue)) best = read;
	}
	return best === null ? null : byIssue.get(best)!;
}

export class ForecastOverlay {
	/** Null picks the first model that has the overlay. */
	model = $state<string | null>(null);
	private opened = $state.raw<OpenedStore | null>(null);
	private read = $state.raw<ReadDates | null>(null);
	/** Each failure is kept for what failed, and cleared when it is tried again. */
	private failedStore = $state<string | null>(null);
	private failedDate = $state<string | null>(null);

	/** The models that can draw the overlay. */
	readonly sources = $derived.by(() => sourcesWith(this.overlay, this.allSources()));
	readonly source = $derived(
		this.sources.find((s) => s.model_id === this.model) ?? this.sources[0] ?? null
	);
	private readonly store = $derived(
		this.opened && this.opened.url === this.source?.url ? this.opened.store : null
	);
	private readonly shown = $derived.by(() => this.wanted().shown);
	private readonly variable = $derived.by(() => this.wanted().lead?.variable);
	private readonly field = $derived.by((): FieldKey | null => {
		const variable = this.variable;
		const url = this.source?.url;
		return url && variable ? { url, variable } : null;
	});
	private readonly issueIso = $derived.by(() => this.wanted().issueIso);
	private readonly storeIssue = $derived.by(() => this.issueIndex(this.issueIso));
	private readonly nextStoreIssue = $derived.by(() => this.issueIndex(this.wanted().nextIssueIso));
	private readonly readDates = $derived.by(() => {
		const field = this.field;
		const read = this.read;
		return field && read?.field === fieldName(field) ? read.byIssue : null;
	});
	/** The shown date's frames; never another date's, so readings can be trusted. */
	readonly frames = $derived(this.readDates?.get(this.storeIssue) ?? null);
	/** The next date's frames while playback moves towards it; never another date's. */
	readonly nextFrames = $derived(this.readDates?.get(this.nextStoreIssue) ?? null);
	/** The frame for the window on the map, or -1 when there is none to draw. */
	readonly frame = $derived(this.frameOf(this.frames));
	/** A nearby date drawn in place of the shown one while it loads; only ever drawn, never read out. */
	readonly standIn = $derived.by(() => {
		const dates = this.readDates;
		if (this.gap !== 'loading' || this.storeIssue < 0 || !dates) return null;
		const frames = nearestRead(dates, this.storeIssue);
		const frame = this.frameOf(frames);
		return frames && frame >= 0 ? { frames, frame } : null;
	});
	// While another model's store opens, the last one's grid and dates stand, so a map
	// that takes its timeline and shape from them does not flicker.
	readonly grid = $derived(this.opened?.store.grid);
	/** The issue dates of the model last opened, oldest first; none until one is. */
	readonly issueDates = $derived(this.opened?.store.issueDays.map(dayToIso) ?? []);
	/** Null when the overlay is drawn, or is not shown. */
	readonly gap = $derived.by((): OverlayGap | null => {
		const { shown, lead } = this.wanted();
		if (!shown) return null;
		const url = this.source?.url;
		if (url && this.failedStore === url) return 'failed';
		if (!lead) return 'no-lead';
		if (!this.store || !this.field) return 'loading';
		if (this.storeIssue < 0) return 'no-issue';
		if (this.failedDate === this.dateName(this.field, this.storeIssue)) return 'failed';
		if (!this.frames) return 'loading';
		return this.frame < 0 ? 'no-lead' : null;
	});
	readonly drawn = $derived.by(() => this.wanted().shown && this.gap === null);

	private readonly comparisons = $derived.by(() => {
		const iso = this.issueIso;
		const variable = this.variable;
		if (!iso || !variable) return [];
		return this.sources
			.filter((source) => source !== this.source)
			.map((source) =>
				comparisonModel(source, (point) => this.framesFor(source, iso, variable, point))
			);
	});

	// A short or missing lead in one model must not gate the other models' series.
	readonly series = $derived.by(() => {
		if (!this.shown || !this.source || !this.variable) return [];
		const first = this.frames ?? (this.gap === 'loading' ? undefined : null);
		return [
			{ source: this.source, frames: first },
			...this.comparisons.map(({ source, frames }) => ({ source, frames }))
		];
	});

	modelReadings(point?: GridPoint) {
		const { lead } = this.wanted();
		return this.series.map((model, i) => {
			const frames = point && i > 0 ? this.comparisons[i - 1].readingAt(point) : model.frames;
			return { source: model.source, frames, frame: frames && lead ? leadFrame(frames, lead) : -1 };
		});
	}
	readonly readings = $derived(this.modelReadings());

	loadComparisons(point?: GridPoint) {
		if (this.shown) this.comparisons.forEach((model) => void model.load(point));
	}

	// A scheduled issue has its own store. Keep only a small working set, since
	// each open store has its own cache of decoded frames.
	private readonly stores = frameCache<FieldStore>(3, () => 1);

	private open(source: RainfallMapSource) {
		return this.stores.get(source.url, () =>
			openFieldStore(mapStoreUrl(source), source.variables, mapStoreFetch)
		);
	}

	private async framesFor(
		source: RainfallMapSource,
		iso: string,
		variable: string,
		point?: GridPoint
	) {
		const store = await this.open(source);
		const index = storeIssueOrder(store.issueDays, [iso])[0];
		if (index < 0) return null;
		if (point && (!this.active() || cellIndex(store.grid, point.lon, point.lat) < 0)) return null;
		return point && wrapsLongitude(store.grid)
			? store.frames(variable, index, point)
			: store.frames(variable, index);
	}

	/** Daily values at the selected issue are independent of the visible layer and window. */
	dailyModels(iso: string): {
		source: RainfallMapSource;
		readonly frames: FieldFrames | null | undefined;
		load(): void;
	}[] {
		const variable = this.overlay.variables.day;
		return this.allSources()
			.filter((source) => source.variables.includes(variable))
			.map((source) => comparisonModel(source, () => this.framesFor(source, iso, variable)));
	}

	async prefetch(sources: RainfallMapSource[], iso: string, variable: string) {
		const available = sourcesWith(this.overlay, sources);
		const source = available.find((s) => s.model_id === this.model) ?? available[0];
		if (source && this.active()) await this.framesFor(source, iso, variable);
	}

	constructor(
		readonly overlay: MapOverlay,
		/** Every model's map store for the forecast; the overlay keeps those that hold it. */
		private readonly allSources: () => RainfallMapSource[],
		private readonly wanted: () => OverlayWanted,
		private readonly active: () => boolean = () => true
	) {
		$effect(() => {
			if (!this.active()) return;
			const source = this.source;
			if (!this.shown || !source || this.opened?.url === source.url) return;
			let current = true;
			this.failedStore = null;
			this.open(source).then(
				(store) => current && (this.opened = { url: source.url, store }),
				() => current && (this.failedStore = source.url)
			);
			return () => (current = false);
		});

		$effect(() => {
			if (!this.active()) return;
			const store = this.store;
			const field = this.field;
			const issue = this.storeIssue;
			const next = this.nextStoreIssue;
			if (!this.shown || !store || !field || issue < 0) return;
			let current = true;
			this.failedDate = null;
			this.readDate(store, field, issue)
				.catch(() => current && (this.failedDate = this.dateName(field, issue)))
				.finally(() => current && this.readAhead(store, field, issue, next));
			return () => (current = false);
		});
	}

	/** Read the dates around the shown one once it is in, so they never slow its first draw. */
	private readAhead(store: FieldStore, field: FieldKey, issue: number, next: number): void {
		// A global daily issue can be tens of MB. Only prefetch a known playback target.
		const radius = wrapsLongitude(store.grid) ? 0 : PREFETCH_RADIUS;
		for (const near of prefetchOrder(issue, store.issueDays.length, next, radius)) {
			this.readDate(store, field, near).catch(() => undefined);
		}
	}

	private frameOf(frames: FieldFrames | null): number {
		const { lead } = this.wanted();
		return frames && lead ? leadFrame(frames, lead) : -1;
	}

	/** Read one date into `read`; a read for a field no longer shown is dropped. */
	private async readDate(store: FieldStore, field: FieldKey, issue: number): Promise<void> {
		const frames = await store.frames(field.variable, issue);
		const name = fieldName(field);
		const kept = this.read?.field === name ? this.read.byIssue : new Map();
		if (fieldName(this.field ?? field) !== name) return;
		const byIssue = new Map(kept).set(issue, frames);
		this.read = { field: name, byIssue: this.withinReach(byIssue) };
	}

	/** Only the dates the shown one can use, so long playback does not keep every date it passed. */
	private withinReach(byIssue: Map<number, FieldFrames>): Map<number, FieldFrames> {
		const shown = this.storeIssue;
		const next = this.nextStoreIssue;
		const near = (issue: number) => Math.abs(issue - shown) <= PREFETCH_RADIUS || issue === next;
		return new Map([...byIssue].filter(([issue]) => near(issue)));
	}

	private dateName(field: FieldKey, issue: number): string {
		return `${fieldName(field)}#${issue}`;
	}

	private issueIndex(iso: string | null): number {
		return this.store && iso ? storeIssueOrder(this.store.issueDays, [iso])[0] : -1;
	}
}
