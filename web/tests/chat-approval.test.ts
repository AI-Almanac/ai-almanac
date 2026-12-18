import { beforeEach, describe, expect, it, vi } from 'vitest';

import type {
	BenchmarkRunSpec,
	ChatApprovalRequest,
	ChatEvent,
	ChatMessage,
	ChatScope,
	ChatSessionDetail,
	ChatToolCall,
	Job
} from '../src/lib/api';
import { approvalFromRequest } from '../src/lib/chat/approval';
import { callState } from '../src/lib/chat/timeline';
import { toolLabel } from '../src/lib/chat/tools';
import { ChatSessionState } from '../src/lib/chat/session.svelte';
import { withToolResult } from '../src/lib/chat/turn';
import { call } from './fixtures/chat';

const api = vi.hoisted(() => ({
	getChatSession: vi.fn(),
	getChatSessions: vi.fn(),
	getChatJobActivity: vi.fn(),
	sendChatMessage: vi.fn(),
	decideChatToolApproval: vi.fn()
}));

vi.mock('../src/lib/api', async () => ({
	...(await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api')),
	...api
}));

const scope: ChatScope = { kind: 'workspace', key: 'workspace-1', title: null, job_ids: [] };

function submitCall(overrides: Partial<ChatToolCall> = {}): ChatToolCall {
	return call('submit_benchmark', { id: 'call-1', status: 'running', ...overrides });
}

function askingTurn(toolCall = submitCall()): ChatMessage {
	return {
		id: 'turn-1',
		role: 'assistant',
		content: 'Here is the benchmark I would run.',
		created_at: '2026-11-10T00:00:00Z',
		tool_calls: [toolCall],
		blocks: [{ kind: 'tool', tool_call_id: toolCall.id }]
	};
}

function stepRequest(): ChatApprovalRequest {
	return {
		type: 'tool_approval_request',
		turn_id: 'turn-1',
		tool_call: submitCall(),
		metadata: {
			params: { spec: { dataset_id: 'obs-1' } },
			display: { facts: [{ label: 'Evaluation years', value: '2000–2023' }] }
		}
	};
}

function detail(overrides: Partial<ChatSessionDetail> = {}): ChatSessionDetail {
	return {
		id: 'session-1',
		title: 'Kiremt benchmark',
		created_at: '2026-11-10T00:00:00Z',
		updated_at: '2026-11-10T00:00:00Z',
		message_count: 2,
		scope,
		transcript: [askingTurn()],
		...overrides
	} as ChatSessionDetail;
}

function stream(events: ChatEvent[]) {
	return async function* () {
		yield* events;
	};
}

function doneEvent(turn: ChatMessage): ChatEvent {
	return { type: 'done', turn };
}

/** A step's label as a live conversation shows it. */
function label(
	toolCall: Parameters<typeof callState>[0] & Parameters<typeof toolLabel>[0]
): string {
	return toolLabel(toolCall, callState(toolCall, true));
}

function stepLabels(chat: ChatSessionState): string[] {
	return chat.visibleTurns.flatMap((turn) => (turn.tool_calls ?? []).map(label));
}

async function reloadedChat(pending: ChatApprovalRequest | null = stepRequest()) {
	api.getChatSession.mockResolvedValue(detail({ pending_approval: pending }));
	const chat = new ChatSessionState(() => scope);
	await chat.loadSession('session-1');
	return chat;
}

async function liveChat() {
	api.getChatSession.mockResolvedValue(detail({ transcript: [] }));
	api.sendChatMessage.mockImplementation(
		stream([
			{ type: 'tool_call', turn_id: 'turn-1', tool_call: submitCall() },
			stepRequest(),
			doneEvent(askingTurn())
		])
	);
	const chat = new ChatSessionState(() => scope);
	await chat.loadSession('session-1');
	await chat.submit('Run the benchmark.');
	return chat;
}

beforeEach(() => {
	vi.clearAllMocks();
	api.getChatJobActivity.mockResolvedValue({ events: [], active: 0 });
	api.decideChatToolApproval.mockImplementation(stream([]));
});

describe('a run waiting for approval', () => {
	it('settles a refused call once even if the continuation echoes the proposal', async () => {
		const chat = await reloadedChat();
		api.decideChatToolApproval.mockImplementation(
			stream([
				{ type: 'tool_call', turn_id: 'turn-2', tool_call: submitCall() },
				{
					type: 'tool_result',
					turn_id: 'turn-2',
					tool_call_id: 'call-1',
					status: 'failed',
					result: { error: 'Settings changed.' }
				},
				doneEvent({
					id: 'turn-2',
					role: 'assistant',
					content: 'Review the settings.',
					created_at: ''
				})
			])
		);
		await chat.approveSubmit();
		expect(chat.visibleTurns.flatMap((t) => t.tool_calls ?? [])).toMatchObject([
			{ id: 'call-1', status: 'failed' }
		]);
		expect(chat.pendingApproval).toBeNull();
		expect(api.getChatJobActivity).not.toHaveBeenCalled();
	});

	it('backs off, pauses while hidden, and cancels a pending check on disposal', async () => {
		vi.useFakeTimers();
		try {
			const chat = new ChatSessionState(() => scope);
			api.getChatSession.mockResolvedValue(
				detail({ transcript: [{ ...askingTurn(), status: 'streaming' }] })
			);
			await chat.loadSession('session-1');
			await vi.advanceTimersByTimeAsync(3000);
			expect(api.getChatSession).toHaveBeenCalledTimes(2);
			await vi.advanceTimersByTimeAsync(1500);
			expect(api.getChatSession).toHaveBeenCalledTimes(3);
			chat.setRecoveryVisible(false);
			await vi.advanceTimersByTimeAsync(60_000);
			expect(api.getChatSession).toHaveBeenCalledTimes(3);
			expect(chat.canSend).toBe(false);
			chat.setRecoveryVisible(true);
			await vi.advanceTimersByTimeAsync(1);
			expect(api.getChatSession).toHaveBeenCalledTimes(4);
			chat.dispose();
			await vi.advanceTimersByTimeAsync(60_000);
			expect(api.getChatSession).toHaveBeenCalledTimes(4);
		} finally {
			vi.useRealTimers();
		}
	});

	it('bounds automatic retries and lets the user check again without replaying the action', async () => {
		vi.useFakeTimers();
		try {
			const chat = new ChatSessionState(() => scope);
			api.getChatSession
				.mockResolvedValueOnce(detail({ transcript: [{ ...askingTurn(), status: 'streaming' }] }))
				.mockRejectedValue(new Error('Offline'));
			await chat.loadSession('session-1');
			await vi.advanceTimersByTimeAsync(240_000);
			expect(api.getChatSession).toHaveBeenCalledTimes(13);
			expect(chat.canSend).toBe(false);
			expect(chat.retryRecovery).toBeTruthy();
			api.getChatSession.mockResolvedValue(detail({ pending_approval: stepRequest() }));
			chat.retryRecovery?.();
			await vi.advanceTimersByTimeAsync(1);
			expect(chat.pendingApproval?.toolCallId).toBe('call-1');
			expect(chat.retryRecovery).toBeNull();
			expect(chat.canSend).toBe(true);
			expect(api.decideChatToolApproval).not.toHaveBeenCalled();
		} finally {
			vi.useRealTimers();
		}
	});

	it('batches deltas by frame and flushes them before tools and errors', async () => {
		const frame = vi.fn((_flush: FrameRequestCallback) => 1);
		vi.stubGlobal('requestAnimationFrame', frame);
		vi.stubGlobal('cancelAnimationFrame', vi.fn());
		try {
			const chat = await reloadedChat(null);
			const seen: unknown[] = [];
			api.getChatSession.mockResolvedValue(detail({ transcript: [] }));
			api.sendChatMessage.mockImplementation(async function* () {
				for (const content of ['A', 'B', 'C'])
					yield { type: 'text_delta', turn_id: 'reply', content };
				seen.push(chat.streamingTurn?.content);
				frame.mock.calls[0][0](0);
				seen.push(chat.streamingTurn?.content);
				yield { type: 'text_delta', turn_id: 'reply', content: 'D' };
				yield { type: 'tool_call', turn_id: 'reply', tool_call: submitCall() };
				seen.push(chat.streamingTurn?.blocks);
				yield { type: 'text_delta', turn_id: 'reply', content: 'Unfinished' };
				yield { type: 'error', error_type: 'provider_error', message: 'Interrupted' };
			});
			await chat.submit('Show the plan');
			expect(frame).toHaveBeenCalledTimes(3);
			expect(seen).toEqual([
				undefined,
				'ABC',
				[
					{ kind: 'text', text: 'ABCD' },
					{ kind: 'tool', tool_call_id: 'call-1' }
				]
			]);
			expect(chat.streamingTurn).toBeNull();
			expect(chat.visibleTurns).toEqual([]);
			expect(chat.error).toMatch(/provider failed/);
		} finally {
			vi.unstubAllGlobals();
		}
	});

	it('keeps following a long reply and only counts consecutive failures toward manual retry', async () => {
		vi.useFakeTimers();
		try {
			const chat = new ChatSessionState(() => scope);
			const working = detail({ transcript: [{ ...askingTurn(), status: 'streaming' }] });
			api.getChatSession.mockResolvedValue(working);
			await chat.loadSession('session-1');
			for (let i = 0; i < 20; i++) {
				chat.setRecoveryVisible(false);
				chat.setRecoveryVisible(true);
				await vi.advanceTimersByTimeAsync(1);
			}
			expect(api.getChatSession).toHaveBeenCalledTimes(21);
			expect(chat.retryRecovery).toBeNull();
			expect(chat.canSend).toBe(false);

			for (let burst = 0; burst < 2; burst++) {
				for (let i = 0; i < 10; i++) api.getChatSession.mockRejectedValueOnce(new Error('Offline'));
				api.getChatSession.mockResolvedValueOnce(working);
			}
			api.getChatSession.mockResolvedValue(detail({ pending_approval: stepRequest() }));
			await vi.advanceTimersByTimeAsync(240_000);
			expect(chat.retryRecovery).toBeNull();
			expect(chat.pendingApproval?.toolCallId).toBe('call-1');
			expect(chat.canSend).toBe(true);
		} finally {
			vi.useRealTimers();
		}
	});

	it('follows a turn started elsewhere through approval and stops checking when settled', async () => {
		vi.useFakeTimers();
		try {
			const chat = new ChatSessionState(() => scope);
			api.getChatSession
				.mockResolvedValueOnce(detail({ transcript: [{ ...askingTurn(), status: 'streaming' }] }))
				.mockResolvedValue(detail({ pending_approval: stepRequest() }));
			await chat.loadSession('session-1');
			expect(chat.canSend).toBe(false);
			await vi.advanceTimersByTimeAsync(5000);
			expect(chat.pendingApproval?.toolCallId).toBe('call-1');
			expect(api.getChatSession).toHaveBeenCalledTimes(2);
			expect(chat.canSend).toBe(true);
		} finally {
			vi.useRealTimers();
		}
	});

	it('rechecks a lost decision after the connection recovers without repeating the approval', async () => {
		vi.useFakeTimers();
		try {
			const chat = await reloadedChat();
			api.decideChatToolApproval.mockImplementation(async function* () {
				yield { type: 'assistant_status', status: 'waking' };
				throw new Error('Offline');
			});
			api.getChatSession
				.mockRejectedValueOnce(new Error('Offline'))
				.mockResolvedValue(
					detail({ transcript: [askingTurn(submitCall({ status: 'completed' }))] })
				);
			await chat.approveSubmit();
			expect(chat.canSend).toBe(false);
			await vi.advanceTimersByTimeAsync(1600);
			expect(stepLabels(chat)).toEqual(['Submitted the benchmark']);
			expect(chat.canSend).toBe(true);
			expect(api.decideChatToolApproval).toHaveBeenCalledOnce();
		} finally {
			vi.useRealTimers();
		}
	});

	it('keeps a newer selection when an earlier lookup or decision finishes late', async () => {
		const chat = await reloadedChat();
		api.getChatSessions.mockResolvedValueOnce([detail({ id: 'other' })]);
		api.getChatSession.mockResolvedValue(
			detail({ id: 'other', transcript: [{ ...askingTurn(), id: 'old' }] })
		);
		const lookup = chat.showTurn('old');
		expect(await chat.showTurn('turn-1')).toBe(true);
		expect(await lookup).toBe(false);
		expect(chat.sessionId).toBe('session-1');
		api.decideChatToolApproval.mockImplementation(stream([stepRequest(), doneEvent(askingTurn())]));
		const decision = chat.approveSubmit();
		await chat.loadSession('other');
		await decision;
		expect(chat.pendingApproval).toBeNull();
		expect(chat.visibleTurns.map((t) => t.id)).toEqual(['old']);
	});

	it('keeps an old stream from opening a panel or prompting for approval in the new conversation', async () => {
		const onInterfaceAction = vi.fn();
		const chat = new ChatSessionState(() => scope, { onInterfaceAction });
		api.getChatSession
			.mockResolvedValueOnce(detail({ transcript: [] }))
			.mockResolvedValueOnce(detail({ id: 'other', transcript: [] }));
		await chat.loadSession('session-1');
		api.sendChatMessage.mockImplementation(
			stream([
				{ type: 'tool_call', turn_id: 'turn-1', tool_call: call('open_panel', { id: 'show' }) },
				{
					type: 'tool_result',
					turn_id: 'turn-1',
					tool_call_id: 'show',
					status: 'completed',
					result: { action: { kind: 'open_panel', panel: 'blend_setup' } }
				},
				stepRequest(),
				doneEvent(askingTurn())
			])
		);
		const original = chat.submit('Draft it.');
		await chat.loadSession('other');
		await original;
		expect(onInterfaceAction).not.toHaveBeenCalled();
		expect(chat.visibleTurns).toEqual([]);
		expect(chat.pendingApproval).toBeNull();
	});
	it('shows its card again when the conversation is loaded', async () => {
		const chat = await reloadedChat();

		expect(chat.pendingApproval).toEqual(approvalFromRequest(stepRequest()));
		expect(chat.pendingApproval).toMatchObject({
			kind: 'step',
			toolName: 'submit_benchmark',
			facts: [{ label: 'Evaluation years', value: '2000–2023' }]
		});
	});

	it('asks the same thing after a reload as it did live', async () => {
		const live = await liveChat();
		const reloaded = await reloadedChat();

		expect(reloaded.pendingApproval).toEqual(live.pendingApproval);
	});

	it('reads as waiting, not submitted, live and after a reload', async () => {
		expect(stepLabels(await liveChat())).toEqual(['Waiting for your approval']);
		expect(stepLabels(await reloadedChat())).toEqual(['Waiting for your approval']);
	});

	it('is approved after a reload exactly as it is live', async () => {
		for (const chat of [await liveChat(), await reloadedChat()]) {
			api.decideChatToolApproval.mockClear();
			await chat.approveSubmit();

			expect(api.decideChatToolApproval.mock.calls).toEqual([
				['session-1', { tool_call_id: 'call-1', approved: true }]
			]);
			expect(chat.pendingApproval).toBeNull();
		}
	});

	it('reads as submitted once the approved run reports back', async () => {
		const chat = await reloadedChat();
		api.decideChatToolApproval.mockImplementation(
			stream([
				{
					type: 'tool_result',
					turn_id: 'turn-2',
					tool_call_id: 'call-1',
					status: 'completed',
					result: { run_id: 'run-1' }
				},
				doneEvent({ id: 'turn-2', role: 'assistant', content: 'It is running.', created_at: '' })
			])
		);

		await chat.approveSubmit();

		expect(stepLabels(chat)).toEqual(['Submitted the benchmark']);
	});

	it('reads as not run after "Not yet", whatever the assistant is told about it', async () => {
		const chat = await reloadedChat();
		api.decideChatToolApproval.mockImplementation(
			stream([
				{
					type: 'tool_result',
					turn_id: 'turn-2',
					tool_call_id: 'call-1',
					status: 'completed',
					result: { raw: 'The user declined this step.' }
				},
				doneEvent({ id: 'turn-2', role: 'assistant', content: 'No problem.', created_at: '' })
			])
		);

		await chat.declineSubmit();

		expect(api.decideChatToolApproval.mock.calls).toEqual([
			[
				'session-1',
				{ tool_call_id: 'call-1', approved: false, message: 'The user declined this step.' }
			]
		]);
		expect(chat.pendingApproval).toBeNull();
		expect(stepLabels(chat)).toEqual(['Benchmark not submitted']);
	});

	it('reads as not run when the user writes a new message instead of answering', async () => {
		const chat = await reloadedChat();
		api.sendChatMessage.mockImplementation(stream([]));

		await chat.submit('Use 2005 onwards instead.');

		expect(chat.pendingApproval).toBeNull();
		expect(stepLabels(chat)).toEqual(['Benchmark not submitted']);
	});

	it('is gone on switching to a conversation that is not waiting on anything', async () => {
		const chat = await reloadedChat();
		api.getChatSession.mockResolvedValue(detail({ id: 'session-2', transcript: [] }));

		await chat.loadSession('session-2');

		expect(chat.pendingApproval).toBeNull();
	});

	it('restores a benchmark drafted in a page chat and approves it like any other step', async () => {
		const config = { model_names: ['AIFS'], region_name: 'Ethiopia' } as BenchmarkRunSpec;
		const jobs = [{ id: 'job-1' }] as Job[];
		const onBenchmarkConfig = vi.fn();
		const onBenchmarkSubmitted = vi.fn();
		api.getChatSession.mockResolvedValue(
			detail({
				transcript: [
					askingTurn(submitCall({ status: 'completed', result: { approval_required: true } }))
				],
				pending_approval: {
					type: 'benchmark_approval_request',
					turn_id: 'turn-1',
					tool_call_id: 'call-1',
					config
				} as ChatApprovalRequest
			})
		);
		api.decideChatToolApproval.mockImplementation(
			stream([
				{
					type: 'tool_result',
					turn_id: 'turn-2',
					tool_call_id: 'call-1',
					status: 'completed',
					result: { run_id: 'run-1' }
				},
				{ type: 'benchmark_config', turn_id: 'turn-2', config, run_id: 'run-1', jobs },
				doneEvent({ id: 'turn-2', role: 'assistant', content: 'It is running.', created_at: '' })
			])
		);
		const chat = new ChatSessionState(() => scope, { onBenchmarkConfig, onBenchmarkSubmitted });
		await chat.loadSession('session-1');

		expect(onBenchmarkConfig).toHaveBeenLastCalledWith(config, null);
		expect(stepLabels(chat)).toEqual(['Waiting for your approval']);

		await chat.approveSubmit();

		expect(api.decideChatToolApproval.mock.calls).toEqual([
			['session-1', { tool_call_id: 'call-1', approved: true }]
		]);
		expect(onBenchmarkSubmitted).toHaveBeenCalledWith('run-1', jobs, 'session-1');
		expect(stepLabels(chat)).toEqual(['Submitted the benchmark']);
	});
});

describe('step labels', () => {
	it.each(['submit_benchmark', 'submit_blend', 'rerun_job', 'run_forecast', 'update_forecast'])(
		'%s says it is waiting for approval instead of that it ran',
		(name) => {
			for (const status of ['running', 'completed'] as const) {
				expect(label({ name, status, awaiting_approval: true })).toBe('Waiting for your approval');
			}
		}
	);

	it('says a declined step did not run, in words that fit the step', () => {
		const declined = { status: 'failed' as const, result: { error: 'Not approved' } };

		expect(label({ name: 'submit_blend', ...declined })).toBe('Blend not submitted');
		expect(label({ name: 'run_forecast', ...declined })).toBe('Forecast not run');
		expect(label({ name: 'some_new_step', ...declined })).toBe('Step not run');
		// The step summary reads every step as settled; a declined one must still say so.
		expect(label({ name: 'submit_blend', ...declined, status: 'completed' })).toBe(
			'Blend not submitted'
		);
	});

	it('reports an ordinary failure as the step that failed', () => {
		const failed = { status: 'failed' as const, result: { error: 'No such dataset' } };

		expect(label({ name: 'submit_benchmark', ...failed })).toBe('Submitting the benchmark failed');
	});
});

describe('approvalFromRequest', () => {
	it('keeps only valid label/value display facts and leaves out malformed entries and raw param IDs', () => {
		const obsId = 'f1fe0000-obs';
		const modelIds = ['a5c90000-aifs', 'db950000-fuxi'];
		const approval = approvalFromRequest({
			type: 'tool_approval_request',
			turn_id: 'turn-1',
			tool_call: call('submit_blend', { id: 'call-1', status: 'running' }),
			metadata: {
				params: { spec: { name: 'Kiremt blend', obs_dataset_id: obsId, model_ids: modelIds } },
				display: {
					facts: [{ label: 'Models', value: 'AIFS' }, { label: 'Days' }, null]
				}
			}
		});

		expect(approval).toMatchObject({
			kind: 'step',
			toolName: 'submit_blend',
			facts: [{ label: 'Models', value: 'AIFS' }]
		});
		const factsText = JSON.stringify(approval.kind === 'step' ? approval.facts : []);
		expect(factsText).not.toContain(obsId);
		expect(modelIds.some((id) => factsText.includes(id))).toBe(false);
	});
});

describe('withToolResult', () => {
	it('records an outcome on the call that asked for it and leaves the others alone', () => {
		const other = submitCall({ id: 'call-2', name: 'list_models', status: 'completed' });
		const turns = [{ ...askingTurn(), tool_calls: [submitCall(), other] }];

		const [turn] = withToolResult(turns, 'call-1', { run_id: 'run-1' });

		expect(turn.tool_calls).toEqual([
			submitCall({ status: 'completed', result: { run_id: 'run-1' } }),
			other
		]);
	});
});
