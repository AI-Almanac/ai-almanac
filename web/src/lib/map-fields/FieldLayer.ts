/**
 * Draws a map store's frames on a MapLibre map with WebGL2.
 *
 * Every pixel works out its own latitude and longitude, samples the integer codes
 * around it, decodes them and only then colours the result. So smoothing blends
 * values, never colours, and never takes a value from a missing or muted cell.
 * Muted cells (an onset that has already passed) draw in one flat colour.
 * Smoothed, the field ends at an area outline when it has one (a country's
 * border) and at its cells' edges when it does not.
 * The same shader runs under Web Mercator and the globe (MapLibre's projectTile).
 */
import * as maplibregl from 'maplibre-gl';
import type { CustomLayerInterface, CustomRenderMethodInput } from 'maplibre-gl';
import { fieldExtent, type AreaMask } from './areaMask';
import { codeTop, wrapsLongitude, type FieldFrames } from './fieldStore';

const MESH_DIVISIONS = 64;
// Fine enough that a colour class edge falls within a fraction of a unit.
const RAMP_TEXELS = 1024;

const FRAGMENT = `#version 300 es
precision highp float;
precision highp usampler2DArray;
uniform usampler2DArray u_codes;
uniform usampler2DArray u_muted;
uniform bool u_hasMuted;
uniform vec4 u_mutedColour; // premultiplied
uniform sampler2D u_ramp;
uniform sampler2D u_area;      // coverage of the area outline, row 0 north
uniform bool u_clipToArea;
uniform vec4 u_areaBounds;     // west, south, east, north
uniform vec4 u_grid;      // lon0, lat0, dlon, dlat
uniform ivec2 u_size;     // nx, ny
uniform bool u_wrap;      // the columns go once round the globe
uniform float u_frameA, u_frameB, u_mix;
uniform float u_top, u_min, u_max;
uniform bool u_sqrt, u_smooth;
uniform float u_scaleMin, u_scaleMax, u_fadeBelow, u_opacity;
in vec2 v_merc;
out vec4 fragColor;
const float PI = 3.141592653589793;

float decode(uint c) {
  float u = (float(c) - 1.0) / (u_top - 1.0);
  return u_min + (u_sqrt ? u * u : u) * (u_max - u_min);
}

// On a grid round the globe, a column past either end is the one at the other end.
ivec2 wrapColumn(ivec2 ij) {
  int n = u_size.x;
  return u_wrap ? ivec2(ij.x - n * int(floor(float(ij.x) / float(n))), ij.y) : ij;
}

uint codeAt(ivec2 ij, float layer) {
  bool inside = all(greaterThanEqual(ij, ivec2(0))) && all(lessThan(ij, u_size));
  return inside ? texelFetch(u_codes, ivec3(ij, int(layer)), 0).r : 0u;
}

// One cell's weighted share of a sample: (value · w, w, 0) where it shows its value,
// (0, 0, w) where it is muted, and nothing where it has no data.
vec3 cell(ivec2 cellIndex, float layer, float w) {
  ivec2 ij = wrapColumn(cellIndex);
  uint c = codeAt(ij, layer);
  if (c == 0u) return vec3(0.0);
  if (u_hasMuted && texelFetch(u_muted, ivec3(ij, int(layer)), 0).r != 0u) return vec3(0.0, 0.0, w);
  return vec3(decode(c) * w, w, 0.0);
}

vec3 nearest(vec2 p, float layer) { return cell(ivec2(floor(p + 0.5)), layer, 1.0); }

vec3 bilinear(vec2 p, float layer) {
  ivec2 i = ivec2(floor(p));
  vec2 f = fract(p);
  return cell(i, layer, (1.0 - f.x) * (1.0 - f.y)) + cell(i + ivec2(1, 0), layer, f.x * (1.0 - f.y))
       + cell(i + ivec2(0, 1), layer, (1.0 - f.x) * f.y) + cell(i + ivec2(1, 1), layer, f.x * f.y);
}

vec3 field(vec2 p, float layer) { return u_smooth ? bilinear(p, layer) : nearest(p, layer); }

// A soft step at the halfway point: smoothed, muted and live cells blend instead of stepping.
float threshold(float share) { return u_smooth ? smoothstep(0.35, 0.65, share) : step(0.5, share); }

float areaCoverage(float lon, float lat) {
  vec4 b = u_areaBounds;
  return texture(u_area, vec2((lon - b.x) / (b.z - b.x), (b.w - lat) / (b.w - b.y))).r;
}

void main() {
  float lon = v_merc.x * 360.0 - 180.0;
  float lat = degrees(atan(sinh(PI * (1.0 - 2.0 * v_merc.y))));
  vec2 p = vec2((lon - u_grid.x) / u_grid.z, (lat - u_grid.y) / u_grid.w);
  vec3 a = field(p, u_frameA);
  vec3 b = field(p, u_frameB);
  // A frame with no data here (a short rollout's last days) holds the one before it.
  vec3 s = b.y + b.z == 0.0 ? a : mix(a, b, u_mix);
  float coverage = s.y + s.z;
  // Values only ever come from cells with data. Clipped to an area, the field
  // reaches out to the nearest cells to fill it; otherwise it stops at its cells.
  vec3 own = nearest(p, u_frameA);
  float inCells = own.y + own.z > 0.0 ? 1.0 : 0.0;
  float edge = u_clipToArea ? (coverage > 0.0 ? areaCoverage(lon, lat) : 0.0) : inCells;
  if (edge <= 0.0) discard;
  float muted = s.y > 0.0 ? threshold(s.z / coverage) : 1.0;
  vec4 live = vec4(0.0);
  if (s.y > 0.0) {
    float value = s.x / s.y;
    float t = clamp((value - u_scaleMin) / (u_scaleMax - u_scaleMin), 0.0, 1.0);
    vec4 colour = texture(u_ramp, vec2(t, 0.5));
    float alpha = u_fadeBelow > 0.0 ? smoothstep(0.9 * u_fadeBelow, u_fadeBelow, value) : 1.0;
    live = vec4(colour.rgb, 1.0) * alpha * u_opacity;
  }
  fragColor = mix(live, u_mutedColour, muted) * edge;
}`;

function vertexSource(shaderData: CustomRenderMethodInput['shaderData']): string {
	return `#version 300 es
${shaderData.vertexShaderPrelude}
${shaderData.define}
in vec2 a_merc;
uniform float u_worldOffset; // which copy of the world, in whole widths
out vec2 v_merc;
void main() {
  v_merc = a_merc;
  gl_Position = projectTile(a_merc + vec2(u_worldOffset, 0.0));
}`;
}

function compile(gl: WebGL2RenderingContext, type: number, source: string): WebGLShader {
	const shader = gl.createShader(type)!;
	gl.shaderSource(shader, source);
	gl.compileShader(shader);
	if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
		throw new Error(gl.getShaderInfoLog(shader) ?? 'The map layer could not be drawn.');
	}
	return shader;
}

function link(gl: WebGL2RenderingContext, vertex: string): WebGLProgram {
	const program = gl.createProgram()!;
	const shaders = [
		compile(gl, gl.VERTEX_SHADER, vertex),
		compile(gl, gl.FRAGMENT_SHADER, FRAGMENT)
	];
	shaders.forEach((shader) => gl.attachShader(program, shader));
	gl.linkProgram(program);
	// A linked program keeps its own copy; the shader objects are no longer needed.
	shaders.forEach((shader) => gl.deleteShader(shader));
	if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
		throw new Error(gl.getProgramInfoLog(program) ?? 'The map layer could not be drawn.');
	}
	return program;
}

function sameGridExtent(a: FieldFrames['grid'], b: FieldFrames['grid']): boolean {
	return (
		a.lon0 === b.lon0 &&
		a.lat0 === b.lat0 &&
		a.dlon === b.dlon &&
		a.dlat === b.dlat &&
		a.nx === b.nx &&
		a.ny === b.ny
	);
}

/** A subdivided quad over the field's extent (one whole world for a grid round the
 * globe), in Web Mercator [0, 1] coordinates, fine enough for the globe to bend it. */
export function gridMesh(frames: FieldFrames): Float32Array {
	const { west, east, south, north } = fieldExtent(frames.grid);
	const corner = (i: number, j: number) => {
		const m = maplibregl.MercatorCoordinate.fromLngLat([
			west + ((east - west) * i) / MESH_DIVISIONS,
			south + ((north - south) * j) / MESH_DIVISIONS
		]);
		return [m.x, m.y];
	};
	const out: number[] = [];
	for (let j = 0; j < MESH_DIVISIONS; j++) {
		for (let i = 0; i < MESH_DIVISIONS; i++) {
			const [a, b, c, d] = [corner(i, j), corner(i + 1, j), corner(i, j + 1), corner(i + 1, j + 1)];
			out.push(...a, ...b, ...c, ...b, ...d, ...c);
		}
	}
	return new Float32Array(out);
}

/** The red, green and blue bytes of a `#rrggbb` or `rgb(r, g, b)` colour. */
export function colourBytes(css: string): [number, number, number] {
	const hex = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(css.trim());
	const rgb = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(css.trim());
	if (hex) return [1, 2, 3].map((k) => parseInt(hex[k], 16)) as [number, number, number];
	if (rgb) return [1, 2, 3].map((k) => Number(rgb[k])) as [number, number, number];
	throw new Error(`The map colour "${css}" is not a hex or rgb() colour`);
}

function rampPixels(colourAt: (t: number) => string): Uint8Array {
	const pixels = new Uint8Array(RAMP_TEXELS * 4);
	for (let i = 0; i < RAMP_TEXELS; i++)
		pixels.set([...colourBytes(colourAt(i / (RAMP_TEXELS - 1))), 255], i * 4);
	return pixels;
}

export type FieldView = {
	/** Step index; a fraction blends the two steps either side (playback). */
	frame: number;
	smooth: boolean;
	scaleMin: number;
	scaleMax: number;
	/** Values below this are not drawn, softened only just under it; 0 draws everything. */
	fadeBelow: number;
	opacity: number;
	/** How muted cells are drawn; without it they draw nothing. */
	muted?: { colour: string; opacity: number };
};

/** A colour as premultiplied RGBA in 0..1, the form the shader blends. */
function premultiplied(colour: string, opacity: number): [number, number, number, number] {
	const [r, g, b] = colourBytes(colour);
	return [(r / 255) * opacity, (g / 255) * opacity, (b / 255) * opacity, opacity];
}

export class FieldLayer implements CustomLayerInterface {
	readonly type = 'custom' as const;
	readonly renderingMode = '2d' as const;
	private view: FieldView;
	private map?: maplibregl.Map;
	private gl?: WebGL2RenderingContext;
	private programs = new Map<string, WebGLProgram>();
	private codes?: WebGLTexture;
	private muted?: WebGLTexture;
	private area?: WebGLTexture;
	private areaMask: AreaMask | null = null;
	private ramp?: WebGLTexture;
	private mesh?: WebGLBuffer;
	private vertexCount = 0;

	constructor(
		readonly id: string,
		private frames: FieldFrames,
		private colourAt: (t: number) => string,
		view: FieldView
	) {
		this.view = view;
	}

	setView(view: Partial<FieldView>): void {
		this.view = { ...this.view, ...view };
		this.map?.triggerRepaint();
	}

	/** Show another issue date or variable on the same grid without re-adding the layer. */
	setFrames(frames: FieldFrames): void {
		const sameExtent = sameGridExtent(this.frames.grid, frames.grid);
		this.frames = frames;
		if (this.gl) {
			this.uploadCodes(this.gl);
			this.uploadMuted(this.gl);
			if (!sameExtent) this.uploadMesh(this.gl);
		}
		this.map?.triggerRepaint();
	}

	/** Clip the smoothed field to an area outline, or to its own cells with null. */
	setArea(mask: AreaMask | null): void {
		this.areaMask = mask;
		if (this.gl) this.uploadArea(this.gl);
		this.map?.triggerRepaint();
	}

	/** Recolour without re-adding the layer (e.g. a reversed ramp). */
	setRamp(colourAt: (t: number) => string): void {
		this.colourAt = colourAt;
		if (this.gl) this.uploadRamp(this.gl);
		this.map?.triggerRepaint();
	}

	onAdd(map: maplibregl.Map, gl: WebGL2RenderingContext): void {
		this.map = map;
		this.gl = gl;
		this.codes = gl.createTexture()!;
		this.muted = gl.createTexture()!;
		this.area = gl.createTexture()!;
		this.mesh = gl.createBuffer()!;
		this.ramp = gl.createTexture()!;
		this.uploadCodes(gl);
		this.uploadMuted(gl);
		this.uploadMesh(gl);
		this.uploadArea(gl);
		this.uploadRamp(gl);
	}

	/** The area's coverage, filtered so the clipped edge is antialiased; one empty texel without one. */
	private uploadArea(gl: WebGL2RenderingContext): void {
		const mask = this.areaMask;
		gl.bindTexture(gl.TEXTURE_2D, this.area!);
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
		gl.texImage2D(
			gl.TEXTURE_2D,
			0,
			gl.R8,
			mask?.width ?? 1,
			mask?.height ?? 1,
			0,
			gl.RED,
			gl.UNSIGNED_BYTE,
			mask?.coverage ?? new Uint8Array(1)
		);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
	}

	private uploadRamp(gl: WebGL2RenderingContext): void {
		gl.bindTexture(gl.TEXTURE_2D, this.ramp!);
		gl.texImage2D(
			gl.TEXTURE_2D,
			0,
			gl.RGBA8,
			RAMP_TEXELS,
			1,
			0,
			gl.RGBA,
			gl.UNSIGNED_BYTE,
			rampPixels(this.colourAt)
		);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
		gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
	}

	private uploadCodes(gl: WebGL2RenderingContext): void {
		const { nx, ny } = this.frames.grid;
		const wide = this.frames.descriptor.encoding.dtype === 'uint16';
		gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.codes!);
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
		gl.texImage3D(
			gl.TEXTURE_2D_ARRAY,
			0,
			wide ? gl.R16UI : gl.R8UI,
			nx,
			ny,
			this.frames.steps,
			0,
			gl.RED_INTEGER,
			wide ? gl.UNSIGNED_SHORT : gl.UNSIGNED_BYTE,
			this.frames.codes
		);
		gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
		gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
	}

	/** The muted mask, or one empty texel when no cell is muted (the shader skips it). */
	private uploadMuted(gl: WebGL2RenderingContext): void {
		const { nx, ny } = this.frames.grid;
		const mask = this.frames.muted;
		gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.muted!);
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
		gl.texImage3D(
			gl.TEXTURE_2D_ARRAY,
			0,
			gl.R8UI,
			mask ? nx : 1,
			mask ? ny : 1,
			mask ? this.frames.steps : 1,
			0,
			gl.RED_INTEGER,
			gl.UNSIGNED_BYTE,
			mask ?? new Uint8Array(1)
		);
		gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
		gl.texParameteri(gl.TEXTURE_2D_ARRAY, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
	}

	private uploadMesh(gl: WebGL2RenderingContext): void {
		const vertices = gridMesh(this.frames);
		this.vertexCount = vertices.length / 2;
		gl.bindBuffer(gl.ARRAY_BUFFER, this.mesh!);
		gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STATIC_DRAW);
	}

	private program(gl: WebGL2RenderingContext, shaderData: CustomRenderMethodInput['shaderData']) {
		let program = this.programs.get(shaderData.variantName);
		if (!program) {
			program = link(gl, vertexSource(shaderData));
			this.programs.set(shaderData.variantName, program);
		}
		return program;
	}

	render(gl: WebGL2RenderingContext, options: CustomRenderMethodInput): void {
		const program = this.program(gl, options.shaderData);
		gl.useProgram(program);
		const loc = (name: string) => gl.getUniformLocation(program, name);
		const projection = options.defaultProjectionData;
		gl.uniformMatrix4fv(loc('u_projection_fallback_matrix'), false, projection.fallbackMatrix);
		gl.uniformMatrix4fv(loc('u_projection_matrix'), false, projection.mainMatrix);
		gl.uniform4f(
			loc('u_projection_tile_mercator_coords'),
			...(projection.tileMercatorCoords as [number, number, number, number])
		);
		gl.uniform4f(
			loc('u_projection_clipping_plane'),
			...(projection.clippingPlane as [number, number, number, number])
		);
		gl.uniform1f(loc('u_projection_transition'), projection.projectionTransition);

		const { lon0, lat0, dlon, dlat, nx, ny } = this.frames.grid;
		const { encoding } = this.frames.descriptor;
		const last = this.frames.steps - 1;
		const frame = Math.min(Math.max(this.view.frame, 0), last);
		gl.uniform4f(loc('u_grid'), lon0, lat0, dlon, dlat);
		gl.uniform2i(loc('u_size'), nx, ny);
		gl.uniform1i(loc('u_wrap'), wrapsLongitude(this.frames.grid) ? 1 : 0);
		gl.uniform1f(loc('u_frameA'), Math.floor(frame));
		gl.uniform1f(loc('u_frameB'), Math.min(Math.floor(frame) + 1, last));
		gl.uniform1f(loc('u_mix'), frame - Math.floor(frame));
		gl.uniform1f(loc('u_top'), codeTop(encoding));
		gl.uniform1f(loc('u_min'), encoding.min);
		gl.uniform1f(loc('u_max'), encoding.max);
		gl.uniform1i(loc('u_sqrt'), encoding.transform === 'sqrt' ? 1 : 0);
		const smooth = this.view.smooth && this.frames.descriptor.kind !== 'category';
		gl.uniform1i(loc('u_smooth'), smooth ? 1 : 0);
		gl.uniform1f(loc('u_scaleMin'), this.view.scaleMin);
		gl.uniform1f(loc('u_scaleMax'), Math.max(this.view.scaleMax, this.view.scaleMin + 1e-6));
		gl.uniform1f(loc('u_fadeBelow'), this.view.fadeBelow);
		gl.uniform1f(loc('u_opacity'), this.view.opacity);
		gl.uniform1i(loc('u_hasMuted'), this.frames.muted ? 1 : 0);
		const muted = this.view.muted;
		const [mr, mg, mb, ma] = muted ? premultiplied(muted.colour, muted.opacity) : [0, 0, 0, 0];
		gl.uniform4f(loc('u_mutedColour'), mr, mg, mb, ma);

		gl.activeTexture(gl.TEXTURE0);
		gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.codes!);
		gl.uniform1i(loc('u_codes'), 0);
		gl.activeTexture(gl.TEXTURE1);
		gl.bindTexture(gl.TEXTURE_2D, this.ramp!);
		gl.uniform1i(loc('u_ramp'), 1);
		gl.activeTexture(gl.TEXTURE2);
		gl.bindTexture(gl.TEXTURE_2D_ARRAY, this.muted!);
		gl.uniform1i(loc('u_muted'), 2);
		const area = this.areaMask;
		gl.uniform1i(loc('u_clipToArea'), area && smooth ? 1 : 0);
		if (area) {
			const { west, south, east, north } = area.bounds;
			gl.uniform4f(loc('u_areaBounds'), west, south, east, north);
		}
		gl.activeTexture(gl.TEXTURE3);
		gl.bindTexture(gl.TEXTURE_2D, this.area!);
		gl.uniform1i(loc('u_area'), 3);

		// MapLibre leaves its own vertex array bound; drawing into it would corrupt its layers.
		gl.bindVertexArray(null);
		gl.bindBuffer(gl.ARRAY_BUFFER, this.mesh!);
		const attr = gl.getAttribLocation(program, 'a_merc');
		gl.enableVertexAttribArray(attr);
		gl.vertexAttribPointer(attr, 2, gl.FLOAT, false, 0, 0);
		gl.disable(gl.DEPTH_TEST);
		gl.disable(gl.STENCIL_TEST);
		gl.disable(gl.CULL_FACE);
		gl.enable(gl.BLEND);
		gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
		const worldOffset = loc('u_worldOffset');
		for (const copy of this.visibleWorldCopies()) {
			gl.uniform1f(worldOffset, copy);
			gl.drawArrays(gl.TRIANGLES, 0, this.vertexCount);
		}
	}

	private visibleWorldCopies(): number[] {
		const map = this.map;
		if (!map || !map.getRenderWorldCopies() || map.getProjection()?.type === 'globe') return [0];
		const bounds = map.getBounds();
		return worldCopies(bounds.getWest(), bounds.getEast());
	}

	onRemove(_map: maplibregl.Map, gl: WebGL2RenderingContext): void {
		this.programs.forEach((p) => gl.deleteProgram(p));
		this.programs.clear();
		if (this.codes) gl.deleteTexture(this.codes);
		if (this.muted) gl.deleteTexture(this.muted);
		if (this.area) gl.deleteTexture(this.area);
		if (this.ramp) gl.deleteTexture(this.ramp);
		if (this.mesh) gl.deleteBuffer(this.mesh);
		this.gl = undefined;
	}
}

/** The first label layer, so a field drawn beneath it keeps place names readable. */
export function firstLabelLayerId(map: maplibregl.Map): string | undefined {
	return map.getStyle()?.layers?.find((layer) => layer.type === 'symbol')?.id;
}

/** The copies of the world a view from ``west`` to ``east`` degrees shows, as whole
 * world widths east of the main copy, so a field repeats wherever its basemap does. */
export function worldCopies(west: number, east: number): number[] {
	const first = Math.floor((west + 180) / 360);
	const last = Math.floor((east + 180) / 360);
	return Array.from({ length: last - first + 1 }, (_, i) => first + i);
}
