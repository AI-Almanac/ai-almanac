// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import NewRunMenu from '../src/lib/components/workspace/NewRunMenu.svelte';
import { newRunEntries } from '../src/lib/workspace/new-run-menu';

describe('NewRunMenu', () => {
	it('opens on New, hands back the chosen action and closes', async () => {
		const onChoose = vi.fn();
		render(NewRunMenu, { entries: newRunEntries(true), onChoose });
		expect(screen.queryByRole('menu')).toBeNull();

		await fireEvent.click(screen.getByRole('button', { name: /New/ }));
		expect(screen.queryByRole('link')).toBeNull();
		await fireEvent.click(screen.getByRole('menuitem', { name: 'Add an existing run' }));

		expect(onChoose).toHaveBeenCalledWith('add_existing_run');
		expect(screen.queryByRole('menu')).toBeNull();
	});

	it('closes without choosing when Escape is pressed', async () => {
		const onChoose = vi.fn();
		render(NewRunMenu, { entries: newRunEntries(false), onChoose, compact: true });

		const trigger = screen.getByRole('button', { name: 'New' });
		await fireEvent.click(trigger);
		await fireEvent.keyDown(await screen.findByRole('menu'), { key: 'Escape' });

		expect(screen.queryByRole('menu')).toBeNull();
		expect(document.activeElement).toBe(trigger);
		expect(onChoose).not.toHaveBeenCalled();
	});

	it('moves focus to the first entry on opening and between entries with the arrow keys, Home and End', async () => {
		render(NewRunMenu, { entries: newRunEntries(true), onChoose: vi.fn() });
		await fireEvent.click(screen.getByRole('button', { name: /New/ }));
		const menu = await screen.findByRole('menu');
		const entries = screen.getAllByRole('menuitem');
		await waitFor(() => expect(document.activeElement).toBe(entries[0]));

		await fireEvent.keyDown(menu, { key: 'ArrowDown' });
		expect(document.activeElement).toBe(entries[1]);
		await fireEvent.keyDown(menu, { key: 'End' });
		expect(document.activeElement).toBe(entries.at(-1));
		await fireEvent.keyDown(menu, { key: 'ArrowDown' });
		expect(document.activeElement).toBe(entries[0]);
		await fireEvent.keyDown(menu, { key: 'ArrowUp' });
		expect(document.activeElement).toBe(entries.at(-1));
		await fireEvent.keyDown(menu, { key: 'Home' });
		expect(document.activeElement).toBe(entries[0]);
	});

	it('closes behind Tab, and returns to New after a choice', async () => {
		const onChoose = vi.fn();
		render(NewRunMenu, { entries: newRunEntries(true), onChoose });
		const trigger = screen.getByRole('button', { name: /New/ });

		await fireEvent.click(trigger);
		await fireEvent.keyDown(await screen.findByRole('menu'), { key: 'Tab' });
		expect(screen.queryByRole('menu')).toBeNull();

		await fireEvent.click(trigger);
		await fireEvent.click(await screen.findByRole('menuitem', { name: 'Benchmark' }));
		expect(onChoose).toHaveBeenCalledWith('benchmark_setup');
		expect(document.activeElement).toBe(trigger);
	});
});
