/**
 * Steps through a map's frames on the browser's frame clock. While playing the
 * position moves continuously, so the field layer blends between steps; paused,
 * it always rests on a real step.
 */

export type PlaybackRange = { start: number; end: number };

/** A full selection follows the next rollout's length. Trimmed bounds follow actual lead days. */
export function selectedRange(
	range: PlaybackRange,
	steps: readonly number[]
): PlaybackRange | null {
	if (range.start === 0 && range.end === steps.length - 1) return null;
	return { start: steps[range.start], end: steps[range.end] };
}

export function availableLoop(
	range: PlaybackRange | null,
	steps: readonly number[]
): PlaybackRange | null {
	if (steps.length < 2) return null;
	if (range) {
		const start = steps.findIndex((step) => step >= range.start);
		const end = steps.findLastIndex((step) => step <= range.end);
		if (start >= 0 && start < end) return { start, end };
	}
	return { start: 0, end: steps.length - 1 };
}

/** The position `elapsedMs` later, wrapping from the last step back to the first. */
export function advance(
	position: number,
	elapsedMs: number,
	secondsPerStep: number,
	count: number
): number {
	if (count < 2) return 0;
	return (position + Math.max(0, elapsedMs) / (1000 * secondsPerStep)) % count;
}

/** Hold each real frame, then blend briefly. Never interpolate the last date into the first. */
function heldFrame(progress: number, count: number, secondsPerStep: number): number {
	const step = Math.floor(progress);
	if (step === count - 1) return step;
	const remainingMs = (step + 1 - progress) * secondsPerStep * 1000;
	return step + Math.max(0, 1 - remainingMs / 250);
}

export class Playback {
	position = $state(0);
	playing = $state(false);
	private handle: number | null = null;

	// Labels and comparisons change on the step boundary, even during a map crossfade.
	readonly step = $derived(Math.floor(this.position));

	constructor(private readonly secondsPerStep: () => number) {}

	stop(): void {
		this.playing = false;
		if (this.handle != null) cancelAnimationFrame(this.handle);
		this.handle = null;
		this.position = this.step;
	}

	playFrom(step: number, { start, end }: PlaybackRange): void {
		this.stop();
		if (end <= start) return;
		const count = end - start + 1;
		this.position = step < start || step > end ? start : step;
		this.playing = true;
		let previous = performance.now();
		let progress = this.position - start;
		const tick = (now: number) => {
			if (!this.playing) return;
			const seconds = this.secondsPerStep();
			progress = advance(progress, now - previous, seconds, count);
			this.position = start + heldFrame(progress, count, seconds);
			previous = now;
			this.handle = requestAnimationFrame(tick);
		};
		this.handle = requestAnimationFrame(tick);
	}
}
