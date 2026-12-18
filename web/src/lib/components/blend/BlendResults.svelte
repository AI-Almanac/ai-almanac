<script lang="ts">
	import { getBlendSummary } from '#lib/api/index.js';
	import { dayMonth } from '#lib/format/dates.js';
	import BlendSkillPanel from './BlendSkillPanel.svelte';
	import type { AreaExportContext } from '#lib/components/metric-map/exportTitle.js';
	import type { MapInitialView } from '#lib/components/metric-map/initialView.js';
	import { parsePooledSummary, type SkillRow } from './blend-summary';

	interface Props {
		jobId: string;
		/** The pooled summary is published a few seconds after the blend completes. */
		summaryReady: boolean;
		/** Changes when the blend's results grow, so the summary and map reload. */
		revision?: string;
		/** How the skill map opens; left out, as it always has. */
		mapView?: MapInitialView;
		/** Offers "Export map" on the skill map, naming the areas the blend was limited to. */
		mapExport?: AreaExportContext;
	}

	let { jobId, summaryReady, revision = '', mapView, mapExport }: Props = $props();

	let skill = $state<SkillRow[]>([]);
	let calendar = $state<Awaited<ReturnType<typeof getBlendSummary>>['calendar']>();

	// The CSV is read by the backend, never fetched from the bucket by the browser.
	$effect(() => {
		if (!summaryReady) {
			skill = [];
			return;
		}
		void revision;
		const id = jobId;
		let cancelled = false;
		getBlendSummary(id)
			.then((summary) => {
				if (cancelled) return;
				calendar = summary.calendar;
				skill = parsePooledSummary(summary.csv);
			})
			.catch(() => {
				if (!cancelled) skill = [];
			});
		return () => {
			cancelled = true;
		};
	});
</script>

{#if skill.length > 0}
	<div class="skill">
		<h2>Forecast skill</h2>
		{#if calendar}
			<p class="muted">
				Issue dates {dayMonth(calendar.first_issue)} to {dayMonth(calendar.last_issue)} · Earliest onset
				{dayMonth(calendar.earliest_onset)}
				{#if !calendar.member_onset}
					· This earlier run used June 2 as a separate cutoff for individual models.
				{/if}
			</p>
		{/if}
		<BlendSkillPanel series={skill} {jobId} {revision} {mapView} {mapExport} />
	</div>
{/if}
