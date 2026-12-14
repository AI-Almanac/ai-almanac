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
	count: number
): number {
	if (count < 2) return 0;
	const span = count - 1;
	return (((position + (elapsedMs / 1000) * stepsPerSecond) % span) + span) % span;
}

export class Playback {
	position = $state(0);
	playing = $state(false);
	private handle: number | null = null;

	private readonly rate: () => number;

	constructor(
		private readonly count: () => number,
		stepsPerSecond: number | (() => number) = 2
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
		const tick = (now: number) => {
			if (!this.playing) return;
			this.position = advance(this.position, now - previous, this.rate(), this.count());
			previous = now;
			this.handle = requestAnimationFrame(tick);
		};
		this.handle = requestAnimationFrame(tick);
	}
}
