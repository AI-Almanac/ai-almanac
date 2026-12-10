<script lang="ts">
	import CodeBlock from '#lib/components/workspace/CodeBlock.svelte';
	import GuideArticle from '#lib/guide/GuideArticle.svelte';

	const exampleFile = `import numpy as np
import pandas as pd
import xarray as xr

year = 2019
start_dates = pd.date_range(f"{year}-05-01", f"{year}-07-31", freq="7D")
lead_days = np.arange(0, 46)  # lead day 0 is not scored
lat = np.arange(8.0, 15.01, 0.25)
lon = np.arange(33.0, 48.01, 0.25)

rain = np.zeros((len(start_dates), len(lead_days), len(lat), len(lon)), dtype="float32")

tp = xr.DataArray(
    rain,
    dims=("time", "day", "lat", "lon"),
    coords={"time": start_dates, "day": lead_days, "lat": lat, "lon": lon},
    name="tp",
    attrs={"units": "mm"},  # rainfall during each lead day
)
tp.to_dataset().to_netcdf(f"my_model_{year}.nc")`;

	const commonFixes = `# Rainfall accumulated since the start date -> rainfall during each lead day
ds["tp"] = ds["tp"].diff("day")

# A leftover single-value dimension, such as height
ds = ds.squeeze("height", drop=True)

# Coordinates with other names
ds = ds.rename({"y": "lat", "x": "lon"})

# Put the model on the observations' grid (conservative regridding suits rainfall totals)
# cdo remapcon,observations_2019.nc my_model_2019.nc my_model_2019_regridded.nc`;

	const supportedUnits = [
		{ units: 'mm, mm/day, mm day-1, mm d-1', meaning: 'Millimetres' },
		{ units: 'kg m-2, kg m**-2, kg/m2', meaning: 'Millimetres (1 kg m-2 of water is 1 mm)' },
		{ units: 'm, metres, meters, m/day', meaning: 'Metres, converted to millimetres' },
		{
			units: 'kg m-2 s-1, kg m**-2 s**-1, kg/m2/s, mm/s, mm s-1',
			meaning: 'Average rate per second over the lead day, converted to a daily total'
		},
		{ units: 'mm/h, mm/hr, mm h-1', meaning: 'Average rate per hour over the lead day' },
		{ units: 'm/s, m s-1', meaning: 'Average rate in metres per second over the lead day' }
	];
</script>

<GuideArticle
	eyebrow="Bring your own forecasts"
	title="Structure your files"
	lede="The Almanac reads forecasts and observations as NetCDF files kept in your own storage. This page lists what those files need to look like so a benchmark can score them."
>
	<section>
		<h2>What a benchmark scores</h2>
		<p>
			Benchmarks score <strong>rainy-season onset</strong>: the day the rains start, found from
			daily rainfall. To be scored, your model needs to forecast daily rainfall, issued on a regular
			schedule, for each day ahead out to the onset window. Benchmarks look up to 30 days ahead by
			default, and the setup warns you when an onset definition needs more lead days than your
			forecasts have.
		</p>
		<p>
			You also need past forecasts (hindcasts) for the years you want to score, so they can be
			compared with what actually happened.
		</p>
	</section>

	<section>
		<h2>Folders and file names</h2>
		<ul>
			<li>Put each model's files in a folder of its own.</li>
			<li>
				Write <strong>one NetCDF file per year</strong>, with the four-digit year in the file name,
				for example <code>2019.nc</code> or <code>my_model_2019.nc</code>.
			</li>
			<li>
				When you register the folder, give a <strong>file pattern</strong> with <code>{'{}'}</code>
				where the year goes: <code>{'my_model_{}.nc'}</code>. It is a file name inside the folder,
				not a path.
			</li>
			<li>
				Missing years are fine. The Almanac lists them when you register, and those years are left
				out of scoring.
			</li>
		</ul>
	</section>

	<section>
		<h2>Inside each forecast file</h2>
		<p>
			Each file holds one rainfall variable (named <code>tp</code> by default; you can give another name
			when you register). The variable must have these dimensions, in any order:
		</p>
		<div class="table-scroll">
			<table>
				<thead>
					<tr>
						<th>Dimension</th>
						<th>What it needs</th>
						<th>Example</th>
					</tr>
				</thead>
				<tbody>
					<tr>
						<td>Forecast start date</td>
						<td>Dates and times. Exactly one dimension may hold dates.</td>
						<td><code>time</code>: 2019-05-01, 2019-05-08, …</td>
					</tr>
					<tr>
						<td>Lead time</td>
						<td>
							Time spans (such as 1 day, 2 days), or whole numbers in a dimension whose name
							contains
							<code>day</code>, <code>step</code> or <code>lead</code>.
						</td>
						<td><code>day</code>: 0, 1, 2, … 45</td>
					</tr>
					<tr>
						<td>Latitude and longitude</td>
						<td>
							One-dimensional and evenly spaced, named <code>lat</code> or <code>latitude</code> and
							<code>lon</code> or <code>longitude</code> (any letter case).
						</td>
						<td><code>lat</code>: 8.0, 8.25, 8.5, …</td>
					</tr>
					<tr>
						<td>Ensemble member <em>(optional)</em></td>
						<td>
							One more dimension with at least two members. Ensembles get probabilistic scores as
							well.
						</td>
						<td><code>member</code>: 0 … 50</td>
					</tr>
				</tbody>
			</table>
		</div>
		<ul>
			<li>
				<strong>No other dimensions.</strong> Remove single-value ones, such as a height of 1, before
				registering.
			</li>
			<li>
				Dimension names may use letters, digits, <code>_</code>, <code>.</code> and <code>-</code>,
				and must not start with <code>.</code> or <code>-</code>.
			</li>
			<li>
				Each value is the <strong>rainfall during that lead day</strong>, not the total since the
				forecast started. A lead day 0, if present, is not scored.
			</li>
			<li>
				The issue schedule (which weekdays and calendar dates forecasts start on) is read from the
				start dates. You can correct the weekdays when you register.
			</li>
			<li>
				Start dates must fall in a season within one calendar year, such as May to August. Seasons
				that cross the new year aren't supported yet.
			</li>
		</ul>
	</section>

	<section>
		<h2>Units</h2>
		<p>
			The Almanac reads the rainfall variable's <code>units</code> attribute and converts to
			millimetres. Without a <code>units</code> attribute, values are read as millimetres.
		</p>
		<div class="table-scroll">
			<table>
				<thead>
					<tr>
						<th><code>units</code> attribute</th>
						<th>Read as</th>
					</tr>
				</thead>
				<tbody>
					{#each supportedUnits as row (row.units)}
						<tr>
							<td><code>{row.units}</code></td>
							<td>{row.meaning}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		<p>
			A rate must be the average over its lead day. Other units, such as <code>mm/6h</code>, need
			converting to one of these first.
		</p>
	</section>

	<section>
		<h2>Example</h2>
		<p>This writes one year of a forecast file the Almanac accepts, using xarray:</p>
		<CodeBlock code={exampleFile} />
		<h3>Common fixes</h3>
		<CodeBlock code={commonFixes} />
	</section>

	<section id="grids">
		<h2>Grids</h2>
		<p>
			A model is offered for a benchmark only when it has data where the observations do, on the
			<strong>same grid spacing</strong>. A 0.25° model is not offered against 1° observations.
			Regrid your forecasts to the grid of the observations you want to score against before you
			register them. Conservative regridding (for example <code>cdo remapcon</code> or xESMF) keeps rainfall
			totals right.
		</p>
	</section>

	<section>
		<h2>Observations</h2>
		<p>
			The Almanac already includes observations, such as CHIRPS v3 daily rainfall. You only need to
			add your own if you want to score against a different dataset. Observation files follow the
			same folder and file name rules, and each one holds:
		</p>
		<ul>
			<li>a full year of <strong>daily rainfall in millimetres per day</strong>,</li>
			<li>
				in one variable (named <code>RAINFALL</code> by default) with a time, a latitude and a longitude
				dimension.
			</li>
		</ul>
	</section>

	<p class="note">
		Next: <a href="/guide/add-data">add your data</a> to the Almanac.
	</p>
</GuideArticle>
