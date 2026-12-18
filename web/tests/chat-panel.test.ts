// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import ChatPanel from '../src/lib/components/ChatPanel.svelte';
import type { ChatScope, ChatSession, ChatSessionDetail, Job } from '../src/lib/api';

const api = vi.hoisted(() => ({
	createChatSession: vi.fn(),
	getChatSessions: vi.fn(),
	getChatSession: vi.fn(),
	getRulesetOptions: vi.fn(),
	updateChatSession: vi.fn(),
	deleteChatSession: vi.fn(),
	sendChatMessage: vi.fn()
}));

vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return { ...actual, ...api };
});

beforeEach(() => {
	for (const mock of Object.values(api)) mock.mockReset();
	api.getRulesetOptions.mockResolvedValue([]);
	api.getChatSessions.mockResolvedValue([]);
	localStorage.clear();
});

function deferred<T>() {
	let resolve!: (value: T | PromiseLike<T>) => void;
	let reject!: (reason?: unknown) => void;
	const promise = new Promise<T>((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

function baseScope(jobIds = ['job-1']): ChatScope {
	return {
		kind: 'benchmark_run_group',
		key: 'scope-a',
		title: 'Scope A',
		job_ids: jobIds
	};
}

function baseSession(overrides: Partial<ChatSession> = {}): ChatSession {
	return {
		id: 'session-1',
		title: 'Session 1',
		created_at: '2026-04-23T00:00:00Z',
		updated_at: '2026-04-23T00:00:00Z',
		message_count: 0,
		scope: baseScope(),
		...overrides
	};
}

function sessionDetail(transcript: ChatSessionDetail['transcript']): ChatSessionDetail {
	return {
		...baseSession(),
		transcript
	};
}

function jobs(jobIds = ['job-1']): Job[] {
	return jobIds.map((id) => ({
		id,
		status: 'complete',
		dataset_id: 'dataset-1',
		model_name: `Model ${id}`,
		model_display_name: `Model ${id}`,
		params: {
			event_type: 'rainfall',
			region: 'sahel',
			start_date: '2024-01-01',
			end_date: '2024-02-01'
		}
	}));
}

describe('ChatPanel', () => {
	async function renderIdleChat(props: Record<string, unknown> = {}) {
		api.getChatSessions.mockResolvedValue([baseSession()]);
		api.getChatSession.mockResolvedValue(sessionDetail([]));
		const view = render(ChatPanel, { jobs: jobs(), scopeKey: 'scope-a', ...props });
		await screen.findByText('Ask a question about the benchmark results above.');
		return view;
	}

	async function ask(text: string) {
		await fireEvent.input(screen.getByRole('textbox'), { target: { value: text } });
		await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
	}

	it('keeps the retry action available when renaming a disconnected conversation', async () => {
		await renderIdleChat();
		api.sendChatMessage.mockImplementation(async function* () {
			yield { type: 'text_delta', turn_id: 'reply', content: 'Checking' };
			throw new Error('Offline');
		});
		api.getChatSession.mockRejectedValue(new Error('Offline'));
		api.updateChatSession.mockResolvedValue(baseSession({ title: 'New title' }));
		vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
		try {
			await ask('Are the results ready?');
			await vi.advanceTimersByTimeAsync(120_000);
		} finally {
			vi.useRealTimers();
		}
		const check = await screen.findByRole('button', { name: 'Check again' });
		await fireEvent.click(screen.getByTitle('Rename chat'));
		await fireEvent.input(screen.getByDisplayValue('Session 1'), {
			target: { value: 'New title' }
		});
		await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
		await screen.findByText('New title');
		api.getChatSession.mockResolvedValue(sessionDetail([]));
		await fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
		await waitFor(() => expect(check.isConnected).toBe(false));
		expect((screen.getByRole('textbox') as HTMLTextAreaElement).disabled).toBe(false);
		expect(api.sendChatMessage).toHaveBeenCalledTimes(1);
	});

	it('keeps the transcript still while collapsed and reveals the completed reply on reopening', async () => {
		const gate = deferred<void>();
		api.sendChatMessage.mockImplementation(async function* () {
			yield { type: 'text_delta', turn_id: 'reply', content: 'First words' };
			await gate.promise;
			yield {
				type: 'done',
				turn: {
					id: 'reply',
					role: 'assistant',
					content: 'First words and the rest',
					created_at: ''
				}
			};
		});
		const view = await renderIdleChat();
		await ask('Explain this.');
		await screen.findByText('First words');
		await view.rerender({ visible: false });
		gate.resolve();
		await waitFor(() =>
			expect((screen.getByRole('textbox') as HTMLTextAreaElement).disabled).toBe(false)
		);
		expect(screen.queryByText('First words and the rest')).toBeNull();
		expect(screen.getByText('First words')).toBeTruthy();
		await view.rerender({ visible: true });
		await screen.findByText('First words and the rest');
	});

	it('reports when the assistant starts and stops working', async () => {
		const gate = deferred<void>();
		api.sendChatMessage.mockImplementation(async function* () {
			await gate.promise;
			yield {
				type: 'done',
				turn: { id: 'turn-assistant-1', role: 'assistant', content: 'Completed', created_at: '' }
			};
		});
		const onWorkingChange = vi.fn();
		await renderIdleChat({ onWorkingChange });
		expect(onWorkingChange).not.toHaveBeenCalled();

		await ask('Run once.');
		await waitFor(() => expect(onWorkingChange.mock.calls).toEqual([[true]]));

		gate.resolve();
		await screen.findByText('Completed');
		await waitFor(() => expect(onWorkingChange.mock.calls).toEqual([[true], [false]]));
	});

	it('stops reporting work once a reply ends by asking for approval', async () => {
		api.sendChatMessage.mockImplementation(async function* () {
			yield {
				type: 'tool_approval_request',
				turn_id: 'turn-assistant-1',
				tool_call: {
					id: 'call-1',
					name: 'run_forecast',
					status: 'pending',
					input: {},
					artifacts: []
				},
				metadata: {}
			};
		});
		const onWorkingChange = vi.fn();
		await renderIdleChat({ onWorkingChange });

		await ask('Run the forecast.');

		await waitFor(() => expect(onWorkingChange.mock.calls).toEqual([[true], [false]]));
	});

	it('keeps the unsent question in the composer after a refusal', async () => {
		api.sendChatMessage.mockImplementation(async function* () {
			yield { type: 'error', error_type: 'session_busy' };
		});
		await renderIdleChat();
		await ask('When does the rainy season start?');
		await screen.findByText(/still replying/);
		expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe(
			'When does the rainy season start?'
		);
	});

	it('reloads authoritative session state after a send failure', async () => {
		api.getChatSessions.mockResolvedValue([baseSession()]);
		api.getChatSession.mockResolvedValueOnce(sessionDetail([])).mockResolvedValueOnce(
			sessionDetail([
				{
					id: 'turn-user-1',
					role: 'user',
					content: 'Explain the top error source.',
					created_at: '2026-04-23T00:00:00Z'
				},
				{
					id: 'turn-assistant-1',
					role: 'assistant',
					content: 'Recovered answer from server state.',
					created_at: '2026-04-23T00:00:01Z'
				}
			])
		);
		api.sendChatMessage.mockImplementation(async function* () {
			yield { type: 'text_delta', turn_id: 'turn-assistant-1', content: 'Partial' };
			throw new Error('backend stream failed');
		});

		render(ChatPanel, { jobs: jobs(), scopeKey: 'scope-a' });

		await screen.findByText('Ask a question about the benchmark results above.');

		const input = screen.getByRole('textbox');
		await fireEvent.input(input, { target: { value: 'Explain the top error source.' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Send' }));

		await screen.findByText('Recovered answer from server state.');
		await screen.findByText('backend stream failed');

		expect(screen.queryByText('Partial')).toBeNull();
	});

	it('disables send controls while a request is in flight', async () => {
		api.getChatSessions.mockResolvedValue([baseSession()]);
		api.getChatSession.mockResolvedValue(sessionDetail([]));
		const gate = deferred<void>();
		api.sendChatMessage.mockImplementation(async function* () {
			await gate.promise;
			yield {
				type: 'done',
				turn: {
					id: 'turn-assistant-1',
					role: 'assistant',
					content: 'Completed',
					created_at: '2026-04-23T00:00:01Z'
				}
			};
		});

		render(ChatPanel, { jobs: jobs(), scopeKey: 'scope-a' });

		await screen.findByText('Ask a question about the benchmark results above.');

		const input = screen.getByRole('textbox');
		await fireEvent.input(input, { target: { value: 'Run once.' } });
		const sendButton = screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement;

		await fireEvent.click(sendButton);

		await waitFor(() => expect(sendButton.disabled).toBe(true));
		expect(api.sendChatMessage).toHaveBeenCalledTimes(1);

		gate.resolve();

		await screen.findByText('Completed');
		expect(screen.queryByText('Run once.')).not.toBeNull();
	});

	it('shows a specific message for provider stream errors', async () => {
		api.getChatSessions.mockResolvedValue([baseSession()]);
		api.getChatSession.mockResolvedValueOnce(sessionDetail([])).mockResolvedValueOnce(
			sessionDetail([
				{
					id: 'turn-user-1',
					role: 'user',
					content: 'Summarize this benchmark.',
					created_at: '2026-04-23T00:00:00Z'
				},
				{
					id: 'turn-assistant-1',
					role: 'assistant',
					content: '',
					created_at: '2026-04-23T00:00:01Z'
				}
			])
		);
		api.sendChatMessage.mockImplementation(async function* () {
			yield {
				type: 'error',
				error_type: 'provider_error',
				message: 'Chat response failed'
			};
		});

		render(ChatPanel, { jobs: jobs(), scopeKey: 'scope-a' });

		await screen.findByText('Ask a question about the benchmark results above.');

		const input = screen.getByRole('textbox');
		await fireEvent.input(input, { target: { value: 'Summarize this benchmark.' } });
		await fireEvent.click(screen.getByRole('button', { name: 'Send' }));

		await screen.findByText('The chat provider failed. Please try again.');
	});
});
