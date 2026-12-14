<script lang="ts">
	import { continueComparison } from '#lib/api/index.js';
	import { renderMarkdown } from '#lib/chat/markdown.js';
	import type { ComparisonState } from '#lib/chat/compare.svelte.js';

	interface Props {
		comparison: ComparisonState;
		onClose: () => void;
		/** Labeled mode (admin playground): arms are named up front, so the
		 * blind framing and post-vote reveal don't apply. */
		labeled?: boolean;
	}

	const { comparison, onClose, labeled = false }: Props = $props();

	let voteNote = $state('');
	let voting = $state(false);
	let followUpText = $state('');

	const canVote = $derived(
		!comparison.running && comparison.rounds.length > 0 && !comparison.voted
	);

	async function vote(winnerSessionId: string | null) {
		if (voting) return;
		voting = true;
		await comparison.vote(winnerSessionId, voteNote.trim() || undefined);
		voting = false;
	}

	function sendFollowUp() {
		const text = followUpText.trim();
		const id = comparison.comparisonId;
		if (!text || !id || comparison.running) return;
		followUpText = '';
		void comparison.followUp(text, continueComparison(id, text));
	}

	function handleKeydown(e: KeyboardEvent) {
		if (e.key === 'Enter' && !e.shiftKey) {
			e.preventDefault();
			sendFollowUp();
		}
	}
</script>

<div class="compare-view">
	<p class="compare-hint">
		{#if labeled}
			Two rulesets answering side by side. Keep the conversation going: follow-ups reach both.
			Neither side can run anything, and one vote covers the whole exchange.
		{:else}
			Two assistant styles answering side by side — you won't see which is which until you vote.
			Keep the conversation going: follow-ups reach both. Neither side can run anything, and one
			vote covers the whole exchange.
		{/if}
	</p>

	{#if comparison.error}
		<p class="compare-error">{comparison.error}</p>
	{/if}

	{#if comparison.arms.length}
		<div class="board" style="--arms: {comparison.arms.length}">
			{#each comparison.rounds as round, r (r)}
				<p class="round-message">{round.message}</p>
				{#each round.answers as answer, a (a)}
					<!-- Each answer carries its own label, directly under the message it
					     answers: a heading row at the top of the board drifts away from
					     the answers as the conversation grows, and disappears entirely
					     once the cells stack. -->
					{@const cellArm = comparison.arms[a]}
					<article class="cell">
						<h4 class="cell-arm">
							{cellArm?.label ?? `Answer ${a + 1}`}
							{#if cellArm && !labeled && comparison.voted && comparison.revealedName(cellArm.sessionId)}
								<span class="reveal">was {comparison.revealedName(cellArm.sessionId)}</span>
							{/if}
						</h4>
						{#if answer.cautions.length}
							<ul class="cautions">
								{#each answer.cautions as caution (caution)}
									<li>{caution}</li>
								{/each}
							</ul>
						{/if}
						{#if answer.tools.length}
							<p class="tools">
								Looked at data: {answer.tools.length} tool call{answer.tools.length === 1
									? ''
									: 's'}
							</p>
						{/if}
						{#if answer.text}
							<!-- Same renderer (and DOMPurify sanitising) the chat transcript
							     uses: answers arrive as markdown, tables and all. -->
							<div class="answer prose">{@html renderMarkdown(answer.text)}</div>
						{:else if comparison.running && r === comparison.rounds.length - 1}
							<p class="answer waiting">…</p>
						{/if}
						{#if answer.error}<p class="compare-error">{answer.error}</p>{/if}
						<!-- The pick sits under the answer it picks, not in a bar at the
						     bottom of the view where "A" and "B" are just letters. -->
						{#if canVote && cellArm && r === comparison.rounds.length - 1}
							<button class="pick" onclick={() => void vote(cellArm.sessionId)} disabled={voting}>
								{cellArm.label} is better
							</button>
						{/if}
					</article>
				{/each}
			{/each}
		</div>
	{/if}

	{#if !comparison.voted && comparison.comparisonId}
		<div class="follow-up-row">
			<textarea
				bind:value={followUpText}
				onkeydown={handleKeydown}
				placeholder="Ask a follow-up — it goes to both…"
				rows={1}
				disabled={comparison.running}></textarea>
			<button onclick={sendFollowUp} disabled={comparison.running || !followUpText.trim()}>
				{comparison.running ? '…' : 'Send to both'}
			</button>
		</div>
	{/if}

	{#if canVote}
		<div class="vote-row">
			<input
				bind:value={voteNote}
				placeholder="Why did you pick that one? (optional)"
				maxlength="2000"
			/>
			<button onclick={() => void vote(null)} disabled={voting}>Both about equal</button>
		</div>
	{/if}

	<div class="compare-actions">
		{#if comparison.voted}
			<span class="thanks">Thanks — your vote covers the whole conversation.</span>
		{/if}
		{#if !comparison.running}
			<button class="close-btn" onclick={onClose}>
				{labeled ? 'Discard comparison' : 'Back to chat'}
			</button>
		{/if}
	</div>
</div>

<style>
	.compare-view {
		display: flex;
		flex-direction: column;
		gap: 0.6rem;
		padding: var(--space-3);
		overflow-y: auto;
		flex: 1;
		min-height: 0;
		/* The panel is user-resizable, so the board reacts to its own width
		   rather than the viewport's. */
		container-type: inline-size;
	}
	.compare-hint {
		margin: 0;
		font-size: var(--text-size-label);
		color: var(--color-text-muted);
		line-height: 1.45;
	}
	.compare-error {
		margin: 0;
		padding: var(--space-2) 0.65rem;
		border-radius: 0.4rem;
		font-size: var(--text-size-label);
		color: var(--color-status-failed);
		background: var(--color-status-failed-bg);
		border: 1px solid var(--color-status-failed);
	}
	.board {
		display: grid;
		/* One track per arm, each an equal share of the panel. Not auto-fit: with
		   room for three 19rem tracks it made three, and two answers then filled
		   two of them and left the rest of the panel empty. */
		grid-template-columns: repeat(var(--arms), minmax(0, 1fr));
		gap: 0.6rem;
	}

	.round-message {
		grid-column: 1 / -1;
		margin: 0;
		padding: 0.45rem 0.6rem;
		border-radius: 0.4rem;
		background: var(--color-accent-light);
		border: 1px solid var(--color-accent-border);
		font-size: var(--text-size-label);
	}
	/* Every round after the first opens a new exchange; the gap says so. */
	.round-message:not(:first-child) {
		margin-top: 0.5rem;
	}
	.cell {
		min-width: 0;
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
		border: 1px solid var(--color-border);
		border-radius: 0.4rem;
		padding: 0.6rem;
		background: var(--color-surface);
	}
	.reveal {
		font-weight: 400;
		font-size: var(--text-size-caption);
		color: var(--color-accent);
	}
	.cautions {
		margin: 0;
		padding-left: 1.1rem;
		font-size: var(--text-size-caption);
		color: var(--color-status-running);
	}
	.tools {
		margin: 0;
		font-size: var(--text-size-caption);
		color: var(--color-text-muted);
	}
	.answer {
		margin: 0;
		font-size: var(--text-size-label);
		line-height: 1.55;
		min-width: 0;
	}
	.answer.waiting {
		color: var(--color-text-muted);
	}

	/* Markdown prose. Answers are compared on how they explain themselves, so a
	   table has to read as a table here as much as in the transcript. */
	.prose :global(p) {
		margin: 0 0 0.6rem;
	}
	.prose :global(p:last-child) {
		margin-bottom: 0;
	}
	/* Tailwind's preflight strips list markers, and these answers lean on
	   bullets to separate findings from caveats. */
	.prose :global(ul) {
		margin: 0 0 0.6rem;
		padding-left: 1.1rem;
		list-style: disc outside;
	}
	.prose :global(ol) {
		margin: 0 0 0.6rem;
		padding-left: 1.1rem;
		list-style: decimal outside;
	}
	.prose :global(li) {
		margin-bottom: 0.2rem;
	}
	.prose :global(h1),
	.prose :global(h2),
	.prose :global(h3),
	.prose :global(h4) {
		margin: 0.7rem 0 0.35rem;
		font-size: var(--text-size-body);
	}
	.prose :global(code) {
		padding: 0.05rem var(--space-1);
		border-radius: 0.2rem;
		background: var(--color-surface-muted, var(--color-surface));
		font-family: var(--font-mono, ui-monospace, monospace);
		font-size: 0.92em;
	}
	.prose :global(pre) {
		margin: 0 0 0.6rem;
		padding: var(--space-2);
		overflow-x: auto;
		border-radius: 0.3rem;
		background: var(--color-surface-muted, var(--color-surface));
	}
	.prose :global(pre code) {
		padding: 0;
		background: none;
	}
	/* Tables are common in these answers and are what overflowed before. */
	.prose :global(table) {
		display: block;
		width: 100%;
		overflow-x: auto;
		border-collapse: collapse;
		margin: 0 0 0.6rem;
		font-size: var(--text-size-caption);
	}
	.prose :global(th),
	.prose :global(td) {
		padding: 0.2rem 0.45rem 0.2rem 0;
		text-align: left;
		white-space: nowrap;
		border-bottom: 1px solid var(--color-border);
	}
	.prose :global(blockquote) {
		margin: 0 0 0.6rem;
		padding-left: 0.6rem;
		border-left: 2px solid var(--color-border);
		color: var(--color-text-muted);
	}

	.cell-arm {
		margin: 0 0 0.1rem;
		display: flex;
		align-items: baseline;
		gap: 0.4rem;
		flex-wrap: wrap;
		font-size: var(--text-size-caption);
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--color-text-muted);
	}
	.pick {
		/* Both cells in a row stretch to the same height, so auto margin puts the
		   two picks on one line however unequal the answers are. */
		margin-top: auto;
		align-self: flex-start;
		padding: 0.35rem 0.7rem;
		border-radius: 0.35rem;
		border: 1px solid var(--color-accent-border);
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-size: var(--text-size-label);
		font-weight: 600;
		cursor: pointer;
	}
	.pick:hover:not(:disabled) {
		background: var(--color-accent-soft);
	}
	.pick:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}
	.vote-row {
		display: flex;
		gap: var(--space-2);
		align-items: center;
	}
	.vote-row input {
		flex: 1 1 12rem;
		min-width: 0;
		padding: 0.4rem var(--space-2);
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-surface);
		font-size: var(--text-size-label);
		font-family: inherit;
	}
	.vote-row button {
		padding: 0.4rem 0.8rem;
		border-radius: 0.35rem;
		border: 1px solid var(--color-border);
		background: var(--color-surface);
		font-size: var(--text-size-label);
		cursor: pointer;
		white-space: nowrap;
	}
	.vote-row button:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}
	.follow-up-row {
		display: flex;
		gap: var(--space-2);
	}
	.follow-up-row textarea {
		flex: 1;
		min-width: 0;
		resize: none;
		padding: 0.45rem 0.6rem;
		border: 1px solid var(--color-border);
		border-radius: 0.35rem;
		background: var(--color-surface);
		font-size: var(--text-size-label);
		font-family: inherit;
		line-height: 1.4;
	}
	.follow-up-row button {
		padding: 0.4rem 0.8rem;
		border-radius: 0.35rem;
		border: 1px solid var(--color-accent-border);
		background: var(--color-accent-light);
		color: var(--color-accent);
		font-size: var(--text-size-label);
		font-weight: 600;
		cursor: pointer;
		white-space: nowrap;
		align-self: flex-end;
	}
	.follow-up-row button:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}
	.compare-actions {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-2);
		align-items: center;
	}
	.compare-actions button {
		padding: 0.4rem 0.8rem;
		border-radius: 0.35rem;
		border: 1px solid var(--color-border);
		background: var(--color-surface);
		font-size: var(--text-size-label);
		cursor: pointer;
	}
	.compare-actions button:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}
	.close-btn {
		margin-left: auto;
	}
	.thanks {
		font-size: var(--text-size-label);
		color: var(--color-accent);
	}
	/* Too narrow to read two columns: stack them rather than shrink to ribbons. */
	@container (max-width: 34rem) {
		.board {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
