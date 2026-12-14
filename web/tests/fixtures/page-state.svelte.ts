// A stand-in for `page` from `$app/state` that tests can move between URLs.
// Route params are read from the last path segment, which suits `/workspace/[id]`.

const pageFor = (url: string) => {
	const parsed = new URL(url);
	return { params: { id: parsed.pathname.split('/').pop() }, url: parsed };
};

export const page = $state(pageFor('http://localhost/'));

/** Points the page at `url`; a mounted component sees the change as a client-side move. */
export function setPageUrl(url: string) {
	Object.assign(page, pageFor(url));
}
