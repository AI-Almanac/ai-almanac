// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const accountMock = vi.hoisted(() => ({ canBrowseFs: false, canManageData: true }));

vi.mock('../src/lib/account.svelte', () => ({ account: accountMock }));
vi.mock('../src/lib/api', async () => {
	const actual = await vi.importActual<typeof import('../src/lib/api')>('../src/lib/api');
	return {
		...actual,
		getForecastModels: vi.fn(async () => [])
	};
});

import AddSourceDialog from '../src/lib/components/benchmark-setup/AddSourceDialog.svelte';

function openDialog(onClose = () => {}) {
	render(AddSourceDialog, { props: { kind: 'model', regions: [], onClose, onAdded: () => {} } });
}

function pressEscape() {
	return fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
}

describe('adding a model on a local install', () => {
	beforeEach(() => {
		accountMock.canBrowseFs = true;
	});

	it('leaves Escape to the folder picker while it is open', async () => {
		const onClose = vi.fn();
		openDialog(onClose);

		await fireEvent.click(screen.getByText('Browse'));
		await pressEscape();

		expect(onClose).not.toHaveBeenCalled();
	});

	it('closes on Escape when the folder picker is not open', async () => {
		const onClose = vi.fn();
		openDialog(onClose);

		await pressEscape();

		expect(onClose).toHaveBeenCalledOnce();
	});
});

it('adds observations without offering model settings or changing the data kind', () => {
	accountMock.canBrowseFs = true;
	render(AddSourceDialog, {
		props: { kind: 'obs', regions: [], onClose: vi.fn(), onAdded: vi.fn() }
	});
	expect(screen.getByRole('dialog', { name: 'Add observations' })).toBeTruthy();
	expect(screen.getByDisplayValue('RAINFALL')).toBeTruthy();
	expect(screen.queryByLabelText(/Live forecast model/)).toBeNull();
	expect(screen.queryByLabelText('Kind')).toBeNull();
});

describe('adding a model on the shared site', () => {
	beforeEach(() => {
		accountMock.canBrowseFs = false;
	});

	it('asks where the forecasts are before showing a form', () => {
		openDialog();

		expect(screen.getByText('Where are your forecasts?')).toBeTruthy();
		expect(screen.queryByRole('form')).toBeNull();
		expect(screen.queryByLabelText('Name')).toBeNull();
	});

	it('sends private or non-cloud forecasts to a local install', async () => {
		openDialog();

		await fireEvent.click(screen.getByText('Somewhere else, or private'));

		expect(screen.getByText(/uv tool install ai-almanac/)).toBeTruthy();
	});

	it('registers forecasts kept in cloud storage as model forecasts', async () => {
		openDialog();

		await fireEvent.click(screen.getByText('In cloud storage the Almanac can read'));

		expect(screen.getByLabelText('Name')).toBeTruthy();
		expect(screen.queryByLabelText('Kind')).toBeNull();
	});
});

describe('adding a model to an install on your own computer', () => {
	it('goes straight to the form, since any folder can be read', () => {
		accountMock.canBrowseFs = true;

		openDialog();

		expect(screen.getByLabelText('Name')).toBeTruthy();
		expect(screen.queryByText('Where are your forecasts?')).toBeNull();
	});
});
