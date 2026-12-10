<script lang="ts">
	import { onMount } from 'svelte';
	import type { ChatSession, RulesetOption } from '#lib/api/index.js';
	import { account } from '#lib/account.svelte.js';
	import type { ChatSessionState } from '#lib/chat/session.svelte.js';
	import { BETA_NOTICE, transcriptText } from '#lib/chat/column.js';
	import { sessionLabel } from '#lib/chat/format.js';

	interface Props {
		chat: ChatSessionState;
		/** One menu button beside the composer instead of a band above the conversation. */
		folded?: boolean;
		rulesetOptions?: RulesetOption[];
		comparisonMode?: boolean;
		/** The comparison feature flag; off removes the mode toggle entirely. */
		comparisonsEnabled?: boolean;
		compareAvailable?: boolean;
		compareArmIds?: [string, string];
		onToggleComparisonMode?: () => void;
		onCompareArmChange?: (index: 0 | 1, id: string) => void;
	}

	const {
		chat,
		folded = false,
		rulesetOptions = [],
		comparisonMode = false,
		comparisonsEnabled = false,
		compareAvailable = false,
		compareArmIds = ['', ''],
		onToggleComparisonMode,
		onCompareArmChange
	}: Props = $props();

	// Admin-preview rulesets come from the server (it knows the requester is an
	// admin); the view-as-user toggle is client-only, so the filtering that makes
	// the picker match what a user sees has to happen here.
	const visibleOptions = $derived(
		account.viewingAsUser ? rulesetOptions.filter((option) => !option.admin_only) : rulesetOptions
	);
	const canCompare = $derived(compareAvailable && visibleOptions.length >= 2);

	function optionLabel(option: RulesetOption): string {
		return option.admin_only ? `${option.name} (admins only)` : option.name;
	}

	let showSessionList = $state(false);
	let showMenu = $state(false);
	let showBetaNotice = $state(false);
	let menuButton = $state<HTMLButtonElement | null>(null);
	let betaButton = $state<HTMLButtonElement | null>(null);

	/** Escape closes whichever of the folded controls is open and hands focus back to it. */
	function closeFoldedOnEscape(e: KeyboardEvent) {
		if (e.key !== 'Escape' || e.defaultPrevented) return;
		if (showMenu) {
			showMenu = false;
			menuButton?.focus();
		} else if (showBetaNotice) {
			showBetaNotice = false;
			betaButton?.focus();
		} else return;
		e.preventDefault();
		e.stopPropagation();
	}
	let renamingSessionId = $state<string | null>(null);
	let renamingValue = $state('');
	let savingTitle = $state(false);
	let copyState = $state<'idle' | 'copied'>('idle');

	const currentLabel = $derived(
		chat.currentSession ? sessionLabel(chat.currentSession) : 'AI Analysis'
	);
	const renamingCurrent = $derived(
		!!chat.currentSession && renamingSessionId === chat.currentSession.id
	);
	const renamingSession = $derived(
		chat.sessions.find((session) => session.id === renamingSessionId) ?? null
	);

	function handleOutsideClick(e: MouseEvent) {
		if (showSessionList && !(e.target as Element).closest('.session-selector')) {
			showSessionList = false;
		}
		if (showMenu && !(e.target as Element).closest('.header-menu')) {
			showMenu = false;
		}
		if (showBetaNotice && !(e.target as Element).closest('.beta-info')) {
			showBetaNotice = false;
		}
	}

	onMount(() => {
		document.addEventListener('click', handleOutsideClick, true);
		return () => document.removeEventListener('click', handleOutsideClick, true);
	});

	function closeMenus() {
		showSessionList = false;
		showMenu = false;
	}

	function beginRename(session: ChatSession, e?: MouseEvent) {
		e?.stopPropagation();
		renamingSessionId = session.id;
		renamingValue = session.title ?? '';
		showSessionList = false;
	}

	function cancelRename() {
		renamingSessionId = null;
		renamingValue = '';
	}

	async function saveRename() {
		if (!renamingSessionId || savingTitle) return;
		savingTitle = true;
		const renamed = await chat.renameSession(renamingSessionId, renamingValue);
		savingTitle = false;
		if (renamed) cancelRename();
	}

	function handleRenameKeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') {
			e.preventDefault();
			void saveRename();
			return;
		}
		if (e.key === 'Escape') {
			e.preventDefault();
			cancelRename();
		}
	}

	async function selectSession(id: string) {
		await chat.loadSession(id);
		closeMenus();
	}

	async function createSession() {
		await chat.createNewSession();
		closeMenus();
	}

	function handleDelete(id: string, e: MouseEvent) {
		e.stopPropagation();
		void chat.deleteSession(id);
	}

	async function copyChat() {
		if (chat.messages.length === 0) return;
		await navigator.clipboard.writeText(transcriptText(chat.messages));
		copyState = 'copied';
		setTimeout(() => (copyState = 'idle'), 1500);
	}
</script>

{#snippet betaBadge()}
	<span class="beta-badge" title={BETA_NOTICE}>Beta</span>
{/snippet}

{#snippet renameBar(placeholder: string)}
	<div class="session-rename-bar">
		<input
			class="session-rename-input"
			bind:value={renamingValue}
			onkeydown={handleRenameKeydown}
			{placeholder}
			aria-label="Conversation name"
			maxlength="140"
		/>
		<button class="session-action-btn" onclick={() => void saveRename()} disabled={savingTitle}>
			{savingTitle ? 'Saving...' : 'Save'}
		</button>
		<button class="session-action-btn secondary" onclick={cancelRename} disabled={savingTitle}>
			Cancel
		</button>
	</div>
{/snippet}

{#snippet sessionChoices()}
	<button class="session-new-btn" onclick={createSession}> + New Chat </button>
	{#if chat.sessions.length > 0}
		<div class="session-divider"></div>
		{#each chat.sessions as s (s.id)}
			<div class="session-item" class:active={s.id === chat.sessionId}>
				<button class="session-item-btn" onclick={() => selectSession(s.id)}>
					<span class="session-item-title">{sessionLabel(s)}</span>
					<span class="session-item-meta"
						>{s.message_count} msg · {new Date(s.updated_at).toLocaleDateString()}</span
					>
				</button>
				<button class="session-item-rename" title="Rename" onclick={(e) => beginRename(s, e)}
					>Rename</button
				>
				<button class="session-item-delete" title="Delete" onclick={(e) => handleDelete(s.id, e)}
					>&times;</button
				>
			</div>
		{/each}
	{/if}
{/snippet}

{#snippet renameAndCopy()}
	{#if chat.currentSession && !renamingCurrent}
		<button
			class="copy-btn"
			onclick={(e) => beginRename(chat.currentSession!, e)}
			title="Rename chat"
		>
			Rename
		</button>
	{/if}
	<button
		class="copy-btn"
		onclick={copyChat}
		disabled={chat.messages.length === 0}
		title="Copy chat to clipboard"
	>
		{copyState === 'copied' ? '✓ Copied' : 'Copy'}
	</button>
{/snippet}

{#snippet comparisonOptions()}
	<label class="menu-toggle">
		<input type="checkbox" checked={comparisonMode} onchange={onToggleComparisonMode} />
		<span>
			<strong>Comparison mode</strong>
			<small>Rate answers and compare assistant styles side by side.</small>
		</span>
	</label>
	{#if comparisonMode && visibleOptions.length > 0 && chat.currentSession}
		<div class="menu-divider"></div>
		<label class="menu-field">
			<span>Assistant style for this chat</span>
			<select
				value={chat.currentSession.ruleset_id ?? ''}
				onchange={(e) => void chat.setSessionRuleset(e.currentTarget.value || null)}
			>
				<option value="">Default style</option>
				{#each visibleOptions as option (option.id)}
					<option value={option.id}>{optionLabel(option)}</option>
				{/each}
			</select>
		</label>
	{/if}
	{#if comparisonMode && canCompare}
		<div class="menu-divider"></div>
		<span class="menu-heading">A/B compares these two styles</span>
		{#each [0, 1] as const as index (index)}
			<label class="menu-field">
				<span>{index === 0 ? 'A' : 'B'}</span>
				<select
					value={compareArmIds[index]}
					onchange={(e) => onCompareArmChange?.(index, e.currentTarget.value)}
				>
					{#each visibleOptions as option (option.id)}
						<option value={option.id}>{optionLabel(option)}</option>
					{/each}
				</select>
			</label>
		{/each}
		{#if compareArmIds[0] === compareArmIds[1]}
			<span class="menu-warning">Pick two different styles to compare.</span>
		{/if}
	{/if}
{/snippet}

{#if folded}
	<!-- svelte-ignore a11y_no_static_element_interactions -->
	<div class="chat-menu header-menu" onkeydown={closeFoldedOnEscape}>
		<button
			bind:this={menuButton}
			class="copy-btn"
			title="Conversations and chat options"
			aria-label="Conversation menu"
			aria-expanded={showMenu}
			onclick={() => {
				showMenu = !showMenu;
			}}
		>
			⋯
		</button>
		<!-- A tooltip is out of reach of a keyboard or a touch screen, so the badge opens the notice. -->
		<span class="beta-info">
			<button
				bind:this={betaButton}
				type="button"
				class="beta-badge"
				aria-expanded={showBetaNotice}
				aria-controls="assistant-beta-notice"
				aria-label="Beta: about the assistant"
				onclick={() => (showBetaNotice = !showBetaNotice)}
			>
				Beta
			</button>
			{#if showBetaNotice}
				<p id="assistant-beta-notice" class="menu-dropdown upward beta-notice" role="note">
					{BETA_NOTICE}
				</p>
			{/if}
		</span>
		{#if showMenu}
			<div class="menu-dropdown upward">
				{#if renamingSession}
					{@render renameBar(sessionLabel(renamingSession))}
				{:else}
					<div class="menu-current">
						<span class="session-label">{currentLabel}</span>
						{@render renameAndCopy()}
					</div>
				{/if}
				<div class="menu-divider"></div>
				<div class="menu-sessions">{@render sessionChoices()}</div>
				{#if comparisonsEnabled}
					<div class="menu-divider"></div>
					{@render comparisonOptions()}
				{/if}
			</div>
		{/if}
	</div>
{:else}
	<div class="chat-header">
		<span class="ai-badge">✦ AI</span>
		{@render betaBadge()}
		<div class="session-selector">
			{#if chat.currentSession && renamingCurrent}
				{@render renameBar(currentLabel)}
			{:else}
				<button
					class="session-current"
					onclick={() => {
						showSessionList = !showSessionList;
					}}
					title="Switch session"
				>
					<span class="session-label">{currentLabel}</span>
					<span class="session-chevron" class:open={showSessionList}>▾</span>
				</button>
			{/if}

			{#if showSessionList}
				<div class="session-dropdown">{@render sessionChoices()}</div>
			{/if}
		</div>

		<div class="header-actions">
			{@render renameAndCopy()}
			<div class="header-menu">
				<button
					class="copy-btn"
					title="Chat options"
					aria-label="Chat options"
					onclick={() => {
						showMenu = !showMenu;
					}}
				>
					⋯
				</button>
				{#if showMenu}
					<div class="menu-dropdown">
						{#if comparisonsEnabled}
							{@render comparisonOptions()}
						{:else}
							<p class="menu-empty">No chat options are available.</p>
						{/if}
					</div>
				{/if}
			</div>
		</div>
	</div>
{/if}

<style>
	.chat-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-3);
		padding: 0.55rem 0.85rem;
		border-bottom: 1px solid var(--color-border);
		background: linear-gradient(90deg, rgba(212, 147, 63, 0.06) 0%, var(--color-surface) 40%);
		flex-shrink: 0;
		position: relative;
	}

	.ai-badge {
		font-size: var(--text-size-caption);
		font-weight: 700;
		letter-spacing: 0.12em;
		text-transform: uppercase;
		color: var(--color-accent);
		background: var(--color-accent-light);
		border: 1px solid var(--color-accent-border);
		border-radius: 3px;
		padding: 0.15rem 0.4rem;
		flex-shrink: 0;
	}
	.beta-badge {
		font-size: var(--text-size-caption);
		font-weight: 700;
		letter-spacing: 0.12em;
		text-transform: uppercase;
		color: var(--color-status-running);
		background: var(--color-status-running-bg);
		border: 1px solid var(--color-status-running);
		border-radius: 3px;
		padding: 0.15rem 0.4rem;
		flex-shrink: 0;
	}

	.header-actions {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		flex-shrink: 0;
	}

	.copy-btn {
		padding: var(--space-1) 0.6rem;
		background: none;
		border: 1px solid var(--color-border);
		border-radius: 4px;
		font-family: inherit;
		font-size: var(--text-size-caption);
		font-weight: 500;
		color: var(--color-text-muted);
		cursor: pointer;
		transition:
			color 0.12s,
			border-color 0.12s,
			background-color 0.12s;
		white-space: nowrap;
	}
	.copy-btn:not(:disabled):hover {
		color: var(--color-accent);
		border-color: var(--color-accent);
		background: var(--color-accent-light);
	}
	.copy-btn:disabled {
		opacity: 0.35;
		cursor: default;
	}

	.header-menu {
		position: relative;
	}
	button.beta-badge {
		font-family: inherit;
		cursor: pointer;
	}
	.beta-notice {
		margin: 0;
		color: var(--color-text);
		font-size: var(--text-size-label);
		line-height: 1.4;
	}

	.menu-dropdown {
		position: absolute;
		top: calc(100% + var(--space-1));
		right: 0;
		width: 15rem;
		background: var(--color-surface-raised);
		border: 1px solid var(--color-border);
		border-radius: 7px;
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.25);
		z-index: 100;
		padding: 0.6rem;
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
	}

	/* Folded beside the composer at the foot of the column, so the menu opens upward. */
	.chat-menu {
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-1);
		flex-shrink: 0;
	}
	.menu-dropdown.upward {
		top: auto;
		right: auto;
		bottom: calc(100% + var(--space-1));
		left: 0;
		width: min(21rem, 80vw);
		max-height: 60vh;
		overflow-y: auto;
	}
	.menu-current {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		font-size: var(--text-size-label);
		font-weight: 600;
	}
	.menu-sessions {
		display: flex;
		flex-direction: column;
		gap: 0.1rem;
	}

	.menu-toggle {
		display: flex;
		align-items: flex-start;
		gap: var(--space-2);
		cursor: pointer;
	}
	.menu-toggle input {
		margin-top: 0.15rem;
	}
	.menu-toggle span {
		display: flex;
		flex-direction: column;
		gap: 0.15rem;
	}
	.menu-toggle strong {
		font-size: var(--text-size-label);
	}
	.menu-toggle small {
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
		line-height: 1.35;
	}

	.menu-divider {
		height: 1px;
		background: var(--color-border-subtle);
	}

	.menu-heading {
		font-size: var(--text-size-caption);
		font-weight: 600;
		color: var(--color-text-muted);
	}

	.menu-warning {
		font-size: var(--text-size-caption);
		color: var(--color-status-running);
	}

	.menu-empty {
		margin: 0;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
	}

	.menu-field {
		display: flex;
		flex-direction: column;
		gap: 0.3rem;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
	}
	.menu-field select {
		padding: 0.3rem 0.4rem;
		border: 1px solid var(--color-border);
		border-radius: 4px;
		background: var(--color-surface);
		color: var(--color-text);
		font-family: inherit;
		font-size: var(--text-size-caption);
	}

	.session-selector {
		position: relative;
		flex: 1;
		min-width: 0;
	}

	.session-current {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		background: none;
		border: 1px solid var(--color-border);
		border-radius: 5px;
		padding: 0.3rem 0.6rem;
		cursor: pointer;
		color: var(--color-text);
		font-family: inherit;
		font-size: var(--text-size-label);
		font-weight: 600;
		max-width: 100%;
		transition:
			border-color 0.15s,
			background-color 0.15s;
	}
	.session-current:hover {
		border-color: var(--color-accent);
		background: var(--color-accent-light);
	}

	.session-rename-bar {
		display: flex;
		align-items: center;
		gap: 0.45rem;
		width: 100%;
	}

	.session-rename-input {
		flex: 1;
		min-width: 0;
		padding: 0.4rem 0.6rem;
		border: 1px solid var(--color-accent-border);
		border-radius: 5px;
		background: var(--color-surface);
		color: var(--color-text);
		font: inherit;
		font-size: var(--text-size-label);
	}

	.session-rename-input:focus {
		outline: none;
		border-color: var(--color-accent);
	}

	.session-action-btn {
		padding: 0.35rem 0.65rem;
		border: 1px solid var(--color-accent-border);
		border-radius: 5px;
		background: var(--color-accent-light);
		color: var(--color-accent);
		font: inherit;
		font-size: var(--text-size-caption);
		font-weight: 600;
		cursor: pointer;
		transition:
			border-color 0.12s,
			background-color 0.12s,
			color 0.12s;
		white-space: nowrap;
	}

	.session-action-btn.secondary {
		border-color: var(--color-border);
		background: transparent;
		color: var(--color-text-muted);
	}

	.session-action-btn:not(:disabled):hover {
		border-color: var(--color-accent);
		background: var(--color-accent-glow);
	}

	.session-action-btn:disabled {
		opacity: 0.5;
		cursor: default;
	}

	.session-label {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		text-align: left;
		color: var(--color-accent);
	}

	.session-chevron {
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
		transition: transform 0.15s;
		flex-shrink: 0;
	}
	.session-chevron.open {
		transform: rotate(180deg);
	}

	.session-dropdown {
		position: absolute;
		top: calc(100% + var(--space-1));
		left: 0;
		min-width: 15rem;
		max-width: 21.25rem;
		background: var(--color-surface-raised);
		border: 1px solid var(--color-border);
		border-radius: 7px;
		box-shadow: 0 8px 24px rgba(0, 0, 0, 0.25);
		z-index: 100;
		overflow: hidden;
		padding: 0.4rem;
		display: flex;
		flex-direction: column;
		gap: 0.1rem;
	}

	.session-new-btn {
		width: 100%;
		text-align: left;
		padding: 0.45rem 0.65rem;
		background: var(--color-accent);
		color: var(--color-bg);
		border: none;
		border-radius: 5px;
		font-family: inherit;
		font-size: var(--text-size-label);
		font-weight: 600;
		cursor: pointer;
		transition: opacity 0.12s;
	}
	.session-new-btn:hover {
		opacity: 0.85;
	}

	.session-divider {
		height: 1px;
		background: var(--color-border-subtle);
		margin: 0.25rem 0;
	}

	.session-item {
		display: flex;
		align-items: stretch;
		border-radius: 5px;
		overflow: hidden;
		transition: background-color 0.1s;
	}
	.session-item:hover {
		background: var(--color-accent-glow);
	}
	.session-item.active {
		background: var(--color-accent-light);
	}

	.session-item-btn {
		flex: 1;
		text-align: left;
		padding: 0.4rem 0.6rem;
		background: none;
		border: none;
		cursor: pointer;
		display: flex;
		flex-direction: column;
		gap: 0.15rem;
		min-width: 0;
	}

	.session-item-title {
		font-size: var(--text-size-label);
		font-weight: 500;
		color: var(--color-text);
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.session-item.active .session-item-title {
		color: var(--color-accent);
	}

	.session-item-meta {
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
		font-family: var(--font-mono);
	}

	.session-item-delete {
		padding: 0 var(--space-2);
		background: none;
		border: none;
		color: var(--color-text-dim);
		font-size: var(--text-size-body);
		cursor: pointer;
		border-radius: 0 5px 5px 0;
		transition:
			color 0.12s,
			background-color 0.12s;
		flex-shrink: 0;
	}
	.session-item-delete:hover {
		color: var(--color-danger);
		background: var(--color-danger-bg);
	}

	.session-item-rename {
		padding: 0 var(--space-2);
		background: none;
		border: none;
		color: var(--color-text-muted);
		font-size: var(--text-size-caption);
		font-weight: 600;
		cursor: pointer;
		transition:
			color 0.12s,
			background-color 0.12s;
		flex-shrink: 0;
	}

	.session-item-rename:hover {
		color: var(--color-accent);
		background: var(--color-accent-light);
	}
</style>
