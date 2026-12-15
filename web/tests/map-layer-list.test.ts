// @vitest-environment jsdom
import { createRawSnippet } from 'svelte';
import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

import MapLayerList, { type LayerRow } from '../src/lib/components/map-layers/MapLayerList.svelte';

const settings = createRawSnippet((id: () => string) => ({
	render: () => `<p>Settings for ${id()}</p>`
}));

const layers: LayerRow[] = [
	{ id: 'onset', label: 'Chance of onset', summary: 'By window', visible: true },
	{ id: 'rainfall', label: '7-day accumulated rainfall', summary: 'FuXi', visible: false }
];

function renderList(open: string | null = null) {
	const onToggle = vi.fn();
	const onOpen = vi.fn();
	render(MapLayerList, { props: { layers, open, onToggle, onOpen, settings } });
	return { onToggle, onOpen };
}

describe('MapLayerList', () => {
	it('shows only the open layer’s settings', () => {
		renderList('onset');

		expect(screen.getByText('Settings for onset')).toBeTruthy();
		expect(screen.queryByText('Settings for rainfall')).toBeNull();
		expect(screen.getByRole('button', { name: /Chance of onset/ })).toHaveProperty(
			'ariaExpanded',
			'true'
		);
	});

	it('opens a layer when it is switched on, and only reports switching it off', async () => {
		const { onToggle, onOpen } = renderList();

		await fireEvent.click(screen.getByRole('switch', { name: 'Show 7-day accumulated rainfall' }));
		expect(onToggle).toHaveBeenCalledWith('rainfall', true);
		expect(onOpen).toHaveBeenCalledWith('rainfall');

		onOpen.mockClear();
		await fireEvent.click(screen.getByRole('switch', { name: 'Show Chance of onset' }));
		expect(onToggle).toHaveBeenCalledWith('onset', false);
		expect(onOpen).not.toHaveBeenCalled();
	});

	it('closes an open layer when its name is chosen again', async () => {
		const { onOpen } = renderList('onset');

		await fireEvent.click(screen.getByRole('button', { name: /Chance of onset/ }));
		expect(onOpen).toHaveBeenCalledWith(null);
	});
});
