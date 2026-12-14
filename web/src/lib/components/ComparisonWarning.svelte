<script lang="ts">
	import type { OnsetComparison } from '#lib/benchmark-comparison.js';
	let { comparison }: { comparison: OnsetComparison } = $props();
</script>

<div class="warning">
	<span role="alert">
		Runs in this comparison used different onset definitions — scores are not directly comparable.
	</span>
	<details>
		<summary>Compare onset definitions</summary>
		{#each comparison.details as detail (detail)}<p>{detail}</p>{/each}
	</details>
</div>

<style>
	.warning {
		background: rgba(217, 119, 6, 0.1);
		color: #92400e;
		font-size: 0.8rem;
		padding: 0.55rem 0.75rem;
		border-radius: 0.5rem;
		overflow-wrap: anywhere;
	}
	summary {
		cursor: pointer;
		font-weight: 600;
	}
	p {
		margin: 0.4rem 0;
	}
</style>
