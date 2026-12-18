import { markerPosition, stackPerspective, wrap, type Point } from './viewport';

export type Orientation = { yaw: number; pitch: number };

export function rotate(start: Orientation, yaw: number, pitch: number): Orientation {
	return { yaw: wrap(start.yaw + yaw), pitch: Math.max(38, Math.min(82, start.pitch + pitch)) };
}

const radians = (degrees: number) => (degrees * Math.PI) / 180;

/** Rotate the rendered maps as parallel planes under an orthographic camera.
 * A shared projection keeps the pins vertically aligned without redrawing the maps. */
export function stackProjection(
	{ width, height, gap }: { width: number; height: number; gap: number },
	count: number,
	basePitch: number,
	angle: Orientation
) {
	const { inset, compression } = stackPerspective(basePitch);
	const yaw = radians(angle.yaw);
	const pitch = radians(angle.pitch);
	// Lift the map out of its starting tilt, turn around its normal, then tilt the stack.
	const a = Math.cos(yaw);
	const b = -Math.sin(yaw) * Math.cos(pitch);
	const c = Math.sin(yaw) / compression;
	const d = (a * Math.cos(pitch)) / compression;
	function project(x: number, y: number) {
		return { x: a * x + c * y, y: b * x + d * y };
	}

	const corners = [-1, 1].flatMap((side) => [
		project(side * width * (0.5 - inset), -height / 2),
		project((side * width) / 2, height / 2)
	]);
	const xs = corners.map((p) => p.x);
	const ys = corners.map((p) => p.y);
	const left = Math.min(...xs),
		right = Math.max(...xs);
	const top = Math.min(...ys),
		bottom = Math.max(...ys);
	const row = height + gap;
	// Keep enough of each forecast exposed to compare it with its neighbors.
	const separation = Math.max(
		(row * Math.sin(pitch)) / Math.sin(radians(basePitch)),
		(bottom - top) * 0.7
	);
	const scale = Math.min(
		1,
		width / (right - left),
		(height + row * (count - 1)) / (bottom - top + separation * (count - 1))
	);
	const step = scale * separation;
	const dx = (-scale * (left + right)) / 2;
	const dy = (-scale * (top + bottom)) / 2;
	const matrix = [a, b, c, d].map((value) => value * scale);
	const determinant = a * d - b * c;

	function offset(index: number) {
		return (index - (count - 1) / 2) * (step - row);
	}
	function marker(point: Point) {
		const p = project((point.x - 0.5) * width, (point.y - 0.5) * height);
		return { x: 0.5 + (dx + p.x * scale) / width, y: 0.5 + (dy + p.y * scale) / height };
	}
	// The pin is drawn above overlapping layers. Keep its exact location on a repeat tap.
	function onPin(point: Point, pin: Point) {
		const dx = point.x - pin.x * width;
		const dy = point.y - pin.y * height - offset(0);
		const rowIndex = Math.round(dy / step);
		return rowIndex >= 0 && rowIndex < count && Math.hypot(dx, dy - rowIndex * step) <= 0.41;
	}
	// Invert the same projection for pointer hits, starting with the topmost layer.
	function hit(point: Point) {
		const x = (point.x - width / 2 - dx) / scale;
		for (let i = 0; i < count; i++) {
			const y = (point.y - height / 2 - i * row - offset(i) - dy) / scale;
			const local = {
				x: width / 2 + (d * x - c * y) / determinant,
				y: height / 2 + (a * y - b * x) / determinant
			};
			const result = markerPosition(local, width, height, inset);
			if (result) return result;
		}
		return null;
	}
	return {
		transform: `translate(${dx}rem,${dy}rem) matrix(${matrix.join(',')},0,0)`,
		captionOffset: (scale * (right - left) - width) / 2,
		offset,
		marker,
		hit,
		onPin,
		step
	};
}
