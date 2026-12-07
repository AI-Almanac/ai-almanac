/**
 * The frames one overlay draws on a forecast's map: the chosen model's field for
 * the issue date and onset window on the map. Nothing is read until the overlay
 * is shown; then the model's store, then its frames.
 */
import { mapStoreFetch, mapStoreUrl, type RainfallMapSource } from '$lib/api';
import {
	openFieldStore,
	robustMax,
	type FieldFrames,
	type FieldStore
} from '$lib/map-fields/fieldStore';
import { storeIssueOrder } from '$lib/map-fields/onsetFrames';
import { leadFrame, sourcesWith, type MapOverlay, type OverlayLead } from './overlays';

export type OverlayWanted = {
	/** Every model's map store for the forecast; the overlay keeps those that hold it. */
	sources: RainfallMapSource[];
	shown: boolean;
	issueIso: string | null;
	lead: OverlayLead | null;
};

/** Why a shown overlay draws nothing. */
export type OverlayGap = 'loading' | 'no-issue' | 'no-lead' | 'failed';

type OpenedStore = { url: string; store: FieldStore };
type FramesKey = { url: string; issue: number; variable: string };
type LoadedFrames = FramesKey & { frames: FieldFrames };

function sameFrames(a: FramesKey, b: FramesKey): boolean {
	return a.url === b.url && a.issue === b.issue && a.variable === b.variable;
}

export class ForecastOverlay {
	/** Null picks the first model that has the overlay. */
	model = $state<string | null>(null);
	private opened = $state.raw<OpenedStore | null>(null);
	private loaded = $state.raw<LoadedFrames | null>(null);
	/** Each failure is kept for what failed, and cleared when it is tried again. */
	private failedStore = $state<string | null>(null);
	private failedFrames = $state.raw<FramesKey | null>(null);

	/** The models that can draw the overlay. */
	readonly sources = $derived.by(() => sourcesWith(this.overlay, this.wanted().sources));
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
	/** Null when the overlay is drawn, or is not shown. */
	readonly gap = $derived.by((): OverlayGap | null => {
		const { shown, lead } = this.wanted();
		if (!shown) return null;
		const url = this.source?.url;
		if (url && this.failedStore === url) return 'failed';
		if (!lead) return 'no-lead';
		if (!this.store || !url) return 'loading';
		if (this.storeIssue < 0) return 'no-issue';
		const wanted = { url, issue: this.storeIssue, variable: lead.variable };
		if (this.failedFrames && sameFrames(this.failedFrames, wanted)) return 'failed';
		if (!this.frames) return 'loading';
		return this.frame < 0 ? 'no-lead' : null;
	});
	readonly drawn = $derived.by(() => this.wanted().shown && this.gap === null);

	constructor(
		readonly overlay: MapOverlay,
		private readonly wanted: () => OverlayWanted
	) {
		$effect(() => {
			const source = this.source;
			if (!this.wanted().shown || !source || this.opened?.url === source.url) return;
			let current = true;
			this.failedStore = null;
			openFieldStore(mapStoreUrl(source), source.variables, mapStoreFetch).then(
				(store) => current && (this.opened = { url: source.url, store }),
				() => current && (this.failedStore = source.url)
			);
			return () => (current = false);
		});

		$effect(() => {
			const { shown, lead } = this.wanted();
			const store = this.store;
			const issue = this.storeIssue;
			const url = this.source?.url;
			if (!shown || !store || !url || !lead || issue < 0) return;
			const key = { url, issue, variable: lead.variable };
			let current = true;
			this.failedFrames = null;
			store.frames(lead.variable, issue).then(
				(frames) => current && (this.loaded = { ...key, frames }),
				() => current && (this.failedFrames = key)
			);
			return () => (current = false);
		});
	}
}
