// @vitest-environment jsdom
import { expect, it, vi } from 'vitest';
import { autoUpdate } from 'svelte-floating-ui/dom';
import { placePopover } from '../src/lib/workspace/overlay';

vi.mock('svelte-floating-ui/dom', () => ({ autoUpdate: vi.fn() }));

it('positions a popover when its opener binds and releases old observers', () => {
	const first = document.createElement('button');
	const second = document.createElement('button');
	const panel = document.createElement('div');
	const stopFirst = vi.fn();
	const stopSecond = vi.fn();
	vi.mocked(autoUpdate).mockReturnValueOnce(stopFirst).mockReturnValueOnce(stopSecond);
	const action = placePopover(panel, null);
	expect(autoUpdate).not.toHaveBeenCalled();
	action.update(first);
	expect(autoUpdate).toHaveBeenCalledWith(first, panel, expect.any(Function));
	action.update(second);
	expect(stopFirst).toHaveBeenCalledOnce();
	expect(autoUpdate).toHaveBeenCalledWith(second, panel, expect.any(Function));
	action.destroy();
	expect(stopSecond).toHaveBeenCalledOnce();
});
