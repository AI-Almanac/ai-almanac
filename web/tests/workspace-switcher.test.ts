// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import WorkspaceSwitcher from '../src/lib/components/workspace/WorkspaceSwitcher.svelte';
import { matchingWorkspaces } from '../src/lib/workspace/workspace-switcher';

vi.mock('../src/lib/api', async (actual) => {
	const mod = await actual<typeof import('../src/lib/api')>();
	return {
		...mod,
		listWorkspaces: vi.fn().mockResolvedValue([
			{
				id: 'ws-1',
				name: 'India 2026',
				description: 'Monsoon onset 2026 season',
				created_at: '2026-06-01T00:00:00Z',
				updated_at: '2026-06-01T00:00:00Z',
				untitled: false
			}
		])
	};
});

const workspaces = [
	{ name: 'India 2026', description: 'Monsoon onset 2026 season' },
	{ name: 'Ethiopia 2026', description: 'Kiremt onset 2026 season' },
	{ name: 'Test', description: '' }
];

describe('matchingWorkspaces', () => {
	it('lists every workspace until something is typed', () => {
		expect(matchingWorkspaces(workspaces, '  ')).toEqual(workspaces);
	});

	it('finds a workspace by a word in its description, ignoring case', () => {
		expect(matchingWorkspaces(workspaces, 'kiremt').map((ws) => ws.name)).toEqual([
			'Ethiopia 2026'
		]);
	});

	it('keeps only workspaces that mention every word typed', () => {
		expect(matchingWorkspaces(workspaces, '2026 monsoon').map((ws) => ws.name)).toEqual([
			'India 2026'
		]);
	});
});

describe('WorkspaceSwitcher delete flow', () => {
	it('confirms before deleting the current workspace', async () => {
		const onDelete = vi.fn().mockResolvedValue(undefined);
		render(WorkspaceSwitcher, {
			workspace: { id: 'ws-1', name: 'India 2026', description: '' },
			onDescribe: vi.fn(),
			onStartBlank: vi.fn(),
			onDelete
		});

		await fireEvent.click(screen.getByRole('button', { name: /India 2026/ }));
		await fireEvent.click(screen.getByRole('button', { name: 'Delete workspace' }));
		expect(onDelete).not.toHaveBeenCalled();

		await fireEvent.click(screen.getByRole('button', { name: 'Yes, delete' }));
		expect(onDelete).toHaveBeenCalledOnce();
	});
});
