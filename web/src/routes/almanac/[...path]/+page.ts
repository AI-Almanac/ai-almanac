import { redirect } from '@sveltejs/kit';
import { guidePathForAlmanac } from '#lib/guide/sections.js';

export function load({ params }) {
	redirect(308, guidePathForAlmanac(params.path));
}
