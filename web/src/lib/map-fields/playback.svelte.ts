/**
 * Steps through a map's frames on the browser's frame clock. While playing the
 * position moves continuously, so the field layer blends between steps; paused,
 * it always rests on a real step.
 */

/** The position `elapsedMs` later, wrapping from the last step back to the first. */
export function advance(
	position: number,
	elapsedMs: number,
	stepsPerSecond: number,
	count: number,
	holdLast = false
): number {
	if (count < 2) return 0;
	const span = holdLast ? count : count - 1;
	return (((position + (elapsedMs / 1000) * stepsPerSecond) % span) + span) % span;
}

/** Hold each real frame, then blend briefly. Never interpolate the last date into the first. */
function heldFrame(progress: number, count: number, transitionShare: number): number {
	const step = Math.floor(progress);
	if (step === count - 1) return step;
	const remaining = step + 1 - progress;
	return step + Math.max(0, 1 - remaining / transitionShare);
}

export class Playback {
	position = $state(0);
	playing = $state(false);
	private handle: number | null = null;

	private readonly rate: () => number;

	constructor(
		private readonly count: () => number,
		stepsPerSecond: number | (() => number) = 2,
		private readonly transitionMs = 0
	) {
		this.rate = typeof stepsPerSecond === 'number' ? () => stepsPerSecond : stepsPerSecond;
	}

	/** The step to draw: fractional while playing, whole when paused. */
	get frame(): number {
		return this.playing ? this.position : Math.round(this.position);
	}

	seek(step: number): void {
		this.position = Math.min(Math.max(Math.round(step), 0), Math.max(this.count() - 1, 0));
	}

	toggle(): void {
		if (this.playing) this.stop();
		else this.play();
	}

	stop(): void {
		this.playing = false;
		if (this.handle != null) cancelAnimationFrame(this.handle);
		this.handle = null;
		this.position = Math.round(this.position);
	}

	private play(): void {
		if (this.count() < 2) return;
		this.playing = true;
		let previous = performance.now();
		let progress = this.position;
		const tick = (now: number) => {
			if (!this.playing) return;
			const count = this.count();
			const rate = this.rate();
			progress = advance(progress, now - previous, rate, count, this.transitionMs > 0);
			this.position = this.transitionMs
				? heldFrame(progress, count, Math.min(1, (this.transitionMs * rate) / 1000))
				: progress;
			previous = now;
			this.handle = requestAnimationFrame(tick);
		};
		this.handle = requestAnimationFrame(tick);
	}
}
