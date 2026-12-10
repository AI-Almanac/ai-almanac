// Pages anonymous visitors may view: the example results and static pages,
// and the assistant, which explains that it needs an account.
// Everything else keeps the full-page sign-in prompt (see +layout.svelte).
const ANON_ROUTES = new Set([
	'/',
	'/assistant',
	'/attribution',
	'/privacy',
	'/benchmarks',
	'/blends',
	'/forecasts'
]);

// Sections public in full: the user guide, and the old Almanac addresses that redirect to it.
const ANON_SECTIONS = ['/guide', '/almanac'];

export function isAnonRoute(pathname: string): boolean {
	const path = pathname.replace(/\/+$/, '') || '/';
	return (
		ANON_ROUTES.has(path) ||
		ANON_SECTIONS.some((section) => path === section || path.startsWith(`${section}/`))
	);
}
