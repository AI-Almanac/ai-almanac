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

async function interact(page, panel, reads, unit, count) {
	const maps = panel.getByLabel(/ map\./);
	await expect(maps).toHaveCount(count);
	for (let i = 0; i < 3; i++) await expect(maps.nth(i)).toHaveAccessibleName(unit);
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
		const baseline = build !== 'build';
		const compare = button(baseline ? 'Compare onset' : 'Compare');
		const rainfall = page.getByRole('switch', { name: 'Show 7-day accumulated rainfall' });
		if (baseline) await rainfall.check();
		else await expect(rainfall).not.toBeChecked();
		await expect(compare).toBeVisible();
		await settle(page);
		const single = await sample(page);
		await compare.click();
		await expect(panel.getByText('Traditional Climatology')).toBeVisible();
		// The toolbar identifies the older three-map layout before its canvases finish loading.
		const legacy = baseline && (await button('Windows').isVisible());
		if (legacy) await button('Grid').click();
		const count = legacy ? 3 : 4;
		const onset = await interact(page, panel, reads, / map\. .*%/, count);
		await button('Rainfall').click();
		const rain = await interact(page, panel, reads, / map\. .*mm/, count);
		const warm = reads.length;
		if (!legacy) {
			const before = await sample(page);
			await button('Stack').click();
			await settle(page);
			await button('Grid').click();
			await settle(page);
			const after = await sample(page);
			expect(after.canvases).toEqual(before.canvases);
			expect(after.contexts).toEqual(before.contexts);
		}
		for (let i = 0; i < 3; i++) {
			await button(legacy ? 'Windows' : 'Onset windows').click();
			await expect(panel.getByLabel(/^after Jul 6 map\./)).toBeVisible();
			await button(legacy ? 'Forecasts' : 'Onset forecasts').click();
			await expect(panel.getByText('Traditional Climatology')).toBeVisible();
			await button('Rainfall').click();
			await expect(panel.getByLabel(/ map\. .*mm/)).toHaveCount(count);
			await button('Back to single map').click();
			await expect(panel).toHaveCount(0);
			if (!baseline) await expect(rainfall).not.toBeChecked();
			await settle(page);
			const closed = await sample(page);
			expect(closed.canvases).toBe(single.canvases);
			expect(closed.workers).toBe(single.workers);
			if (i < 2) await compare.click();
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

test('the workspace keeps every map between the controls and timeline', async ({ page }) => {
	await page.setViewportSize({ width: 1540, height: 978 });
	const { errors, reads } = await openWorkspace(page, 'build');
	const button = (name) => page.getByRole('button', { name, exact: true });
	const back = button('Back to single map');
	const panel = page.getByRole('region', { name: 'Forecast comparison' });
	const stage = page.locator('.kept-view:not(.away)');
	const timeline = page.getByRole('group', { name: 'Forecast timeline' });
	const files = page.getByRole('heading', { name: 'Files' });
	await button('Compare').click();
	await expect(panel.getByText('Traditional Climatology')).toBeVisible();
	await expect(files).toBeHidden();
	const rain = panel.getByRole('slider', { name: 'Rainfall forecast day' });
	const chance = panel.getByRole('slider', { name: 'Choose forecast period' });
	await expect(rain).toHaveAttribute(
		'aria-valuetext',
		/Jun 9, FuXi .*mm, AIFS .*mm, GraphCast .*mm/
	);
	const dailyReads = () => reads.filter((url) => url.includes('/tp/0/c/'));
	expect(dailyReads()).toHaveLength(3);
	await rain.press('End');
	await expect(chance).toHaveAttribute('aria-valuenow', '4');
	await expect(rain).toHaveAttribute('aria-valuetext', /^Jul 6,/);
	await chance.press('Home');
	await expect(rain).toHaveAttribute('aria-valuenow', '1');
	await button('Map layers').click();
	await panel.getByRole('checkbox', { name: 'Place names' }).uncheck();
	await page.keyboard.press('Escape');
	await expect(button('Map layers')).toBeFocused();
	expect(dailyReads()).toHaveLength(3);
	async function fits(count) {
		await expect(back).toBeInViewport({ ratio: 0.99 });
		await expect(timeline).toBeInViewport({ ratio: 0.99 });
		await expect
			.poll(() => stage.evaluate((el) => el.scrollHeight - el.clientHeight))
			.toBeLessThanOrEqual(1);
		const maps = panel.getByLabel(/ map\./);
		await expect(maps).toHaveCount(count);
		for (const map of await maps.all()) {
			await expect(map).toBeVisible();
			await expect(map).toBeInViewport({ ratio: 0.99 });
		}
	}
	await back.hover();
	await page.mouse.wheel(0, 650);
	await settle(page);
	await fits(4);
	await button('Enlarge comparison map').click();
	await expect(button('Restore grid')).toBeInViewport();
	await button('Restore grid').click();
	await settle(page);
	const firstMap = panel.getByLabel(/ map\./).first();
	const box = await firstMap.boundingBox();
	await firstMap.click({ position: { x: box.width * 0.57, y: box.height * 0.46 } });
	await expect(button('Unpin location')).toBeVisible();
	const point = panel.getByText(/°[NS].*°[EW]/);
	const pinned = await point.innerText();
	await button('Stack').click();
	await settle(page);
	await expect(point).toHaveText(pinned);
	// This forecast has weekly onset chances and daily and weekly model rainfall.
	expect(reads.some((path) => path.includes('/tp_week/0/c/'))).toBe(false);
	await chance.press('End');
	await button('Rainfall').click();
	await expect(panel.getByLabel(/ map\. .*mm/)).toHaveCount(4);
	await expect(chance).toHaveAttribute('aria-valuenow', '4');
	await expect(chance).toHaveAttribute('aria-valuemax', '4');
	await expect(point).toHaveText(pinned);
	await button('By day').click();
	await expect(chance).toHaveAttribute('aria-valuemax', '28');
	await expect(panel.getByLabel(/ map\. .*mm/)).toHaveCount(4);
	await button('Onset forecasts').click();
	await expect(button('By week')).toHaveCount(0);
	await expect(chance).toHaveAttribute('aria-valuenow', '5');
	await chance.press('Home');
	await expect(point).toHaveText(pinned);
	await expect(button('Stack')).toHaveAttribute('aria-pressed', 'true');
	expect(new Set(dailyReads()).size).toBe(dailyReads().length);
	await settle(page);
	const markers = panel.locator('.marker.pinned');
	await expect(markers).toHaveCount(4);
	const x = await markers.evaluateAll((els) => els.map((el) => el.getBoundingClientRect().left));
	expect(Math.max(...x) - Math.min(...x)).toBeLessThan(1);
	const marker = markers.first();
	const origin = await marker.boundingBox();
	const start = { x: origin.x + origin.width / 2, y: origin.y + origin.height / 2 };
	const activeReads = reads.length;
	await page.mouse.move(start.x, start.y);
	await page.mouse.down();
	await page.mouse.move(start.x + 110, start.y + 54, { steps: 12 });
	await page.mouse.up();
	await settle(page);
	const moved = await marker.boundingBox();
	expect(Math.hypot(moved.x - origin.x, moved.y - origin.y)).toBeGreaterThan(2);
	await expect(point).toHaveText(pinned);
	await expect(button('Unpin location')).toBeVisible();
	expect(reads.length).toBe(activeReads);
	await page.mouse.click(moved.x + moved.width / 2, moved.y + moved.height / 2);
	await expect(point).toHaveText(pinned);
	await button('Reset stack orientation').click();
	await settle(page);
	const reset = await marker.boundingBox();
	expect(reset.x).toBeCloseTo(origin.x, 0);
	expect(reset.y).toBeCloseTo(origin.y, 0);
	await settle(page);
	await expect(markers).toHaveCount(4);
	await expect(point).toHaveText(pinned);
	await button('Grid').click();
	await expect(point).toHaveText(pinned);
	await button('Unpin location').click();
	for (const viewport of [
		{ width: 1175, height: 1027 },
		{ width: 828, height: 978 },
		{ width: 844, height: 390 },
		{ width: 390, height: 844 }
	]) {
		await page.setViewportSize(viewport);
		await settle(page);
		await fits(4);
		await button('Stack').click();
		await settle(page);
		await fits(4);
		await button('Onset windows').click();
		await fits(5);
		await button('Grid').click();
		await settle(page);
		await fits(5);
		await button('Onset forecasts').click();
	}
	await page.setViewportSize({ width: 1540, height: 978 });
	await back.click();
	await expect(files).toBeVisible();
	await expect(button('Compare')).toBeVisible();
	const controls = button('Show controls');
	if (await controls.isVisible()) await controls.click();
	const rainfall = page.getByRole('switch', { name: /accumulated rainfall/ });
	const onset = page.getByRole('switch', { name: /Show Chance of/ });
	await expect(rainfall).not.toBeChecked();
	await rainfall.check();
	await onset.uncheck();
	await button('Compare').click();
	await expect(button('Rainfall')).toHaveAttribute('aria-pressed', 'true');
	await button('Onset forecasts').click();
	await expect(panel.getByText('Traditional Climatology')).toBeVisible();
	await back.click();
	await expect(onset).not.toBeChecked();
	await expect(rainfall).toBeChecked();
	expect(errors).toEqual([]);
});

test('dragging the loop boundaries in the stack selects dates without reloading the maps', async ({
	page
}) => {
	await page.setViewportSize({ width: 1175, height: 978 });
	const { errors, reads } = await openWorkspace(page, 'build');
	const button = (name) => page.getByRole('button', { name, exact: true });
	const slider = (name) => page.getByRole('slider', { name, exact: true });
	await button('Compare').click();
	await button('Rainfall').click();
	await button('By day').click();
	await button('Stack').click();
	await expect(page.getByLabel(/ map\. .*mm/)).toHaveCount(4);
	const issued = page.getByRole('combobox', { name: 'Forecast issued' });
	await expect(issued).toHaveValue('2025-06-08');
	await expect(slider('Forecast issued')).toHaveCount(0);
	await expect(button('Loop forecast days')).toHaveCount(0);
	const start = slider('Forecast day loop start');
	const end = slider('Forecast day loop end');
	await expect(start).toHaveAttribute('aria-valuetext', 'Jun 9');
	await expect(end).toHaveAttribute('aria-valuetext', 'Jul 6');
	await settle(page);
	const requests = reads.length;
	const rail = await page.locator('.timeline-rail').boundingBox();
	const step = rail.width / 27;
	for (const [grip, delta] of [
		[end, -21],
		[start, 2]
	]) {
		const { x, y, width, height } = await grip.boundingBox();
		await page.mouse.move(x + width / 2, y + height / 2);
		await page.mouse.down();
		await page.mouse.move(x + width / 2 + delta * step, y + height / 2, { steps: 6 });
		await page.mouse.up();
	}
	await expect(start).toHaveAttribute('aria-valuetext', 'Jun 11');
	await expect(end).toHaveAttribute('aria-valuetext', 'Jun 15');
	await expect(slider('Choose forecast period')).toHaveAttribute('aria-valuenow', '3');
	await button('Grid').click();
	await expect(end).toHaveAttribute('aria-valuetext', 'Jun 15');
	await button('Reset to full rollout').click();
	await expect(start).toHaveAttribute('aria-valuetext', 'Jun 9');
	await expect(end).toHaveAttribute('aria-valuetext', 'Jul 6');
	expect(reads).toHaveLength(requests);
	await issued.selectOption('2025-06-01');
	await expect(start).toHaveAttribute('aria-valuetext', 'Jun 2');
	await expect(end).toHaveAttribute('aria-valuetext', 'Jun 29');
	await button('Back to single map').click();
	await expect(issued).toHaveValue('2025-06-01');
	await expect(slider('Forecast issued')).toHaveCount(0);
	expect(errors).toEqual([]);
});

test('resizing the point panel preserves the pinned forecast and fits the maps', async ({
	page
}) => {
	const { reads, errors } = await openWorkspace(page, 'build');
	const button = (name) => page.getByRole('button', { name, exact: true });
	const panel = page.getByRole('region', { name: 'Forecast comparison' });
	const divider = panel.getByRole('separator', { name: /Resize the point panel/ });
	const chart = panel.getByRole('slider', { name: 'Choose forecast period' });
	const chartWidth = async () => (await chart.boundingBox()).width;
	const interval = page.getByLabel('Playback interval');
	await button('Compare').click();
	await button('View full screen').click();
	await button('Rainfall').click();
	await button('By day').click();
	await expect(interval).toHaveValue('1.5');
	await interval.selectOption({ label: '3 s' });
	await panel.getByLabel(/FuXi map\. .*mm/).click();
	await expect(button('Unpin location')).toBeVisible();
	await button('Stack').click();
	await settle(page);
	const point = panel.getByText(/°[NS].*°[EW]/);
	const pinned = await point.innerText();
	const readings = await chart.getAttribute('aria-valuetext');
	const original = await chartWidth();
	const requests = reads.length;
	const grip = await divider.boundingBox();
	const x = grip.x + grip.width / 2;
	const y = grip.y + grip.height / 2;
	await page.mouse.move(x, y);
	await page.mouse.down();
	await page.mouse.move(x + 180, y, { steps: 8 });
	await page.mouse.up();
	await expect.poll(chartWidth).toBeGreaterThan(original + 170);
	await expect(chart).toHaveAttribute('aria-valuetext', readings);
	await expect(point).toHaveText(pinned);
	await expect(panel.locator('.marker')).toHaveCount(4);
	await button('Grid').click();
	await expect.poll(chartWidth).toBeGreaterThan(original + 170);
	await expect(interval).toHaveValue('3');
	expect(reads).toHaveLength(requests);
	await page.setViewportSize({ width: 830, height: 840 });
	await expect.poll(chartWidth).toBeLessThan(415);
	const clamped = await chartWidth();
	await divider.press('ArrowLeft');
	await expect.poll(chartWidth).toBeLessThan(clamped - 10);
	for (const map of await panel.getByLabel(/ map\./).all())
		await expect(map).toBeInViewport({ ratio: 0.99 });
	await expect(page.getByRole('group', { name: 'Forecast timeline' })).toBeInViewport({
		ratio: 0.99
	});
	await page.setViewportSize({ width: 1600, height: 1000 });
	await divider.press('Home');
	await expect.poll(chartWidth).toBe(original);
	await page.setViewportSize({ width: 600, height: 840 });
	await expect(divider).toBeHidden();
	expect(errors).toEqual([]);
});

test('a short first model leaves later forecasts and the pin available', async ({ page }) => {
	const { errors } = await openWorkspace(page, 'build', { shortFirstModel: true });
	const button = (name) => page.getByRole('button', { name, exact: true });
	const panel = page.getByRole('region', { name: 'Forecast comparison' });
	await button('Compare').click();
	await button('Rainfall').click();
	const first = panel.getByLabel(/FuXi map\. .*mm/);
	await first.click();
	const location = panel.getByText(/°[NS].*°[EW]/);
	const pin = await location.innerText();
	const week = page.getByRole('slider', { name: 'Forecast week', exact: true });
	await week.press('End');
	await expect(panel.getByLabel(/FuXi map\. Unavailable/)).toBeVisible();
	await expect(panel.getByLabel(/AIFS map\. .*mm/)).toBeVisible();
	await expect(panel.getByLabel(/Range map\. —/)).toBeVisible();
	await button('Agreement').click();
	await expect(panel.getByLabel(/Agreement map\. —/)).toBeVisible();
	await week.press('ArrowLeft');
	await expect(first).toBeVisible();
	await expect(panel.getByLabel(/Agreement map\. .* of 3/)).toBeVisible();
	await expect(location).toHaveText(pin);
	expect(errors).toEqual([]);
});

test('raw comparisons offer every available lead and restore the single model’s horizon', async ({
	page
}) => {
	const { errors } = await openWorkspace(page, 'build', { shortFirstModel: true, blended: false });
	const day = page.getByRole('slider', { name: 'Forecast day', exact: true });
	await expect(day).toHaveAttribute('max', '26');
	await page.getByRole('button', { name: 'Compare', exact: true }).click();
	await expect(day).toHaveAttribute('max', '27');
	await expect(day).toBeEnabled();
	await day.press('End');
	await expect(page.getByLabel(/FuXi map\. Unavailable/)).toBeVisible();
	await expect(page.getByLabel(/AIFS map\. .*mm/)).toBeVisible();
	await page.getByRole('button', { name: 'Back to single map' }).click();
	await expect(day).toHaveAttribute('max', '26');
	await expect(day).toHaveValue('26');
	expect(errors).toEqual([]);
});

test('only the enlarged map renders during navigation and playback', async ({ page }) => {
	await page.addInitScript(() => {
		for (const method of ['drawElements', 'drawArrays']) {
			const draw = WebGL2RenderingContext.prototype[method];
			WebGL2RenderingContext.prototype[method] = function (...args) {
				this.canvas.draws = (this.canvas.draws ?? 0) + 1;
				return draw.apply(this, args);
			};
		}
	});
	const { errors } = await openWorkspace(page, 'build');
	const button = (name) => page.getByRole('button', { name, exact: true });
	const panel = page.getByRole('region', { name: 'Forecast comparison' });
	await button('Compare').click();
	const first = panel.getByLabel(/Week-level blend map\. .*%/);
	await first.click();
	const location = panel.getByText(/°[NS].*°[EW]/);
	const samples = () =>
		panel
			.locator('canvas.maplibregl-canvas')
			.evaluateAll((maps) => maps.map((canvas) => [canvas.width, canvas.height, canvas.draws]));
	await button('Contours').click();
	await button('Enlarge comparison map').click();
	await settle(page);
	const visible = panel.getByLabel(/Contours map\. .* of 2/);
	await expect(visible).toBeVisible();
	await visible.click();
	await expect(visible).toHaveAccessibleName(/ of 2/);
	await expect(first).toBeHidden();
	await button('Restore grid').click();
	await expect(first).toBeVisible();
	const pin = await location.innerText();
	await button('Rainfall').click();
	await expect(panel.getByLabel(/ map\. .*mm/)).toHaveCount(3);
	await settle(page);
	const original = await samples();
	expect(original).toHaveLength(4);
	await button('Enlarge comparison map').click();
	await expect.poll(async () => (await samples())[3][0]).toBeGreaterThan(original[3][0]);
	await page.waitForTimeout(500);
	const start = await samples();
	expect(start[0][2]).toBeGreaterThan(0);
	const diagnostic = panel.getByLabel(/Contours map\./);
	await diagnostic.press('+');
	await button('Play the rainfall windows').click();
	await expect(page.getByRole('slider', { name: 'Forecast week', exact: true })).toHaveValue('1');
	await button('Pause the rainfall windows').click();
	const end = await samples();
	expect(end[3][2]).toBeGreaterThan(start[3][2]);
	expect(end.slice(0, 3)).toEqual(start.slice(0, 3));
	await button('Restore grid').click();
	await expect
		.poll(async () =>
			(await samples())
				.slice(0, 3)
				.every(([w, h, n], i) => w === original[i][0] && h === original[i][1] && n > start[i][2])
		)
		.toBe(true);
	await expect(button('Unpin location')).toBeVisible();
	await expect(location).toHaveText(pin);
	expect(errors).toEqual([]);
});

test('leaving a playing comparison pauses it and preserves the enlarged map', async ({ page }) => {
	const { errors } = await openWorkspace(page, 'build', { secondProduct: true });
	const button = (name) => page.getByRole('button', { name, exact: true });
	const products = page.getByRole('navigation', { name: 'Products' });
	await button('Compare').click();
	await button('Rainfall').click();
	await expect(page.getByLabel(/FuXi map\. .*mm/)).toBeVisible();
	await button('Contours').click();
	await button('Enlarge comparison map').click();
	await button('Play the rainfall windows').click();
	await expect(button('Pause the rainfall windows')).toBeVisible();
	await products.getByRole('button', { name: /West Africa/ }).click();
	await expect(page.locator('.kept-view.away [data-forecast-comparison]')).toHaveCount(1);
	await page.keyboard.press('Escape');
	await products.getByRole('button', { name: /East Africa/ }).click();
	await expect(button('Play the rainfall windows')).toBeVisible();
	await expect(button('Restore grid')).toBeVisible();
	expect(errors).toEqual([]);
});

test('stack connectors pass behind the upper map and stay beneath map help', async ({ page }) => {
	await page.setViewportSize({ width: 709, height: 736 });
	await openWorkspace(page, 'build');
	const button = (name) => page.getByRole('button', { name, exact: true });
	await button('Compare').click();
	await button('View full screen').click();
	await button('Stack').click();
	const panel = page.getByRole('region', { name: 'Forecast comparison' });
	await panel.getByRole('combobox', { name: 'Comparison map' }).selectOption('Agreement');
	const guides = panel.locator('.guide');
	await expect(guides).toHaveCount(3);
	await settle(page);

	// Include the normally non-interactive decorations in browser hit testing.
	await page.addStyleTag({
		content: '.stack :is(.marker,.crop,.guide) { pointer-events:auto !important; }'
	});
	const layers = await guides.evaluateAll((lines) =>
		lines.map((line) => {
			const { x, y, width, height } = line.getBoundingClientRect();
			const visibleAt = (fraction) =>
				document.elementFromPoint(x + width / 2, y + fraction * height)?.closest('.guide,.crop');
			return [visibleAt(0.1)?.matches('.crop'), visibleAt(0.9) === line];
		})
	);
	expect(layers).toEqual([
		[true, true],
		[true, true],
		[true, true]
	]);

	await button('How to read the agreement map').click();
	const dialog = panel.getByRole('dialog', { name: 'How to read the agreement map' });
	await expect(dialog).toBeVisible();
	const pin = await panel.locator('.marker').last().boundingBox();
	for (const offset of [0, -18]) {
		const point = { x: pin.x + pin.width / 2, y: pin.y + pin.height / 2 + offset };
		expect(
			await dialog.evaluate((el, p) => el.contains(document.elementFromPoint(p.x, p.y)), point)
		).toBe(true);
	}
});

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
