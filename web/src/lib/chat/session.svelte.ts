import { ApiError, failureMessage } from '#lib/api/core.js';
import {
	createChatSession,
	getChatSessions,
	getChatSession,
	updateChatSession,
	deleteChatSession,
	getChatJobActivity,
	sendChatMessage,
	decideChatToolApproval,
	type BenchmarkRunSpec,
	type BenchmarkValidation,
	type Blend,
	type BlendRunSpec,
	type BlendValidation,
	type ChatApprovalRequest,
	type ChatEvent,
	type ChatJobActivity,
	type ChatMessage,
	type ChatScope,
	type ChatSession,
	type ChatSessionDetail,
	type Job
} from '#lib/api/index.js';
import {
	NOT_APPROVED,
	approvalFromRequest,
	isApprovalRequest,
	withAwaitingApproval,
	type PendingApproval
} from '#lib/chat/approval.js';
import { actionFromToolCall, type InterfaceAction } from '#lib/interface-actions/actions.js';
import { emptyAssistantTurn, foldTurnEvent, startsTurn, withToolResult } from '#lib/chat/turn.js';

export interface ChatSessionCallbacks {
	onSessionReady?: (sessionId: string) => void;
	onJobsCreated?: (jobs: Job[]) => void;
	onBenchmarkConfig?: (config: BenchmarkRunSpec, validation?: BenchmarkValidation | null) => void;
	onBenchmarkSubmitted?: (runId: string, jobs: Job[], sessionId: string | null) => void;
	onBlendConfig?: (config: BlendRunSpec, validation?: BlendValidation | null) => void;
	onBlendSubmitted?: (runId: string, jobs: Blend[], sessionId: string | null) => void;
	/** The assistant asked the interface to act, in a reply that is streaming now. */
	onInterfaceAction?: (action: InterfaceAction) => void;
	onSettingsChange?: () => Promise<void>;
}

/** What the assistant is told when the user declines its card, by what the card proposed. */
const DECLINED: Record<PendingApproval['kind'], string> = {
	step: 'The user declined this step.',
	benchmark: 'The user wants to revise the benchmark before running it.',
	blend: 'The user wants to revise the blend before training it.'
};

function scopeToken(scope: ChatScope): string {
	const jobIds = [...scope.job_ids].sort().join(',');
	return `${scope.kind}:${scope.key}:${jobIds}`;
}

function byUpdatedAt(a: ChatSession, b: ChatSession): number {
	return new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime();
}

function mergeArtifacts(base: ChatMessage | null, incoming: ChatMessage): ChatMessage {
	const byId = new Map<string, NonNullable<ChatMessage['artifacts']>[number]>();
	for (const artifact of base?.artifacts ?? []) byId.set(artifact.id, artifact);
	for (const artifact of incoming.artifacts ?? []) byId.set(artifact.id, artifact);
	return { ...incoming, artifacts: [...byId.values()] };
}

function jobFromToolResult(result: unknown): Job | null {
	if (!result || typeof result !== 'object' || !('job' in result)) return null;
	const job = (result as { job?: unknown }).job;
	if (!job || typeof job !== 'object' || !('id' in job)) return null;
	return job as Job;
}

function chatErrorMessage(event: Extract<ChatEvent, { type: 'error' }>): string {
	if (event.error_type === 'provider_error') return 'The chat provider failed. Please try again.';
	if (event.error_type === 'tool_error') {
		return 'A step the assistant ran failed. Please try again.';
	}
	// The approved step ran; the server's message says so, and asking again would repeat it.
	if (event.error_type === 'step_ran_reply_failed') return event.message;
	// The locally run model is paused for a forecast or still loading; the
	// server's message says which.
	if (event.error_type === 'assistant_unavailable') return event.message;
	if (event.error_type === 'scope_mismatch') {
		return 'This chat belongs to a different benchmark view. Start a new chat for this benchmark.';
	}
	if (event.error_type === 'session_busy') {
		return 'The assistant is still replying in this chat. Wait for it to finish, then send again.';
	}
	return event.message || 'Chat request failed.';
}

/**
 * Owns chat session state: the session list for the active scope, the loaded
 * transcript, the streaming assistant turn, and benchmark approval flow.
 * Components render this state and call the action methods.
 */
export class ChatSessionState {
	sessions = $state<ChatSession[]>([]);
	sessionId = $state<string | null>(null);
	messages = $state<ChatMessage[]>([]);
	streamingTurn = $state<ChatMessage | null>(null);
	// Set while a locally run model reloads its weights before answering.
	assistantWaking = $state(false);
	jobActivity = $state<ChatJobActivity>({ events: [], active: 0 });
	sending = $state(false);
	error = $state<string | null>(null);
	loadingSession = $state(false);
	pendingSubmission = $state<
		| { kind: 'benchmark'; runId: string; jobs: Job[] }
		| { kind: 'blend'; runId: string; jobs: Blend[] }
		| null
	>(null);
	pendingApproval = $state<PendingApproval | null>(null);

	readonly visibleTurns = $derived(
		withAwaitingApproval(
			this.streamingTurn ? [...this.messages, this.streamingTurn] : this.messages,
			this.pendingApproval?.toolCallId
		)
	);
	readonly currentSession = $derived(this.sessions.find((s) => s.id === this.sessionId));

	private selection = 0;
	private turnLookup = 0;
	deciding = $state<string | null>(null);
	private recoveryTimer: ReturnType<typeof setTimeout> | undefined;
	private recoveryVisible = true;
	private nextRecovery?: () => void;
	retryRecovery = $state<(() => void) | null>(null);
	private loadedScopeToken: string | null = null;

	constructor(
		private getScope: () => ChatScope,
		private callbacks: ChatSessionCallbacks = {}
	) {}

	get canSend(): boolean {
		return !this.sending && !this.loadingSession;
	}

	get workspace(): boolean {
		return this.getScope().kind === 'workspace';
	}

	dispose() {
		++this.selection;
		++this.turnLookup;
		clearTimeout(this.recoveryTimer);
		this.recoveryTimer = undefined;
		this.nextRecovery = undefined;
		this.retryRecovery = null;
	}

	private beginSelection() {
		this.dispose();
		this.loadingSession = true;
		this.sessionId = null;
		this.deciding = null;
		this.error = null;
		this.sending = false;
		this.assistantWaking = false;
		this.streamingTurn = null;
		this.pendingApproval = null;
		this.pendingSubmission = null;
		this.messages = [];
		this.jobActivity = { events: [], active: 0 };
		return this.selection;
	}

	/** Reload the session list only when the scope identity changes. */
	syncScope(preferredSessionId: string | null = null) {
		const scope = this.getScope();
		const token = scopeToken(scope);
		if (!scope.key || token === this.loadedScopeToken) return;
		this.loadedScopeToken = token;
		const previous = this.sessionId;
		const selection = this.beginSelection();
		this.sessions = [];
		void this.refreshSessionsForScope(scope, selection, preferredSessionId, previous);
	}

	private async refreshSessionsForScope(
		scope: ChatScope,
		selection: number,
		preferred: string | null,
		previous: string | null
	) {
		try {
			const all = await getChatSessions(scope);
			if (selection !== this.selection) return;
			this.sessions = all;
			const next =
				all.find((s) => s.id === preferred) ?? all.find((s) => s.id === previous) ?? all[0];
			if (next) await this.loadSession(next.id);
			else await this.createNewSession();
		} catch {
			if (selection === this.selection) {
				this.loadingSession = false;
				this.error = 'Failed to load chat sessions.';
			}
		}
	}

	async showTurn(turnId: string | null) {
		const lookup = ++this.turnLookup;
		if (!turnId) return false;
		if (this.messages.some((turn) => turn.id === turnId)) return true;
		const unavailable = 'The original conversation is no longer available in this workspace.';
		try {
			const [source] = await getChatSessions(this.getScope(), turnId);
			if (lookup !== this.turnLookup) return false;
			if (source) {
				const detail = await getChatSession(source.id);
				if (lookup !== this.turnLookup) return false;
				if (detail.transcript.some((turn) => turn.id === turnId)) {
					this.beginSelection();
					this.sessions = [source, ...this.sessions.filter((item) => item.id !== source.id)];
					this.select(detail);
					this.loadingSession = false;
					return true;
				}
			}
			this.error = unavailable;
		} catch {
			if (lookup === this.turnLookup) this.error = unavailable;
		}
		return false;
	}

	private select(detail: ChatSessionDetail) {
		this.sessionId = detail.id;
		this.applyDetail(detail);
		this.callbacks.onSessionReady?.(detail.id);
		void this.refreshJobActivity();
	}

	async loadSession(id: string) {
		const selection = this.beginSelection();
		try {
			const detail = await getChatSession(id);
			if (selection !== this.selection) return;
			this.select(detail);
		} catch {
			if (selection === this.selection) this.error = 'Failed to load session.';
		} finally {
			if (selection === this.selection) this.loadingSession = false;
		}
	}

	private applyDetail(detail: ChatSessionDetail) {
		const { transcript, pending_approval, ...summary } = detail;
		const recovering = transcript.at(-1)?.status === 'streaming';
		this.streamingTurn = null;
		this.messages = recovering ? transcript.slice(0, -1) : transcript;
		this.sending = recovering;
		this.deciding = recovering ? (transcript.at(-1)?.trigger?.split('approval:')[1] ?? null) : null;
		this.pendingApproval = null;
		if (pending_approval) this.askForApproval(pending_approval);
		if (detail.benchmark_config)
			this.callbacks.onBenchmarkConfig?.(
				detail.benchmark_config,
				detail.benchmark_validation ?? null
			);
		if (detail.blend_config)
			this.callbacks.onBlendConfig?.(detail.blend_config, detail.blend_validation ?? null);
		this.sessions = this.sessions.map((session) => (session.id === detail.id ? summary : session));
		if (recovering) this.watchTurn(detail.id, this.selection);
	}

	setRecoveryVisible(visible: boolean) {
		if (visible === this.recoveryVisible) return;
		this.recoveryVisible = visible;
		clearTimeout(this.recoveryTimer);
		if (visible) this.nextRecovery?.();
	}

	/** Reconcile a missed stream without ever resubmitting the user's decision. */
	private watchTurn(
		id: string,
		selection: number,
		reconcile?: (detail: ChatSessionDetail) => void
	) {
		let delay = 1500;
		let failures = 0;
		const schedule = () => {
			if (failures >= 12) {
				this.error = null;
				this.retryRecovery = () => {
					this.retryRecovery = null;
					this.error = null;
					failures = 0;
					delay = 1500;
					void check();
				};
				return;
			}
			this.nextRecovery = check;
			if (this.recoveryVisible) {
				this.recoveryTimer = setTimeout(check, delay);
			}
		};

		const check = async () => {
			this.nextRecovery = undefined;
			delay = Math.min(delay * 2, 10_000);
			try {
				const detail = await getChatSession(id);
				if (selection !== this.selection) return;
				failures = 0;
				this.error = null;
				if (detail.transcript.at(-1)?.status === 'streaming') {
					schedule();
					return;
				}
				reconcile?.(detail);
				this.applyDetail(detail);
				void this.refreshJobActivity();
			} catch (e) {
				if (selection !== this.selection) return;
				this.error = failureMessage(e);
				if (e instanceof ApiError && e.status < 500) {
					this.sending = false;
					this.deciding = null;
				} else {
					failures++;
					schedule();
				}
			}
		};
		schedule();
	}

	async createNewSession(): Promise<string | null> {
		const style = this.currentSession?.ruleset_id;
		const selection = this.beginSelection();
		try {
			const scope = this.getScope();
			const session = await createChatSession(scope, scope.title ?? undefined, style ?? undefined);
			if (selection !== this.selection) return null;
			if (session.benchmark_config) {
				this.callbacks.onBenchmarkConfig?.(
					session.benchmark_config,
					session.benchmark_validation ?? null
				);
			}
			if (session.blend_config) {
				this.callbacks.onBlendConfig?.(session.blend_config, session.blend_validation ?? null);
			}
			this.sessions = [session, ...this.sessions].sort(byUpdatedAt);
			this.sessionId = session.id;
			this.callbacks.onSessionReady?.(session.id);

			this.loadedScopeToken = scopeToken(scope);
			return session.id;
		} catch {
			if (selection === this.selection) this.error = 'Failed to create session.';
		} finally {
			if (selection === this.selection) this.loadingSession = false;
		}
		return null;
	}

	async renameSession(id: string, title: string): Promise<boolean> {
		const selection = this.selection;
		this.error = null;
		try {
			const updated = await updateChatSession(id, { title: title.trim() || null });
			if (selection !== this.selection) return false;
			this.sessions = this.sessions
				.map((s) => (s.id === updated.id ? updated : s))
				.sort(byUpdatedAt);
			return true;
		} catch {
			if (selection === this.selection) this.error = 'Failed to rename session.';
			return false;
		}
	}

	async setSessionRuleset(rulesetId: string | null): Promise<boolean> {
		const selection = this.selection;
		if (!this.sessionId) return false;
		this.error = null;
		try {
			const updated = await updateChatSession(this.sessionId, { ruleset_id: rulesetId });
			if (selection !== this.selection) return false;
			this.sessions = this.sessions.map((s) => (s.id === updated.id ? updated : s));
			return true;
		} catch {
			if (selection === this.selection) this.error = 'Failed to switch the assistant style.';
			return false;
		}
	}

	async deleteSession(id: string) {
		const selection = this.selection;
		try {
			await deleteChatSession(id);
			if (selection !== this.selection) return;
			const nextSessions = this.sessions.filter((s) => s.id !== id);
			this.sessions = nextSessions;
			if (this.sessionId === id) {
				if (nextSessions.length > 0) {
					await this.loadSession(nextSessions[0].id);
				} else {
					await this.createNewSession();
				}
			}
		} catch {
			if (selection === this.selection) this.error = 'Failed to delete session.';
		}
	}

	async submit(text: string, onAccepted?: () => void) {
		if (!text || !this.canSend) return;
		const activeSessionId = this.sessionId ?? (await this.createNewSession());
		if (!activeSessionId || this.sessionId !== activeSessionId) return;
		const scope = this.getScope();
		this.leaveApprovalUnanswered();
		this.messages = [
			...this.messages,
			{
				id: crypto.randomUUID(),
				role: 'user',
				content: text,
				created_at: new Date().toISOString(),
				tool_calls: []
			}
		];

		await this.stream(
			activeSessionId,
			sendChatMessage(activeSessionId, text, scope),
			undefined,
			onAccepted
		);
	}

	private async stream(
		id: string,
		events: AsyncGenerator<ChatEvent>,
		decision?: string,
		onAccepted?: () => void
	) {
		const selection = this.selection;
		++this.turnLookup;
		const scope = this.getScope();
		this.sending = true;
		this.deciding = decision ?? null;
		this.assistantWaking = false;
		this.error = null;
		this.pendingSubmission = null;
		let delta: Extract<ChatEvent, { type: 'text_delta' | 'thinking_delta' }> | undefined;
		let frame: number | undefined;
		const flush = () => {
			if (frame !== undefined) cancelAnimationFrame(frame);
			frame = undefined;
			if (delta && selection === this.selection) this.applyStreamEvent(delta, id, scope);
			delta = undefined;
		};
		try {
			for await (const event of events) {
				// Drain a previous selection without interrupting work on the server.
				if (selection !== this.selection) continue;
				if (event.type !== 'error' && onAccepted) {
					onAccepted();
					onAccepted = undefined;
				}
				if (event.type === 'text_delta' || event.type === 'thinking_delta') {
					if (delta && (delta.type !== event.type || delta.turn_id !== event.turn_id)) flush();
					if (delta) delta.content += event.content;
					else delta = { ...event };
					frame ??= requestAnimationFrame(flush);
					continue;
				}
				flush();
				if (event.type === 'tool_call' && event.tool_call.id === decision) continue;
				this.applyStreamEvent(event, id, scope, decision);
				if (
					event.type === 'tool_result' &&
					event.status === 'completed' &&
					this.workspace &&
					this.streamingTurn?.tool_calls?.some(
						(call) => call.id === event.tool_call_id && call.name.startsWith('set_workspace_')
					)
				) {
					await this.callbacks.onSettingsChange?.();
				}
			}
		} catch (e) {
			if (selection !== this.selection) return;
			const index = this.messages.length - 1;
			const optimistic = this.messages[index];
			const reconcile = (detail: ChatSessionDetail) => {
				const saved = detail.transcript[index];
				if (
					!(e instanceof ApiError) &&
					saved?.role === 'user' &&
					saved.content === optimistic?.content
				)
					onAccepted?.();
			};
			this.streamingTurn = null;
			try {
				const detail = await getChatSession(id);
				if (selection !== this.selection) return;
				reconcile(detail);
				this.applyDetail(detail);
			} catch (recoveryError) {
				if (selection !== this.selection) return;
				if (onAccepted && optimistic?.role === 'user')
					this.messages = this.messages.slice(0, index);
				if (!(recoveryError instanceof ApiError) || recoveryError.status >= 500) {
					this.watchTurn(id, selection, reconcile);
				}
			}
			this.error = failureMessage(e);
		} finally {
			if (frame !== undefined) cancelAnimationFrame(frame);
			if (selection === this.selection && !this.nextRecovery) {
				this.deciding = null;
				this.sending = false;
				void this.refreshJobActivity();
			}
		}
	}

	/** Re-read which runs in scope have finished; failures keep the last known state. */
	refreshJobActivity = async () => {
		const sessionId = this.sessionId;
		const selection = this.selection;
		if (!sessionId || this.workspace) return;
		try {
			const activity = await getChatJobActivity(sessionId);
			if (selection === this.selection) this.jobActivity = activity;
		} catch {
			// Job notices are a convenience; the conversation works without them.
		}
	};

	/** Show the card for a run the assistant wants to start, live or on a reloaded conversation. */
	private askForApproval(request: ChatApprovalRequest) {
		if (request.type === 'benchmark_approval_request') {
			this.callbacks.onBenchmarkConfig?.(request.config, request.validation ?? null);
		} else if (request.type === 'blend_approval_request') {
			this.callbacks.onBlendConfig?.(request.config, request.validation ?? null);
		}
		this.pendingApproval = approvalFromRequest(request);
	}

	private markNotRun(toolCallId: string) {
		this.messages = withToolResult(this.messages, toolCallId, NOT_APPROVED, 'failed');
	}

	/** Writing a new message instead of answering the card leaves its step not run. */
	private leaveApprovalUnanswered() {
		if (this.pendingApproval) this.markNotRun(this.pendingApproval.toolCallId);
		this.pendingApproval = null;
	}

	private applyStreamEvent(
		event: ChatEvent,
		activeSessionId: string,
		scope: ChatScope,
		decision?: string
	) {
		if (event.type === 'assistant_status') {
			this.assistantWaking = event.status === 'waking';
			return;
		}
		this.assistantWaking = false;
		if (startsTurn(event) && this.streamingTurn?.id !== event.turn_id) {
			this.streamingTurn = emptyAssistantTurn(event.turn_id);
		}
		if ('turn_id' in event && this.streamingTurn?.id === event.turn_id) {
			this.streamingTurn = foldTurnEvent(this.streamingTurn, event);
		}
		if (event.type === 'tool_result') {
			const createdJob = jobFromToolResult(event.result);
			if (createdJob) this.callbacks.onJobsCreated?.([createdJob]);
			// Only here, as the reply streams: a reloaded conversation leaves its actions as buttons.
			const call = this.streamingTurn?.tool_calls?.find((tc) => tc.id === event.tool_call_id);
			const action = call ? actionFromToolCall({ name: call.name, result: event.result }) : null;
			if (action) this.callbacks.onInterfaceAction?.(action);
			if (decision === event.tool_call_id) {
				this.deciding = null;
				this.messages = withToolResult(
					this.messages,
					event.tool_call_id,
					event.result,
					event.status
				);
			}
		}

		if (event.type === 'error') {
			throw new Error(chatErrorMessage(event));
		} else if (isApprovalRequest(event)) {
			this.askForApproval(event);
		} else if (event.type === 'benchmark_config') {
			this.callbacks.onBenchmarkConfig?.(event.config, event.validation ?? null);
			if (event.run_id && event.jobs?.length) {
				this.pendingSubmission = { kind: 'benchmark', runId: event.run_id, jobs: event.jobs };
			}
		} else if (event.type === 'blend_config') {
			this.callbacks.onBlendConfig?.(event.config, event.validation ?? null);
			if (event.run_id && event.jobs?.length) {
				this.pendingSubmission = { kind: 'blend', runId: event.run_id, jobs: event.jobs };
			}
		} else if (event.type === 'done') {
			this.messages = [...this.messages, mergeArtifacts(this.streamingTurn, event.turn)];
			this.streamingTurn = null;
			if (this.pendingSubmission) {
				if (this.pendingSubmission.kind === 'benchmark') {
					this.callbacks.onBenchmarkSubmitted?.(
						this.pendingSubmission.runId,
						this.pendingSubmission.jobs,
						activeSessionId
					);
				} else {
					this.callbacks.onBlendSubmitted?.(
						this.pendingSubmission.runId,
						this.pendingSubmission.jobs,
						activeSessionId
					);
				}
				this.pendingSubmission = null;
			}
			this.sessions = this.sessions
				.map((s) =>
					s.id === activeSessionId
						? {
								...s,
								message_count: s.message_count + (decision ? 1 : 2),
								updated_at: new Date().toISOString(),
								scope
							}
						: s
				)
				.sort(byUpdatedAt);
		}
	}

	approveSubmit = () => this.answerApproval(true);
	declineSubmit = () => this.answerApproval(false);

	/** Answer the card on show; the assistant carries on from the decision as a turn of its own. */
	private async answerApproval(approved: boolean) {
		if (!this.sessionId || !this.pendingApproval || !this.canSend) return;
		const approval = this.pendingApproval;
		this.pendingApproval = null;
		if (!approved) this.markNotRun(approval.toolCallId);
		const events = decideChatToolApproval(this.sessionId, {
			tool_call_id: approval.toolCallId,
			approved,
			message: approved ? undefined : DECLINED[approval.kind]
		});
		await this.stream(this.sessionId, events, approval.toolCallId);
	}
}
