// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return {
		...actual,
		fsQuickPaths: vi.fn(async () => []),
		fsList: vi.fn(async (path: string) => ({
			path: path || '/data',
			parent: path ? '/data' : null,
			entries: path ? [] : [{ name: 'forecasts', kind: 'dir', size: null, is_hidden: false }]
		}))
	};
});

import FilePicker from '../src/lib/FilePicker.svelte';

describe('choosing a folder', () => {
	it('still closes on Escape after clicking into a folder', async () => {
		const onclose = vi.fn();
		render(FilePicker, { props: { open: true, onclose, onselect: () => {} } });

		const folder = (await screen.findByText('forecasts')).closest('button')!;
		folder.focus();
		await fireEvent.click(folder);
		await waitFor(() => expect(screen.getByText('Empty directory.')).toBeTruthy());
		await fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });

		expect(onclose).toHaveBeenCalledOnce();
	});
});
