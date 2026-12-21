# Land cover in Carchi, Ecuador

Satellite maps of Carchi show a rise in tree cover between 2017 and 2025. How much does that result depend on what the satellite could see?

Across the 39 mapped watersheds, the share of classified pixels labeled as trees rose from **54.86% to 56.21%**, a gain of **1.35 percentage points**.

Clouds and missing data left more of the map unclassified in 2017. When I included those pixels in the denominator for both years, the province-wide gain grew to **1.87 points**.

The overall trend held either way. Locally, the same choice reversed the direction of change in **4 of the 33 watersheds** with at least 50,000 classified pixels in each year.

[All 39 watersheds](watershed_changes.csv) · [Annual class shares](shares.csv) · [GeoPackage](carchi.gpkg) · [Extracted counts](histograms.csv) · [Python and SQL](land_cover.py) · [Offline tests](test_land_cover.py)

![Across 39 watersheds, the tree share of classified pixels rose from 54.86% to 56.21%. Four of 33 eligible watersheds reversed direction when the denominator changed.](dashboard.png)

## How the overall change was calculated

I used Python and SQLite to [sum the pixel counts](land_cover.py#L193) across all [39 watersheds](watershed_changes.csv) before calculating each year’s shares. This gives every pixel equal weight, including those in the six smaller watersheds. The protection layers overlap the watersheds, so I kept them separate to avoid counting the same land twice.

| Year | Tree pixels | Classified pixels | All pixels | Trees / classified | Trees / all |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2017 | 19,995,215 | 36,448,685 | 37,396,126 | 54.86% | 53.47% |
| 2025 | 20,693,290 | 36,813,376 | 37,396,114 | 56.21% | 55.34% |

The share of pixels with a land cover label, or **classification coverage**, rose from 97.47% to 98.44%. With fewer unknown pixels in 2025, the two estimates came closer together. Neither tells us what grew under the clouds.

## Where the sign changes

Both measures showed a gain in **19** of the 33 eligible watersheds and a decline in **10**. The four exceptions split evenly. In the two where coverage rose, including unclassified pixels turned a decline into a gain. In the two where coverage fell, it turned a gain into a decline.

| Watershed | Coverage, 2017 → 2025 | Change in tree share, all pixels (pp) | Change in tree share, classified pixels (pp) | Source rows, 2017 / 2025 |
| --- | ---: | ---: | ---: | ---: |
| 15471 | 93.18% → 99.03% | +5.22 | −0.40 | [25](histograms.csv#L25) / [64](histograms.csv#L64) |
| 15445 | 95.02% → 99.21% | +3.96 | −0.14 | [11](histograms.csv#L11) / [50](histograms.csv#L50) |
| 15497 | 98.39% → 95.28% | −0.30 | +0.69 | [39](histograms.csv#L39) / [78](histograms.csv#L78) |
| 15454 | 99.97% → 99.85% | −0.02 | +0.10 | [18](histograms.csv#L18) / [57](histograms.csv#L57) |

Filter the [watershed table](watershed_changes.csv) for both `eligible=True` and `opposite_signs=True` to find these four cases. A fifth watershed, 15451, also shows a reversal but falls below the 50,000-pixel threshold for individual comparisons.

### Why the two measures disagree in watershed 15471

The 2025 map labeled **96,893 more pixels** as trees in watershed 15471. The total pixel count barely changed, so trees made up a larger share of the whole map.

| Year | Trees | Clouds | NoData | Total | Classified |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2017 | 1,661,867 | 125,197 | 1,278 | 1,855,193 | 1,728,718 |
| 2025 | 1,758,760 | 17,644 | 389 | 1,855,164 | 1,837,131 |

With far fewer pixels obscured by clouds, the number of classified pixels grew faster than the number labeled as trees. Dividing by the classified count turns the gain into a decline.

- **All pixels** give `100 × (1758760 / 1855164 − 1661867 / 1855193) = +5.22` percentage points.
- **Classified pixels** give `100 × (1758760 / 1837131 − 1661867 / 1728718) = −0.40` percentage points.

To repeat the calculation for any watershed, open its two rows in [histograms.csv](histograms.csv). Sum the numbered class columns for the total, then subtract clouds (`10`) and NoData (`0`) to get the classified count. The [class codes](land_cover.py#L17) identify trees as `2` and built area as `7`.

## Protection status and built area

The dashboard’s middle panel groups the same landscape by protection status. In both groups, trees and built area each accounted for a larger share of classified pixels in 2025. Coverage fell in protected areas and rose elsewhere.

| Area | Coverage, 2017 → 2025 | Trees, 2017 → 2025 | Built area, 2017 → 2025 |
| --- | ---: | ---: | ---: |
| [Protected](shares.csv#L2-L3) | 98.49% → 95.36% | 41.02% → 43.29% | 0.09% → 0.13% |
| [Unprotected](shares.csv#L4-L5) | 97.36% → 98.79% | 57.05% → 58.23% | 1.86% → 2.63% |

The bottom panels rank the five largest changes by magnitude for each class. Among the 33 eligible watersheds, [watershed 15493](watershed_changes.csv#L31) had both the largest increase in the share of built area (**+7.18 points**) and the largest decline in tree share (**−6.69 points**). The annual counts cannot tell us whether the same pixels went from trees to built area or what caused either shift.

## Reproduce offline

Run these commands from the repository root with Python 3.11–3.13. Once you install [Matplotlib 3.10.3](requirements.txt), the analysis and tests run offline without QGIS.

```sh
python -m pip install -r requirements.txt
python land_cover.py
python -m unittest -v
```

By default, the script reads six layers from [carchi.gpkg](carchi.gpkg) (2.94 MiB), my original QGIS workshop file with only the filename changed. It writes `histograms.csv`, `shares.csv`, `watershed_changes.csv` and `dashboard.png` to `output/`, then prints the province-wide changes and the number of reversals.

### Cross-check the results

To check the calculations independently of the GeoPackage extraction, start with the [saved pixel counts](histograms.csv) and write the results to a separate folder.

```sh
python land_cover.py --csv --output output/check-csv
```

Both inputs must yield the same 82 histograms, one per `zone, unit, year`. The [validation step](land_cover.py#L332) normalizes the records so LF and CRLF line endings produce the same SHA-256 checksum. It compares the two analysis tables and the chart against the references in this repository, allowing small rendering differences. A failed check leaves previous results intact.

The [offline tests](test_land_cover.py) compare all four outputs and check that rounding cannot hide a reversal. Once [`summarize`](land_cover.py#L122) calculates the annual shares, [`watershed_changes`](land_cover.py#L167) subtracts 2017 from 2025 at full precision. A reversal requires one positive and one negative change. Only the CSV output rounds the values to six decimals.

### Inspect the layers in QGIS

To explore the polygons, open a separate copy of `carchi.gpkg` in QGIS. Each layer name ends in `h17` for 2017 or `h25` for 2025. To analyze an unchanged copy, close QGIS and run `python land_cover.py --gpkg /path/to/copy.gpkg`.

| Layers | Features per year | Coordinate reference system |
| --- | ---: | --- |
| `cuencas_h17`, `cuencas_h25` | 39 | EPSG:32618 |
| `areas_protegidas_h17`, `areas_protegidas_h25` | 4 | EPSG:32618 |
| `areas_no_protegidas_h17`, `areas_no_protegidas_h25` | 1 | EPSG:4326 |

Before opening the package, the script [checks for pending writes](land_cover.py#L37) and verifies that its SHA-256 checksum matches `e474fda50a772b87406df81166e3f8d249f272d17fc413dc1767bc370f3c12ea`. A missing or modified package stops the run. Reading the CSV requires an explicit `--csv` flag.

The 2025 protected layer also contains 2017 fields. To keep the years separate, [`extract`](land_cover.py#L93) opens the package in read-only mode, [checks all six schemas](land_cover.py#L50) and selects only the fields for the year in each layer’s name. It fills two known gaps with zeros. All six layers omit snow or ice (`9`), and only the 2017 protected layer omits NoData (`0`).

The six layers contain 88 features. For each year, [`read_layer`](land_cover.py#L72) combines the four protected features into one histogram, keeps the single unprotected total and retains each of the 39 distinct `NIVEL_5` watershed IDs. That gives 41 units with two observations each.

## Sources and scope

For a workshop on Carchi, I clipped two land cover maps in QGIS and counted pixels by watershed and protection status.

- [Esri ArcGIS Living Atlas](https://livingatlas.arcgis.com/landcover/) for 10 m Sentinel-2 land cover in 2017 and 2025, produced by Impact Observatory, Microsoft and Esri under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- [HCMGIS](https://plugins.qgis.org/plugins/HCMGIS/) for Ecuador’s provincial boundaries.
- [franzpc](https://franzpc.com/descargar-shapefiles-shp-ecuador/) for the watershed boundaries.
- [Portal 30x30](https://www.portal30x30.com/) for Ecuador’s SNAP protected areas. The exact layer version and download link are unverified.

The GeoPackage contains the clipped polygons and their zonal counts. The reproducible workflow starts there, after the QGIS intersections and raster processing. The original Sentinel-2 rasters are outside this repository.

**Author** · David Escobar
