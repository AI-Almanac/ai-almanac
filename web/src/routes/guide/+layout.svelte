<script lang="ts">
	import { page } from '$app/stores';
	import { GUIDE_ROOT, guideGroups, isCurrentGuidePage } from '$lib/guide/sections';

	let { children } = $props();
</script>

<div class="guide">
	<nav class="guide-nav" aria-label="User guide">
		<a class="guide-home" class:active={$page.url.pathname === GUIDE_ROOT} href={GUIDE_ROOT}>
			User guide
		</a>
		{#each guideGroups as group (group.title)}
			<div class="group">
				<span class="group-title">{group.title}</span>
				<ul>
					{#each group.pages as guidePage (guidePage.href)}
						<li>
							<a
								href={guidePage.href}
								class:active={isCurrentGuidePage($page.url.pathname, guidePage.href)}
								aria-current={isCurrentGuidePage($page.url.pathname, guidePage.href)
									? 'page'
									: undefined}
							>
								{guidePage.title}
							</a>
						</li>
					{/each}
				</ul>
			</div>
		{/each}
	</nav>
	<div class="guide-content">
		{@render children()}
	</div>
</div>

<style>
	.guide {
		display: flex;
		gap: clamp(1rem, 3vw, 2.5rem);
		width: min(100% - 2rem, 90rem);
		margin: 0 auto;
		padding-top: clamp(1rem, 3vw, 2rem);
	}

	.guide-nav {
		position: sticky;
		top: 1rem;
		display: flex;
		flex: 0 0 13rem;
		flex-direction: column;
		gap: 1.1rem;
		align-self: flex-start;
		font-size: 0.88rem;
	}

	.guide-home {
		color: var(--color-text);
		font-family: var(--font-display);
		font-size: 1.05rem;
		font-weight: 600;
		text-decoration: none;
	}

	.group {
		display: flex;
		flex-direction: column;
		gap: 0.35rem;
	}

	.group-title {
		color: var(--color-text-dim);
		font-size: 0.7rem;
		font-weight: 700;
		letter-spacing: 0.08em;
		text-transform: uppercase;
	}

	ul {
		display: flex;
		flex-direction: column;
		gap: 0.15rem;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.guide-nav a {
		display: block;
		border-left: 0.125rem solid transparent;
		color: var(--color-text-muted);
		padding: 0.2rem 0 0.2rem 0.6rem;
		text-decoration: none;
	}

	.guide-nav a.guide-home {
		padding-left: 0;
		border-left: none;
		color: var(--color-text);
	}

	.guide-nav a:hover {
		color: var(--color-accent);
	}

	.guide-nav a.active {
		border-left-color: var(--color-accent);
		color: var(--color-text);
		font-weight: 600;
	}

	.guide-content {
		flex: 1;
		min-width: 0;
	}

	@media (max-width: 860px) {
		.guide {
			flex-direction: column;
		}

		.guide-nav {
			position: static;
			flex-direction: row;
			flex-wrap: wrap;
			flex-basis: auto;
			gap: 0.6rem 1.5rem;
			border-bottom: 0.0625rem solid var(--color-border);
			padding-bottom: 0.8rem;
		}

		.group ul {
			flex-direction: row;
			flex-wrap: wrap;
			gap: 0.2rem 0.8rem;
		}

		.guide-nav a {
			border-left: none;
			padding-left: 0;
		}
	}
</style>
