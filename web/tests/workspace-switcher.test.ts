import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import { listWorkspaces } from '../src/lib/api';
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

describe('WorkspaceSwitcher triage metadata', () => {
	it('renders study area, season badge with phase class, run counts, and failed badge', async () => {
		vi.mocked(listWorkspaces).mockResolvedValueOnce([
			{
				id: 'ws-1',
				name: 'India 2026',
				description: 'Monsoon onset 2026 season',
				created_at: '2026-06-01T00:00:00Z',
				updated_at: '2026-06-01T00:00:00Z',
				untitled: false,
				study_area: 'India',
				season_badge: 'In season · wk 2',
				season_phase: 'in_season',
				run_count: 3,
				failed_run_count: 1
			},
			{
				id: 'ws-2',
				name: 'Ethiopia 2026',
				description: '',
				created_at: '2026-06-01T00:00:00Z',
				updated_at: '2026-06-01T00:00:00Z',
				untitled: false,
				study_area: 'Ethiopia',
				season_badge: 'Kiremt 2026 · Upcoming',
				season_phase: 'upcoming',
				run_count: 1,
				failed_run_count: 0
			}
		]);

		render(WorkspaceSwitcher, {
			workspace: { id: 'ws-1', name: 'India 2026', description: '' },
			onDescribe: vi.fn(),
			onStartBlank: vi.fn()
		});

		await fireEvent.click(screen.getByRole('button', { name: /India 2026/ }));

		const indiaChip = await screen.findByText('India');
		expect(indiaChip.classList.contains('meta-chip')).toBe(true);
		const inSeasonBadge = screen.getByText('In season · wk 2');
		expect(inSeasonBadge.classList.contains('meta-chip')).toBe(true);
		expect(inSeasonBadge.classList.contains('phase-in_season')).toBe(true);
		expect(screen.getByText('3 runs').classList.contains('meta-count')).toBe(true);
		const failedBadge = screen.getByText('1 failed');
		expect(failedBadge.classList.contains('meta-chip')).toBe(true);
		expect(failedBadge.classList.contains('failed')).toBe(true);

		expect(screen.getByText('Ethiopia').classList.contains('meta-chip')).toBe(true);
		const upcomingBadge = screen.getByText('Kiremt 2026 · Upcoming');
		expect(upcomingBadge.classList.contains('meta-chip')).toBe(true);
		expect(upcomingBadge.classList.contains('phase-upcoming')).toBe(true);
		expect(screen.getByText('1 run').classList.contains('meta-count')).toBe(true);
		expect(screen.queryByText('0 failed')).toBeNull();
	});

	it('omits the metadata row when a workspace has no triage fields set', async () => {
		vi.mocked(listWorkspaces).mockResolvedValueOnce([
			{
				id: 'ws-empty',
				name: 'Scratch',
				description: '',
				created_at: '2026-06-01T00:00:00Z',
				updated_at: '2026-06-01T00:00:00Z',
				untitled: false,
				study_area: null,
				season_badge: null,
				season_phase: null,
				run_count: 0,
				failed_run_count: 0
			}
		]);

		const { container } = render(WorkspaceSwitcher, {
			workspace: { id: 'ws-empty', name: 'Scratch', description: '' },
			onDescribe: vi.fn(),
			onStartBlank: vi.fn()
		});

		await fireEvent.click(screen.getByRole('button', { name: /Scratch/ }));
		await screen.findByRole('link', { name: 'Scratch' });
		expect(container.querySelector('.ws-meta')).toBeNull();
	});
});
