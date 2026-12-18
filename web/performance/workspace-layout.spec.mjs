import { OBSCURED_BY_LIGHTBOX } from '../src/lib/figure-lightbox.ts';
import { test, expect } from '@playwright/test';
import { makeSchedule } from '../tests/fixtures/schedules.ts';
import { metricsFor, workspaceJob } from '../tests/fixtures/workspace.ts';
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

function benchmarkFixture(runId) {
	const job = workspaceJob({ id: 'aifs', run_id: runId });
	const grid = {
		job_id: job.id,
		model: 'aifs',
		window: '1-7',
		metric: 'mean_mae',
		lats: [9, 10],
		lons: [38, 39],
		values: [
			[3, 4],
			[5, 6]
		],
		min: 3,
		max: 6,
		unit: 'days'
	};
	return {
		jobs: [job],
		responses: {
			'/jobs/aifs': { ...job, params: {} },
			'/jobs/aifs/metrics': metricsFor('aifs', 'aifs', { '1-7': 4.5 }),
			'/jobs/aifs/grids': { job_id: job.id, grids: [grid] },
			'/jobs/aifs/cell': {
				job_id: job.id,
				model: 'aifs',
				window: '1-7',
				lat: 9,
				lon: 38,
				requested_lat: 9,
				requested_lon: 38,
				metrics: { mean_mae: { model: 3, baseline: 5, delta: -2, unit: 'days' } },
				mae_series: []
			}
		}
	};
}

test('a global forecast reads one tile per extra model on hover and releases comparison maps offstage', async ({
	page
}) => {
	test.setTimeout(90000);
	await page.setViewportSize({ width: 1600, height: 1000 });
	const benchmark = benchmarkFixture('earlier');
	const forecast = workspaceJob({
		id: 'forecast',
		run_id: 'latest',
		job_type: 'forecast',
		models: ['fuxi', 'aifs', 'graphcast'],
		scope: { place: 'Global', years: null, lead_days: null }
	});
	const { reads, errors } = await openWorkspace(page, 'build', {
		globalGrid: true,
		jobs: [forecast, ...benchmark.jobs],
		responses: benchmark.responses
	});
	const button = (name) => page.getByRole('button', { name, exact: true });
	const products = page.getByRole('navigation', { name: 'Products' });
	const visit = (name) => products.getByRole('button', { name }).click();
	const chunks = () => reads.filter((path) => path.includes('/tp/0/c/'));
	const maps = page.locator('.forecast-map canvas.maplibregl-canvas');
	const benchmarkMap = page.locator('.map-root canvas.maplibregl-canvas');
	await expect(button('Compare')).toBeVisible();
	await expect.poll(() => chunks().length).toBe(6);
	await maps.first().hover();
	await expect.poll(() => chunks().length).toBe(8);
	await expect(page.getByRole('tooltip').locator('dd')).toHaveText(['11 mm', '21 mm', '31 mm']);
	expect(chunks().every((path) => path.includes('/tp/0/c/1/'))).toBe(true);
	await visit(/Ethiopia/);
	await expect(benchmarkMap).toBeVisible();
	await visit(/Global/);
	await button('Compare').click();
	await expect(page.getByLabel(/ map\. .*mm/)).toHaveCount(4);
	expect(chunks()).toHaveLength(20);
	await visit(/Ethiopia/);
	await expect(benchmarkMap).toBeVisible();
	await expect(maps).toHaveCount(1);
	await visit(/Global/);
	await expect(page.getByLabel(/ map\. .*mm/)).toHaveCount(4);
	expect(chunks()).toHaveLength(20);
	expect(errors).toEqual([]);
});

test('the benchmark map resizes and closes the topmost view on Escape', async ({ page }) => {
	const { errors } = await openWorkspace(page, 'build', benchmarkFixture('latest'));
	const map = page.locator('.map-root:visible').first();
	const canvas = map.locator('canvas.maplibregl-canvas');
	async function expectSized() {
		await map.evaluate(async (node) => {
			await Promise.all(node.getAnimations().map((animation) => animation.finished));
		});
		await expect
			.poll(() =>
				canvas.evaluate((el) => {
					const stage = el.closest('.map-stage');
					return Math.max(
						Math.abs(stage.clientWidth - el.width / devicePixelRatio),
						Math.abs(stage.clientHeight - el.height / devicePixelRatio)
					);
				})
			)
			.toBeLessThanOrEqual(1);
	}
	await expect(canvas).toBeVisible();
	await expectSized();
	await map.getByRole('button', { name: 'Expand map' }).click();
	await expect(map).toHaveClass(/fullscreen/);
	await expectSized();
	await canvas.click();
	const inspector = page.getByRole('dialog', { name: 'Grid cell metrics' });
	await expect(inspector).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(inspector).toBeHidden();
	await expect(map).toHaveClass(/fullscreen/);
	// Simulate the native modal over the map. The FigureLightbox test covers its class wiring.
	await map.evaluate((node, obscured) => {
		const dialog = document.createElement('dialog');
		dialog.setAttribute('aria-label', 'Figure preview');
		node.classList.add(obscured);
		dialog.onclose = () => {
			node.classList.remove(obscured);
			dialog.remove();
		};
		document.body.append(dialog);
		dialog.showModal();
	}, OBSCURED_BY_LIGHTBOX);
	await page.keyboard.press('Escape');
	await expect(map).not.toHaveClass(new RegExp(OBSCURED_BY_LIGHTBOX));
	await expect(map).toHaveClass(/fullscreen/);
	await page.keyboard.press('Escape');
	await expect(map).not.toHaveClass(/fullscreen/);
	await expectSized();
	expect(errors).toEqual([]);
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
