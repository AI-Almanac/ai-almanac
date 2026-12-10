import { redirect } from '@sveltejs/kit';
import { guidePathForAlmanac } from '$lib/guide/sections';

export function load({ params }) {
	redirect(308, guidePathForAlmanac(params.path));
}
