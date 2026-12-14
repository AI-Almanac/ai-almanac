"""Forecast fields quantized into Zarr v3 map stores for the browser's map layer.

Shared by the server and the forecast containers, so a season's store is built
where the season is assembled. The layout and encodings are described in
``docs/design/forecast-map-rendering.md``.
"""
