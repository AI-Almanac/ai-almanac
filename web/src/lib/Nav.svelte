<script lang="ts">
	import { page } from '$app/state';
	import { account } from '#lib/account.svelte.js';
	import { login } from '#lib/auth.js';
	import FeedbackWidget from '#lib/feedback/FeedbackWidget.svelte';
	import { activeTour } from '#lib/tour.svelte.js';

	let logoFailed = $state(false);
	let navHeight = $state(0);
	let links = $state<HTMLElement>();
	$effect(() => {
		void page.url.pathname;
		void navHeight;
		if (!links || links.scrollWidth <= links.clientWidth) return;
		const active = links.querySelector<HTMLElement>('a.active');
		if (active)
			links.scrollLeft =
				active.offsetLeft - links.offsetLeft - (links.clientWidth - active.offsetWidth) / 2;
	});
	// Inside a workspace the screen belongs to the stage, so the nav takes one row.
	const compact = $derived(page.url.pathname.startsWith('/workspace/'));

	// The nav wraps at narrow widths, so pages that fill the screen below it
	// read its real height instead of guessing.
	$effect(() => {
		document.documentElement.style.setProperty('--nav-height', `${navHeight}px`);
	});
</script>

<nav
	class="site-nav"
	class:benchmark={page.url.pathname === '/benchmarks'}
	class:compact
	bind:offsetHeight={navHeight}
>
	<div class="nav-inner">
		<div class="logo-row">
			<a href="/" class="brand">
				{#if logoFailed}
					<span>Laude</span>
					<span class="brand-mark">AI</span>
					<span>Almanac</span>
				{:else}
					<img
						class="brand-logo"
						src="/laude-ai-almanac-logo.png"
						alt="Laude AI Almanac"
						onerror={() => (logoFailed = true)}
					/>
				{/if}
			</a>
			<a href="https://uchicago.edu" target="_blank" rel="noopener noreferrer">
				<img
					class="uchicago-logo"
					src="/partners/uchicago-wordmark.svg"
					alt="University of Chicago"
				/>
			</a>
		</div>
		<div class="nav-row">
			<div bind:this={links} class="links" aria-label="Primary navigation" data-tour="nav-links">
				<a href="/" class:active={page.url.pathname === '/'}>Home</a>
				<a href="/guide" class:active={page.url.pathname.startsWith('/guide')}>User guide</a>
				<a href="/benchmarks" class:active={page.url.pathname === '/benchmarks'}>Benchmarks</a>
				<a href="/blends" class:active={page.url.pathname === '/blends'}>Blends</a>
				{#if account.canUseWorkspaces}
					<a href="/workspaces" class:active={page.url.pathname.startsWith('/workspace')}>
						Workspaces
					</a>
				{/if}
				{#if account.canUseForecasting}
					<a href="/forecasts" class:active={page.url.pathname === '/forecasts'}>Forecasts</a>
				{/if}
				{#if account.canUseForecasting && account.isAdmin}
					<a href="/forecast-data" class:active={page.url.pathname.startsWith('/forecast-data')}>
						Forecast data
					</a>
				{/if}
				{#if account.canManageData}
					<a href="/data-sources" class:active={page.url.pathname.startsWith('/data-sources')}>
						Data
					</a>
				{/if}
				{#if account.isAdmin}
					<a href="/settings" class:active={page.url.pathname.startsWith('/settings')}>
						Settings
					</a>
				{/if}
				<a href="/user" class:active={page.url.pathname.startsWith('/user')}>Account</a>
			</div>
			<div class="nav-right">
				{#if activeTour.restart}
					<button
						class="help-btn"
						type="button"
						data-tour="help"
						title="Show a tour of this page"
						aria-label="Show a tour of this page"
						onclick={() => activeTour.restart?.()}
					>
						?
					</button>
				{/if}
				<FeedbackWidget />
				{#if account.isAnonymous}
					<button class="signin-btn" onclick={() => login()}>Sign in</button>
				{:else if account.loaded && account.isShared}
					<a
						class="account"
						href="/user"
						title={account.account?.email ?? account.account?.subject ?? ''}
					>
						<span class="account-name">{account.label}</span>
						{#if account.isAdmin}<span class="role-badge">admin</span>{/if}
					</a>
				{/if}
			</div>
		</div>
	</div>
</nav>

<style>
	.site-nav {
		position: sticky;
		top: 0;
		z-index: 50;
		border-bottom: 0.0625rem solid var(--color-border);
		background: var(--color-bg-glass);
		backdrop-filter: blur(1rem);
		-webkit-backdrop-filter: blur(1rem);
	}

	/* A running tour disables the nav anyway, so let it scroll away instead of occluding highlights. */
	:global(body.driver-active) .site-nav {
		position: static;
	}

	.nav-inner {
		width: min(100% - 2rem, 76rem);
		margin: 0 auto;
		padding: 0.75rem 0 0.5rem;
		display: flex;
		flex-direction: column;
		align-items: stretch;
		gap: 0.5rem;
	}

	.logo-row {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 1.5rem;
	}

	/* Links stay centred; the side columns absorb the slack and the right one holds the actions. */
	.nav-row {
		display: grid;
		grid-template-columns: 1fr auto 1fr;
		align-items: center;
		gap: 0.5rem;
	}

	.links {
		grid-column: 2;
		min-width: 0;
		overflow-x: auto;
	}

	.brand,
	.links {
		display: flex;
		align-items: center;
	}

	.brand {
		gap: 0.65rem;
		color: var(--color-text);
		font-weight: 800;
		text-decoration: none;
	}

	.brand-logo {
		display: block;
		width: auto;
		height: 2rem;
	}

	.brand-mark {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 2rem;
		aspect-ratio: 1;
		border-radius: 0.45rem;
		background: var(--color-accent);
		color: white;
		font-weight: 800;
	}

	.links {
		gap: 0.25rem;
	}

	.nav-right {
		grid-column: 3;
		justify-self: end;
		display: flex;
		align-items: center;
		gap: 0.75rem;
	}

	.uchicago-logo {
		display: block;
		width: auto;
		height: 2.5rem;
	}

	.account {
		display: inline-flex;
		align-items: center;
		gap: 0.4rem;
		color: var(--color-text-muted);
		font-size: 0.85rem;
		font-weight: 650;
		text-decoration: none;
		white-space: nowrap;
	}

	.account:hover {
		color: var(--color-text);
	}

	.account-name {
		max-width: 12rem;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.help-btn {
		width: 1.75rem;
		aspect-ratio: 1;
		border: 1px solid var(--color-border);
		border-radius: 50%;
		background: var(--color-surface);
		color: var(--color-text-muted);
		font: inherit;
		font-size: 0.85rem;
		font-weight: 800;
		cursor: pointer;
	}

	.help-btn:hover {
		border-color: var(--color-accent-border);
		color: var(--color-accent);
	}

	.signin-btn {
		padding: 0.35rem 0.8rem;
		border: none;
		border-radius: 0.4rem;
		background: var(--color-accent);
		color: white;
		font: inherit;
		font-size: 0.85rem;
		font-weight: 650;
		cursor: pointer;
	}

	.signin-btn:hover {
		background: var(--color-accent-hover);
	}

	.role-badge {
		padding: 0.1rem 0.4rem;
		border-radius: 0.3rem;
		background: var(--color-accent);
		color: white;
		font-size: 0.7rem;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	.links a {
		color: var(--color-text-muted);
		text-decoration: none;
		white-space: nowrap;
		font-size: 0.92rem;
		font-weight: 650;
		padding: 0.45rem 0.7rem;
		border-radius: 0.4rem;
	}

	.links a:hover,
	.links a.active {
		color: var(--color-text);
		background: var(--color-surface-muted);
	}

	.site-nav.compact {
		background: var(--color-surface);
	}

	/* One row: both logos, smaller, then the links, with the actions at the end. */
	.compact .nav-inner {
		flex-flow: row wrap;
		align-items: center;
		gap: var(--space-1) var(--space-3);
		width: min(100% - 2rem, 120rem);
		padding: var(--space-1) 0;
	}

	.compact .logo-row {
		flex: none;
		flex-wrap: wrap;
		max-width: 100%;
		gap: var(--space-1) var(--space-3);
	}

	.compact .brand-logo {
		height: 1.5rem;
	}

	.compact .uchicago-logo {
		height: 1.75rem;
	}

	.compact .nav-row {
		display: flex;
		flex: 1 1 20rem;
		justify-content: space-between;
		min-width: 0;
	}

	/* Too many links for the row go onto a second line whole; none is squeezed or cut. */
	.compact .links {
		flex: 1 1 auto;
		flex-wrap: wrap;
		gap: 0.125rem;
		overflow-x: visible;
	}

	.compact .nav-right {
		flex: none;
	}

	.compact .links a {
		flex: none;
		padding: var(--space-1) 0.45rem;
		font-size: var(--text-size-label);
		white-space: nowrap;
	}

	@media (max-width: 680px) {
		.nav-row {
			grid-template-columns: 1fr;
		}

		.links,
		.nav-right {
			grid-column: 1;
		}
	}

	@media (max-width: 42.5rem) {
		.compact .links,
		.benchmark .links {
			flex-wrap: nowrap;
			overflow-x: auto;
			min-width: 0;
		}
		.compact .links {
			container-type: inline-size;
			flex: 1 1 0;
			scroll-snap-type: x mandatory;
			overscroll-behavior-x: contain;
			scrollbar-width: thin;
		}
		.compact .links a {
			flex: 0 0 100%;
			padding-inline: 0.125rem;
			scroll-snap-align: start;
			text-align: center;
		}
		@container (min-width: 12rem) {
			.compact .links a {
				flex-basis: calc((100% - 0.125rem) / 2);
			}
		}
		@container (min-width: 17.5rem) {
			.compact .links a {
				flex-basis: calc((100% - 0.25rem) / 3);
			}
		}
		@container (min-width: 30rem) {
			.compact .links a {
				flex-basis: calc((100% - 0.5rem) / 5);
			}
		}
		.benchmark .nav-row {
			display: flex;
			gap: 0.5rem;
			max-width: 100%;
			min-width: 0;
		}
		.benchmark .nav-inner {
			padding-block: var(--space-1);
			gap: var(--space-1);
		}
		.benchmark .links a {
			font-size: var(--text-size-label);
			padding: var(--space-1) 0.45rem;
		}
		.benchmark .brand-logo,
		.benchmark .uchicago-logo {
			height: 1.5rem;
		}
	}
</style>
