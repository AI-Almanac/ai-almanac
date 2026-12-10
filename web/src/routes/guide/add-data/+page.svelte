<script lang="ts">
	import CodeBlock from '$lib/components/workspace/CodeBlock.svelte';
	import GuideArticle from '$lib/guide/GuideArticle.svelte';

	const installCommands = `uv tool install ai-almanac   # or: pipx install ai-almanac
ai-almanac init              # first-run setup, installs what benchmarks need
ai-almanac serve             # opens http://localhost:8765`;

	const validationFixes = [
		{
			message: "No files match 'my_model_{}.nc'",
			fix: 'Check the folder and the file pattern. The pattern is a file name inside the folder, with {} where the year goes.'
		},
		{
			message: 'Could not infer model coverage years from matching filenames.',
			fix: 'Put the four-digit year in each file name, for example my_model_2019.nc.'
		},
		{
			message: "Variable 'tp' was not found in … Available variables: …",
			fix: 'Enter the name of your rainfall variable in the NetCDF variable field.'
		},
		{
			message: 'No forecast start date dimension was found.',
			fix: 'Give the start-date dimension date values (a datetime coordinate), not numbers or strings.'
		},
		{
			message: 'No lead time dimension was found. / Found several possible lead time dimensions',
			fix: 'Use time spans for lead time, or whole numbers in a dimension named with day, step or lead. Keep only one.'
		},
		{
			message: "Dimension 'height' has a single value, so it is not an ensemble member.",
			fix: 'Remove the extra dimension, for example with ds.squeeze("height", drop=True).'
		},
		{
			message: 'Could not identify latitude and longitude coordinates.',
			fix: 'Rename the coordinates to lat/latitude and lon/longitude.'
		},
		{
			message: "Unrecognized precipitation units '…'",
			fix: 'Convert to one of the supported units in Structure your files, and set the units attribute to match.'
		},
		{
			message:
				'Cannot read gs://… Check that the path exists and is readable by the service account.',
			fix: 'Check the path, and that the Almanac has read access to the bucket.'
		},
		{
			message: 'user datasets must be gs:// URLs',
			fix: 'On the shared site, files must be in Google Cloud Storage. For other storage, run the Almanac on your computer.'
		},
		{
			message: "gs://… holds the platform's own files",
			fix: 'Register data from your own bucket.'
		}
	];
</script>

<GuideArticle
	eyebrow="Bring your own forecasts"
	title="Add your data"
	lede="Once your files are in shape, register their folder on the Data page. The Almanac keeps a pointer to the folder and reads the files when it scores them. It never copies or changes them."
>
	<section>
		<h2>Where your files can live</h2>
		<div class="table-scroll">
			<table>
				<thead>
					<tr>
						<th>Running the Almanac</th>
						<th>Your files can be</th>
						<th>Good for</th>
					</tr>
				</thead>
				<tbody>
					<tr>
						<td>On ai-almanac.org</td>
						<td>
							A Google Cloud Storage folder, such as <code>gs://my-bucket/forecasts/my-model</code>,
							that the Almanac can read
						</td>
						<td>Data already in Google Cloud that you are happy for the Almanac to read</td>
					</tr>
					<tr>
						<td>On your own computer</td>
						<td>A folder on that computer, or a cluster or network drive it mounts</td>
						<td>Private data, and data on AWS or a university cluster</td>
					</tr>
				</tbody>
			</table>
		</div>
		<p>
			Sources you add are private to you. The Almanac's own observations and models are shared with
			everyone.
		</p>
		<h3>Run the Almanac on your own computer</h3>
		<p>
			Your files never leave your machine. Benchmarks run on Linux or Apple Silicon macOS, CPU only.
		</p>
		<CodeBlock code={installCommands} />
	</section>

	<section>
		<h2>Register a forecast source</h2>
		<ol>
			<li>Open <a href="/data-sources">Data</a> from the menu.</li>
			<li>Set <strong>Kind</strong> to <em>Model forecasts</em> and give the source a name.</li>
			<li>
				Enter the folder: a <code>gs://</code> path, or a folder on your computer (<em>Browse</em> picks
				one when the Almanac runs locally).
			</li>
			<li>
				Enter the <strong>file pattern</strong>, such as <code>{'my_model_{}.nc'}</code>, and the
				<strong>NetCDF variable</strong> that holds rainfall.
			</li>
			<li>
				Choose the <strong>model type</strong>. Leave <strong>Live forecast model</strong> as
				<em>None</em> for a model the Almanac doesn't run itself.
			</li>
			<li>
				Select <strong>Validate</strong>. The Almanac opens your files and shows what it found: the
				years covered, any missing years, the area the data covers, and the weekdays forecasts start
				on.
			</li>
			<li>
				Correct the start weekdays if they are wrong, then select <strong>Add data source</strong>.
			</li>
		</ol>
		<p class="note">
			Don't see <em>Data</em> in the menu? Adding data isn't turned on for your account. Ask your Almanac
			administrator.
		</p>
	</section>

	<section>
		<h2>Benchmark your model</h2>
		<ol>
			<li>Open a workspace and choose <strong>New → Benchmark</strong>.</li>
			<li>
				Choose the observations to score against. Models with data in the same area, on the same
				grid, are offered.
			</li>
			<li>Pick your model and the models to compare it with, then run the benchmark.</li>
		</ol>
		<p>
			Haven't added your model yet? Choose <strong>Add your model</strong> under
			<em>Which models to test</em>. It asks where your forecasts are and registers them without
			leaving the benchmark.
		</p>
		<p>
			If your model isn't offered, the list says so when it runs on a different grid from the
			observations. See
			<a href="/guide/forecast-files#grids">Structure your files</a> for how to regrid.
		</p>
	</section>

	<section>
		<h2>If validation fails</h2>
		<p>The Almanac lists every problem it finds. Fix them and validate again.</p>
		<div class="table-scroll">
			<table>
				<thead>
					<tr>
						<th>Message</th>
						<th>What to do</th>
					</tr>
				</thead>
				<tbody>
					{#each validationFixes as row (row.message)}
						<tr>
							<td><code>{row.message}</code></td>
							<td>{row.fix}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	</section>
</GuideArticle>
