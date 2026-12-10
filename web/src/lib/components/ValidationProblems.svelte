<script lang="ts">
	let { problems }: { problems: string[] } = $props();
</script>

{#if problems.length === 1}
	<p class="validation-problems">{problems[0]}</p>
{:else if problems.length > 1}
	<ul class="validation-problems">
		{#each problems as problem, index (index)}
			<li>{problem}</li>
		{/each}
	</ul>
{/if}

<style>
	.validation-problems {
		margin: 0;
		color: var(--color-danger, #c33);
		font-size: 0.82rem;
	}

	ul.validation-problems {
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
		padding-left: 1.1rem;
		list-style: disc;
	}
</style>
