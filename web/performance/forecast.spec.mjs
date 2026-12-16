import { test, expect } from '@playwright/test';
import { appendFile } from 'node:fs/promises';
import { openWorkspace } from './workspace.mjs';

test.use({
	viewport: { width: 1600, height: 1000 },
	launchOptions: { args: ['--enable-unsafe-swiftshader'] }
});
test.setTimeout(360000);

function observe() {
	const sizes = [];
	const contexts = new WeakSet();
	const stats = { contexts: 0, resets: 0, longTasks: 0, workers: 0 };
	window.Worker = class extends Worker {
		#active = true;
		constructor(...args) {
			super(...args);
			stats.workers++;
		}
		terminate() {
			if (this.#active) stats.workers--;
			this.#active = false;
			super.terminate();
		}
	};
	const prototype = HTMLCanvasElement.prototype;
	const get = prototype.getContext;
	prototype.getContext = function (...args) {
		const ctx = get.apply(this, args);
		if (ctx && !contexts.has(ctx)) {
			stats.contexts++;
			contexts.add(ctx);
		}
		return ctx;
	};
	for (const axis of ['width', 'height']) {
		const descriptor = Object.getOwnPropertyDescriptor(prototype, axis);
		Object.defineProperty(prototype, axis, {
			...descriptor,
			set(value) {
				if (this[axis] === value) stats.resets++;
				descriptor.set.call(this, value);
			}
		});
	}
	new PerformanceObserver((entries) => (stats.longTasks += entries.getEntries().length)).observe({
		type: 'longtask'
	});
	const tick = (now) => {
		sizes.push(now);
		requestAnimationFrame(tick);
	};
	requestAnimationFrame(tick);
	window.sample = () => {
		const frames = sizes.splice(0);
		const intervals = frames
			.slice(1)
			.map((t, i) => t - frames[i])
			.sort((a, b) => a - b);
		return {
			...stats,
			canvases: document.querySelectorAll('canvas').length,
			frames: intervals.length,
			p95: Math.round(intervals[Math.ceil(intervals.length * 0.95) - 1] ?? 0)
		};
	};
}

const sample = (page) => page.evaluate(() => window.sample());
const settle = (page) =>
	page.evaluate(
		() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())))
	);

async function interact(page, panel, reads, unit) {
	const maps = panel.getByLabel(/ map\./);
	await expect(maps).toHaveCount(3);
	await expect(panel.getByLabel(unit)).toHaveCount(3);
	const surface = maps.first();
	await surface.scrollIntoViewIfNeeded();
	const { x, y, width, height } = await surface.boundingBox();
	const cx = x + width / 2,
		cy = y + height / 2;
	await page.mouse.move(cx, cy);
	await settle(page);
	const initial = await sample(page);
	const requests = reads.length;
	const coords = panel.getByText(/°[NS].*°[EW]/);
	const before = await coords.innerText();
	for (const direction of [1, -1, 1]) {
		await page.mouse.move(cx + (direction * width) / 5, cy, { steps: 32 });
	}
	await expect(coords).not.toHaveText(before);
	const hover = await sample(page);
	expect(hover.resets - initial.resets).toBeLessThanOrEqual(2 * initial.canvases);
	await page.mouse.move(cx, cy);
	const zoom = panel.getByText(/^[0-9.]*×$/);
	const previousZoom = await zoom.textContent();
	for (let i = 0; i < 12; i++) await page.mouse.wheel(0, -30);
	await expect(zoom).not.toHaveText(previousZoom);
	await settle(page);
	const zoomed = await coords.innerText();
	await page.mouse.down();
	await page.mouse.move(cx + width / 6, cy + height / 8, { steps: 60 });
	await page.mouse.up();
	await settle(page);
	await page.mouse.move(cx, cy);
	await expect(coords).not.toHaveText(zoomed);
	const end = await sample(page);
	expect(reads.slice(requests)).toEqual([]);
	expect(end.canvases).toEqual(initial.canvases);
	expect(end.contexts - initial.contexts).toBeLessThanOrEqual(initial.canvases);
	// At most one backing-store resize per surface during the entire gesture.
	expect(end.resets - hover.resets).toBeLessThanOrEqual(2 * initial.canvases);
	const start = performance.now();
	const collapse = page.getByRole('button', { name: 'Collapse the products list' });
	await collapse.focus();
	const moving = page.mouse.move(cx + width / 8, cy, { steps: 18 });
	await page.keyboard.press('Enter');
	const expand = page.getByRole('button', { name: /Show the products list/ }).first();
	await expect(expand).toBeVisible();
	const workspace = Math.round(performance.now() - start);
	await moving;
	await expand.click();
	return {
		hover: hover.frames ? `${hover.p95} (${hover.frames})` : 'n/a',
		motion: end.frames ? `${end.p95} (${end.frames})` : 'n/a',
		longTasks: end.longTasks - initial.longTasks,
		resets: end.resets - initial.resets,
		contexts: end.contexts - initial.contexts,
		workspace
	};
}

async function exercise(browser, build) {
	const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
	page.setDefaultTimeout(10000);
	await page.addInitScript(observe);
	try {
		const { reads, errors } = await openWorkspace(page, build);
		const panel = page.getByRole('region', { name: 'Forecast comparison' });
		const button = (name) => page.getByRole('button', { name, exact: true });
		await page.getByRole('switch', { name: 'Show 7-day accumulated rainfall' }).click();
		await expect(button('Compare onset')).toBeVisible();
		await settle(page);
		const single = await sample(page);
		await button('Compare onset').click();
		await expect(panel.getByText('Traditional Climatology')).toBeVisible();
		const onset = await interact(page, panel, reads, / map\. .*%/);
		await button('Grid').click();
		await button('Rainfall').click();
		const rain = await interact(page, panel, reads, / map\. .*mm/);
		const warm = reads.length;
		for (let i = 0; i < 3; i++) {
			await button('Windows').click();
			await expect(panel.getByText('after Jul 6')).toBeVisible();
			await button('Forecasts').click();
			await expect(panel.getByText('Traditional Climatology')).toBeVisible();
			await button('Rainfall').click();
			await expect(panel.getByLabel(/ map\. .*mm/)).toHaveCount(3);
			await button('Back to single map').click();
			await expect(panel).toHaveCount(0);
			await settle(page);
			const closed = await sample(page);
			expect(closed.canvases).toBe(single.canvases);
			expect(closed.workers).toBe(single.workers);
			if (i < 2) await button('Compare onset').click();
		}
		expect(reads.slice(warm)).toEqual([]);
		expect(errors).toEqual([]);
		return { onset, rain };
	} catch (error) {
		console.log((await page.locator('body').innerText()).slice(0, 900));
		throw error;
	} finally {
		await page.close();
	}
}

test('linked forecast comparisons reuse fields and release map resources', async ({ browser }) => {
	const results = {};
	results.candidate = await exercise(browser, 'build');
	if (process.env.BASELINE_BUILD) {
		try {
			results.develop = await exercise(browser, process.env.BASELINE_BUILD);
		} catch (error) {
			console.warn('Baseline unavailable', error);
		}
	}
	const lines = [
		'### Forecast interaction measurements',
		'',
		'Headless Chromium with SwiftShader enabled. Timings and long tasks are diagnostic only.',
		'Hover and pan/zoom show p95 frame intervals in ms with sample counts in parentheses.',
		'',
		'| Build | Fields | Hover | Pan/zoom | Long tasks | Same-size resets | New contexts | Products ms |',
		'|---|---|---:|---:|---:|---:|---:|---:|'
	];
	for (const [build, values] of Object.entries(results))
		for (const [field, v] of Object.entries(values))
			lines.push('| ' + [build, field, ...Object.values(v)].join(' | ') + ' |');
	if (process.env.BASELINE_BUILD && !results.develop)
		lines.push('', 'Develop comparison unavailable. See job log.');
	console.log(lines.join('\n'));
	if (process.env.GITHUB_STEP_SUMMARY)
		await appendFile(process.env.GITHUB_STEP_SUMMARY, lines.join('\n') + '\n');
});
