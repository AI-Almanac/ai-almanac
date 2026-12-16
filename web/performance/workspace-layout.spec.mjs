import { test, expect } from '@playwright/test';
import { makeSchedule } from '../tests/fixtures/schedules.ts';
import { openWorkspace } from './workspace.mjs';

test.use({ launchOptions: { args: ['--enable-unsafe-swiftshader'] } });

const schedule = makeSchedule({
	workspace_id: 'sample',
	name: 'Kiremt 2027 · West Shewa and South West Shewa · Monday outlook',
	status: 'paused',
	blend_id: null,
	model_source_ids: ['aifs', 'fuxi'],
	cadence_kind: 'weekly',
	cadence_weekdays: [0],
	cadence_description: 'Weekly (Mon), 45-day forecast',
	last_job_id: null,
	last_run_issue_date: null,
	season_year: 2027,
	start_date: '2027-05-01',
	end_date: '2027-07-31',
	next_issue_date: '2027-05-03',
	next_due_at: '2027-05-03T04:00:00Z'
});

test('a long schedule stays readable and editable inside the workspace', async ({ page }) => {
	await page.setViewportSize({ width: 1280, height: 720 });
	const { errors } = await openWorkspace(page, 'build', { schedules: [schedule] });
	const products = page.getByRole('navigation', { name: 'Products' });
	const title = products.getByText(schedule.name, { exact: true });
	await expect(title).toBeVisible();
	expect(
		await title.evaluate(
			(el) => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight
		)
	).toBe(true);

	for (const width of [768, 320]) {
		await page.setViewportSize({ width, height: 710 });
		const picker = page.getByRole('combobox', { name: 'Switch product' });
		await picker.selectOption({ label: schedule.name });
		const stage = page.locator('.stage');
		const days = stage.getByRole('group', { name: 'Issue days' }).getByRole('button');
		await expect(days).toHaveCount(7);
		const positions = await days.evaluateAll((items) =>
			items.map((item) => item.getBoundingClientRect().top)
		);
		expect(new Set(positions).size).toBe(1);
		const day = width === 768 ? days.last() : days.first();
		await day.click();
		await expect(day).toHaveAttribute('aria-pressed', 'true');
		const save = stage.getByRole('button', { name: 'Save changes' });
		await save.scrollIntoViewIfNeeded();
		await expect(save).toBeInViewport({ ratio: 1 });
		const bounds = await stage.boundingBox();
		const button = await save.boundingBox();
		expect(button.y).toBeGreaterThanOrEqual(bounds.y);
		expect(button.y + button.height).toBeLessThanOrEqual(bounds.y + bounds.height);
		expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
	}
	expect(errors).toEqual([]);
});
