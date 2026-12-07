<!-- Shows what a forecast overlay would draw, so tests can drive one through props. -->
<script lang="ts">
	import type { RainfallMapSource } from '../../src/lib/api';
	import { ForecastOverlay } from '../../src/lib/components/map-layers/forecastOverlay.svelte';
	import { RAINFALL_OVERLAY, type OverlayLead } from '../../src/lib/components/map-layers/overlays';

	type Props = { sources: RainfallMapSource[]; issueIso: string; lead: OverlayLead };
	let { sources, issueIso, lead }: Props = $props();

	const overlay = new ForecastOverlay(RAINFALL_OVERLAY, () => ({
		sources,
		shown: true,
		issueIso,
		lead
	}));
</script>

<p data-testid="gap">{overlay.gap ?? 'drawn'}</p>
