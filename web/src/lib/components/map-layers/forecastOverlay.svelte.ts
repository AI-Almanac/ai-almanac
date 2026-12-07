/**
 * The frames an overlay draws on a forecast's map: the chosen model's field for
 * the issue date and onset window on the map. Only the list of models is
 * fetched until an overlay is chosen; then the model's store, then its frames.
 */
import {
	getRainfallMapSources,
	mapStoreFetch,
	mapStoreUrl,
	type RainfallMapSource
} from '$lib/api';
import {
	openFieldStore,
	robustMax,
	type FieldFrames,
	type FieldStore
} from '$lib/map-fields/fieldStore';
import { storeIssueOrder } from '$lib/map-fields/onsetFrames';
import {
	availableOverlays,
	leadFrame,
	sourcesWith,
	type MapOverlay,
	type OverlayLead
} from './overlays';

export type OverlayWanted = {
	jobId: string;
	/** Null draws nothing. */
	overlay: MapOverlay | null;
	issueIso: string | null;
	lead: OverlayLead | null;
};

/** Why a chosen overlay draws nothing. */
export type OverlayGap = 'loading' | 'no-issue' | 'no-lead' | 'failed';

type OpenedStore = { url: string; store: FieldStore };
type LoadedFrames = { url: string; issue: number; variable: string; frames: FieldFrames };

export class ForecastOverlay {
	private allSources = $state.raw<RainfallMapSource[]>([]);
	/** Null picks the first model that has the overlay. */
	model = $state<string | null>(null);
	private opened = $state.raw<OpenedStore | null>(null);
	private loaded = $state.raw<LoadedFrames | null>(null);
	private failedUrl = $state<string | null>(null);

	readonly available = $derived(availableOverlays(this.allSources));
	/** The models that can draw the chosen overlay. */
	readonly sources = $derived.by(() => {
		const { overlay } = this.wanted();
		return overlay ? sourcesWith(overlay, this.allSources) : [];
	});
	readonly source = $derived(
		this.sources.find((s) => s.model_id === this.model) ?? this.sources[0] ?? null
	);
	private readonly store = $derived(
		this.opened && this.opened.url === this.source?.url ? this.opened.store : null
	);
	private readonly storeIssue = $derived.by(() => {
		const { issueIso } = this.wanted();
		return this.store && issueIso ? storeIssueOrder(this.store.issueDays, [issueIso])[0] : -1;
	});
	/** The issue date's frames for the window's variable; never another date's. */
	readonly frames = $derived.by(() => {
		const { lead } = this.wanted();
		const loaded = this.loaded;
		const matches =
			loaded &&
			lead &&
			loaded.url === this.source?.url &&
			loaded.issue === this.storeIssue &&
			loaded.variable === lead.variable;
		return matches ? loaded.frames : null;
	});
	/** The frame for the window on the map, or -1 when there is none to draw. */
	readonly frame = $derived.by(() => {
		const { lead } = this.wanted();
		return this.frames && lead ? leadFrame(this.frames, lead) : -1;
	});
	readonly grid = $derived(this.store?.grid);
	/** Top of the scale: one issue date's values, so its windows compare. */
	readonly scaleMax = $derived(this.frames ? Math.max(robustMax(this.frames) ?? 1, 1) : 1);
	/** Null when the chosen overlay is drawn, or when none is chosen. */
	readonly gap = $derived.by((): OverlayGap | null => {
		const { overlay, lead } = this.wanted();
		if (!overlay) return null;
		if (this.source && this.failedUrl === this.source.url) return 'failed';
		if (!lead) return 'no-lead';
		if (!this.store) return 'loading';
		if (this.storeIssue < 0) return 'no-issue';
		if (!this.frames) return 'loading';
		return this.frame < 0 ? 'no-lead' : null;
	});
	readonly drawn = $derived.by(() => this.wanted().overlay != null && this.gap === null);

	constructor(private readonly wanted: () => OverlayWanted) {
		$effect(() => {
			const { jobId } = this.wanted();
			let current = true;
			getRainfallMapSources(jobId).then(
				(sources) => current && (this.allSources = sources),
				() => current && (this.allSources = [])
			);
			return () => (current = false);
		});

		$effect(() => {
			const source = this.source;
			if (!source || this.opened?.url === source.url) return;
			let current = true;
			openFieldStore(mapStoreUrl(source), source.variables, mapStoreFetch).then(
				(store) => current && (this.opened = { url: source.url, store }),
				() => current && (this.failedUrl = source.url)
			);
			return () => (current = false);
		});

		$effect(() => {
			const { lead } = this.wanted();
			const store = this.store;
			const issue = this.storeIssue;
			const url = this.source?.url;
			if (!store || !url || !lead || issue < 0) return;
			let current = true;
			store.frames(lead.variable, issue).then(
				(frames) => current && (this.loaded = { url, issue, variable: lead.variable, frames }),
				() => current && (this.failedUrl = url)
			);
			return () => (current = false);
		});
	}
}
