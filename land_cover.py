"""Compare QGIS zonal histograms in Carchi, Ecuador. Author: David Escobar."""

import argparse
import csv
import hashlib
import io
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from matplotlib.figure import Figure
from matplotlib.image import imread
from matplotlib.lines import Line2D
from matplotlib.transforms import blended_transform_factory

CATEGORIES = {
    1: "Water", 2: "Trees", 4: "Flooded vegetation", 5: "Crops",
    7: "Built area", 8: "Bare ground", 9: "Snow / ice", 11: "Rangeland",
}
YEARS = (2017, 2025)
ZONES = {
    "protected": ("areas_protegidas", "a"),
    "unprotected": ("areas_no_protegidas", "n"),
    "watershed": ("cuencas", "c"),
}
CODES = [0, *CATEGORIES, 10]
FIELDS = ["zone", "unit", "year", *[str(code) for code in CODES]]
FEATURES = {"protected": 4, "unprotected": 1, "watershed": 39}
MIN_PIXELS = 50_000
SNAPSHOT = Path(__file__).with_name("histograms.csv")
PACKAGE = Path(__file__).with_name("carchi.gpkg")
HISTOGRAM_SHA256 = "faac8db2d45b0d26f82db095a495d0f16f67dec5ab3c6dfd443a814131624b3b"
GPKG_SHA256 = "e474fda50a772b87406df81166e3f8d249f272d17fc413dc1767bc370f3c12ea"


def verify_package(path):
    """Only the closed workshop database is safe to read as immutable."""
    if not path.is_file():
        raise ValueError(f"Local GeoPackage not found: {path}")
    for suffix in ("-wal", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError(f"Pending SQLite changes in {sidecar.name}. Close the database first.")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != GPKG_SHA256:
            raise ValueError("GeoPackage SHA-256 does not match the workshop version.")


def layer_query(db, zone, year):
    """Validate the schema and prepare a count query without reading any features."""
    layer, prefix = ZONES[zone]
    suffix = year % 100
    table = f"{layer}_h{suffix}"
    columns = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}
    if not columns:
        raise ValueError(f"Missing layer {table}")
    if zone == "watershed" and "NIVEL_5" not in columns:
        raise ValueError(f"Missing NIVEL_5 in {table}")

    # a25 also contains a17 fields. Only the current prefix belongs in the query.
    stem = f"{prefix}{suffix}_"
    omitted = {0, 9} if table == "areas_protegidas_h17" else {9}
    expected = {f"{stem}{c}" for c in CODES if c not in omitted}
    if {field for field in columns if field.startswith(stem)} != expected:
        raise ValueError(f"Unexpected or missing count fields in {table}")
    terms = ["0" if code in omitted else f"{stem}{code}" for code in CODES]
    key = "NIVEL_5" if zone == "watershed" else "'all'"
    return table, f"SELECT {key}, {', '.join(terms)} FROM {table}"


def read_layer(db, zone, year, table, query):
    features = db.execute(query).fetchall()
    if len(features) != FEATURES[zone]:
        raise ValueError(f"Unexpected feature count for {table}. Expected {FEATURES[zone]}.")

    totals = {}
    for unit, *counts in features:
        if not isinstance(unit, str) or not unit.strip():
            raise ValueError(f"Invalid unit in {table}")
        if zone == "watershed" and unit in totals:
            raise ValueError(f"Duplicate watershed {unit} in {table}")
        if any(type(n) is not int or n < 0 for n in counts):
            raise ValueError(f"Expected nonnegative integer counts in {table}")
        if not any(n for code, n in zip(CODES, counts) if code in CATEGORIES):
            raise ValueError(f"No classified pixels in {table}")
        previous = totals.get(unit, [0] * len(CODES))
        totals[unit] = [a + b for a, b in zip(previous, counts)]
    return [dict(zip(FIELDS, [zone, unit, year, *counts]))
            for unit, counts in sorted(totals.items())]


def extract(path):
    """Select counts and watershed IDs without reading geometry or writing sidecars."""
    path = path.resolve()
    verify_package(path)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        layers = [(zone, year, *layer_query(db, zone, year)) for zone in ZONES for year in YEARS]
        rows = [row for layer in layers for row in read_layer(db, *layer)]
    verify_package(path)
    return rows


def read_snapshot(path):
    if not path.is_file():
        raise ValueError(f"Histogram CSV not found: {path}")
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if reader.fieldnames != FIELDS:
            raise ValueError("Unexpected histogram CSV header.")
        return list(reader)


def integer(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError(f"Expected a nonnegative integer, got {value!r}")


def summarize(rows):
    """Pair the two observations for every unit and retain the original denominators."""
    result = {}
    for row in rows:
        if row.keys() != set(FIELDS):
            raise ValueError("Unexpected histogram fields.")
        zone, unit, year = row["zone"], row["unit"], integer(row["year"])
        if zone not in ZONES or year not in YEARS:
            raise ValueError(f"Unexpected zone or year: {zone}, {year}")
        if zone == "watershed":
            if not isinstance(unit, str) or len(unit) != 5 or not unit.isascii() or not unit.isdecimal():
                raise ValueError(f"Invalid watershed ID: {unit!r}")
        elif unit != "all":
            raise ValueError(f"Expected one aggregate unit named 'all' for {zone}")
        key = (zone, unit)
        pair = result.setdefault(key, {})
        if year in pair:
            raise ValueError(f"Duplicate histogram for {key} in {year}")
        counts = {code: integer(row[str(code)]) for code in CODES}
        classified = sum(counts[c] for c in CATEGORIES)
        total = classified + counts[0] + counts[10]
        if not classified:
            raise ValueError(f"No classified pixels for {key} in {year}")
        shares = {c: 100 * counts[c] / classified for c in CATEGORIES}
        shares.update(pixels=classified, total=total, coverage=100 * classified / total,
                      trees=counts[2], tree_all=100 * counts[2] / total)
        pair[year] = shares

    for key, pair in result.items():
        if set(pair) != set(YEARS):
            raise ValueError(f"Missing comparison year for {key}")
    if ("protected", "all") not in result or ("unprotected", "all") not in result or len(result) != 41:
        raise ValueError("Expected 39 paired watersheds and both protection groups.")
    return result


def share_rows(data):
    for (zone, unit), pair in sorted(data.items()):
        for year in YEARS:
            shares = pair[year]
            yield dict(zone=zone, unit=unit, year=year, total_pixels=shares["total"],
                       classified_pixels=shares["pixels"], classified_pct=shares["coverage"],
                       **{f"class_{c}_pct": shares[c] for c in CATEGORIES})


def watershed_changes(data):
    """Compare full-precision shares. A zero change never counts as a reversal."""
    rows = []
    for (zone, unit), pair in sorted(data.items()):
        if zone != "watershed":
            continue
        eligible = all(s["pixels"] >= MIN_PIXELS for s in pair.values())
        row = dict(unit=unit, eligible=eligible)
        for year in YEARS:
            s = pair[year]
            row[f"total_pixels_{year}"] = s["total"]
            row[f"classified_pixels_{year}"] = s["pixels"]
            row[f"coverage_{year}_pct"] = s["coverage"]
            row[f"tree_pixels_{year}"] = s["trees"]
            row[f"tree_all_{year}_pct"] = s["tree_all"]
            row[f"tree_classified_{year}_pct"] = s[2]
            row[f"built_classified_{year}_pct"] = s[7]
        for name, key in (("tree_all", "tree_all"), ("tree_classified", 2), ("built_classified", 7)):
            change = pair[2025][key] - pair[2017][key]
            row[f"{name}_change_pp"] = change
            row[f"{name}_sign"] = (change > 0) - (change < 0)
        row["opposite_signs"] = row["tree_all_sign"] * row["tree_classified_sign"] == -1
        rows.append(row)
    return rows


def pooled_tree_shares(data):
    """Give each pixel equal weight across all watersheds, including small ones."""
    basins = [pair for (zone, _), pair in data.items() if zone == "watershed"]
    shares = {}
    for year in YEARS:
        trees = sum(pair[year]["trees"] for pair in basins)
        classified = sum(pair[year]["pixels"] for pair in basins)
        total = sum(pair[year]["total"] for pair in basins)
        shares[year] = {"classified": 100 * trees / classified, "all": 100 * trees / total}
    return shares


def table_bytes(rows):
    """Serialize reproducibly on Windows and Unix. Round only for display."""
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: f"{v:.6f}" if isinstance(v, float) else v for k, v in row.items()})
    return out.getvalue().encode("utf-8")


def draw(data, eligible, path):
    """Show the four reversals, protection profiles and independent watershed rankings."""
    ink, muted, grid = "#153339", "#47636a", "#dbe6e7"
    teal, blue, rust, gray = "#007463", "#365ba4", "#b04b26", "#91a9b0"
    fig = Figure(figsize=(13, 11.5), facecolor="white")

    def heading(y, text, size=16, x=.045, color=ink, weight="bold", **kwargs):
        fig.text(x, y, text, size=size, color=color, weight=weight, **kwargs)

    def panel(x, y, width, height):
        ax = fig.add_axes((x, y, width, height))
        ax.spines[:].set_visible(False)
        ax.set_axisbelow(True)
        ax.tick_params(length=0, pad=7, labelsize=11, colors=ink)
        ax.grid(axis="x", color=grid, linewidth=.8)
        return ax

    def divider(y):
        fig.add_artist(Line2D([.045, .955], [y, y], color=grid, lw=1.2))

    flips = [r for r in eligible if r["opposite_signs"]]
    flips.sort(key=lambda r: abs(r["tree_all_change_pp"] - r["tree_classified_change_pp"]), reverse=True)
    pooled = pooled_tree_shares(data)
    heading(.959, "CARCHI, ECUADOR     /     39 WATERSHEDS COMBINED     /     2017–2025", 11, color=teal)
    heading(.959, "David Escobar", 11, x=.955, ha="right")
    heading(.907, f"Tree share rose from {pooled[2017]['classified']:.2f}% to "
            f"{pooled[2025]['classified']:.2f}% of classified pixels", 21)
    heading(.874, f"In {len(flips)} of {len(eligible)} eligible watersheds, counting clouds and NoData "
            "reverses the direction of change.", 12, color=muted, weight="normal")

    ax = panel(.119, .679, .54, .14)
    ax.set_xlim(-1.5, 6.5)
    ax.set_ylim(len(flips) - .5, -.5)
    ax.set_yticks(range(len(flips)), [r["unit"] for r in flips])
    ax.set_xticks(range(-1, 7))
    ax.axvline(0, color=muted, linewidth=1)
    heading(.835, "Watershed", 10)
    heading(.835, "Change in tree share (percentage points)", 10, x=.39)
    heading(.858, "Classified pixels / total", 11, x=.842, ha="center")
    for year, x in zip(YEARS, (.779, .905)):
        heading(.835, str(year), 10, x=x, color=muted, ha="center")
    for i, row in enumerate(flips):
        a, b = row["tree_all_change_pp"], row["tree_classified_change_pp"]
        ax.plot([a, b], [i, i], lw=2.5, color="#aec3c8")
        for value, marker, color, label in [(a, "o", blue, "All pixels"), (b, "D", teal, "Classified pixels")]:
            ax.plot(value, i, marker, color=color, ms=6, mew=0, label=label if not i else None)
            ax.annotate(f"{value:+.2f}", (value, i), (8 if value > 0 else -8, 0),
                        textcoords="offset points", ha="left" if value > 0 else "right",
                        va="center", color=color, fontsize=11, weight="bold")
        for year, x in zip(YEARS, (.779, .905)):
            ax.text(x, i, f"{row[f'coverage_{year}_pct']:.2f}%", ha="center", va="center",
                    transform=blended_transform_factory(fig.transFigure, ax.transData),
                    size=11, color=ink)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.025), ncols=2, frameon=False,
              fontsize=11, borderaxespad=0, handletextpad=.2)
    divider(.63)

    heading(.592, "Land cover by protection status")
    heading(.565, "Four classes as a share of classified pixels", 11, color=muted, weight="normal")
    for x, zone, label in [(.135, "protected", "Protected"), (.626, "unprotected", "Unprotected")]:
        ax = panel(x, .35, .326, .165)
        ax.set_title(label, fontsize=13, loc="left", weight="bold", pad=8, color=ink)
        codes = [2, 11, 5, 7]
        for year, color, offset in [(2017, gray, -.18), (2025, teal, .18)]:
            values = [data[zone, "all"][year][c] for c in codes]
            bars = ax.barh([i + offset for i in range(len(codes))], values, .31, color=color, label=year)
            ax.bar_label(bars, fmt="%.2f%%", padding=4, color=ink, fontsize=9.5)
        ax.set_yticks(range(len(codes)), [CATEGORIES[c] for c in codes])
        ax.invert_yaxis()
        ax.set_xlim(0, 72)
        ax.set_xticks([0, 20, 40, 60], labels=[])
        ax.legend(loc="lower right", ncols=2, frameon=False, handlelength=1.2, fontsize=10)
    divider(.329)

    heading(.29, "Largest changes by watershed")
    heading(.264, "Each chart ranks absolute changes in classified shares, in percentage points.", 11,
            color=muted, weight="normal")
    for x, code, field in [(.112, 2, "tree_classified_change_pp"), (.690, 7, "built_classified_change_pp")]:
        # Match bar lengths per point even though all five built-area changes are positive.
        ax = panel(x, .086, .49 if code == 2 else .245, .13)
        ax.set_title(CATEGORIES[code], fontsize=13, loc="left", weight="bold", pad=8, color=ink)
        top = sorted(eligible, key=lambda r: abs(r[field]), reverse=True)[:5]
        values = [r[field] for r in top]
        bars = ax.barh([r["unit"] for r in top], values, height=.62,
                       color=[teal if v >= 0 else rust for v in values])
        ax.invert_yaxis()
        ax.set_xlim(-10 if code == 2 else 0, 10)
        ax.set_xticks([])
        ax.axvline(0, lw=.9, color=muted)
        ax.bar_label(bars, fmt="%+.2f", padding=5, color=ink, fontsize=10.5)

    divider(.069)
    heading(.042, f"Individual comparisons require {MIN_PIXELS:,} classified pixels in each year. "
            "Classified pixels exclude clouds and NoData.", 10.5, color=muted, weight="normal")
    heading(.02, "Source  ·  Esri Sentinel-2 land cover, 10 m  /  QGIS zonal histograms  ·  "
            "Protection and watershed views overlap.", 10.5, color=muted, weight="normal")
    fig.savefig(path, dpi=150, format="png")


def publish(files, output):
    """Roll back small reports already replaced if a later file is locked."""
    previous = {}
    try:
        for path in files:
            target = output / path.name
            old = target.read_bytes() if target.exists() else None
            path.replace(target)
            previous[target] = old
    except OSError:
        for target, old in previous.items():
            if old is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(old)
        raise


def run(output, gpkg=None):
    rows = extract(gpkg) if gpkg is not None else read_snapshot(SNAPSHOT)
    data = summarize(rows)
    rows.sort(key=lambda r: (r["zone"], int(r["year"]), r["unit"]))
    histograms = table_bytes(rows)
    if hashlib.sha256(histograms).hexdigest() != HISTOGRAM_SHA256:
        raise ValueError("Histogram records differ from the reference snapshot.")

    changes = watershed_changes(data)
    eligible = [r for r in changes if r["eligible"]]
    flips = {r["unit"]: r for r in eligible if r["opposite_signs"]}
    tables = {
        "histograms.csv": histograms,
        "shares.csv": table_bytes(list(share_rows(data))),
        "watershed_changes.csv": table_bytes(changes),
    }
    for name in ("shares.csv", "watershed_changes.csv"):
        reference = Path(__file__).with_name(name).read_text(encoding="utf-8")
        if tables[name].decode("utf-8") != reference:
            raise ValueError(f"Calculated values differ from the reference table {name}.")
    # Stage the whole run before replacing any previous result.
    if output.resolve() == SNAPSHOT.resolve().parent:
        raise ValueError("Choose an output directory separate from the reference files.")
    if gpkg is not None:
        source = gpkg.resolve()
        for name in (*tables, "dashboard.png"):
            target = (output / name).resolve()
            if target.exists() and target.samefile(source):
                raise ValueError(f"GeoPackage input overlaps output file {name}.")
    output.mkdir(parents=True, exist_ok=True)
    stage = output / f".stage-{uuid4().hex}"
    stage.mkdir()
    try:
        for name, content in tables.items():
            (stage / name).write_bytes(content)
        chart = stage / "dashboard.png"
        draw(data, eligible, chart)
        # PNG bytes can vary with the font renderer. Check the decoded image.
        try:
            image = imread(chart)
        except (OSError, ValueError, SyntaxError) as error:
            raise ValueError("Unable to read the generated dashboard PNG.") from error
        if image.shape[:2] != (1725, 1950) or image[..., 0].min() == image[..., 0].max():
            raise ValueError("The dashboard is blank or has unexpected dimensions.")
        reference = imread(Path(__file__).with_name("dashboard.png"))
        # Allow one 8-bit intensity level of mean error for antialiasing differences.
        if image.shape != reference.shape or abs(image - reference).mean() > 1 / 255:
            raise ValueError("The rendered dashboard differs from the reference chart.")
        reports = [stage / name for name in tables]
        publish(reports + [chart], output)
    finally:
        for path in stage.iterdir():
            path.unlink()
        stage.rmdir()
    pooled = pooled_tree_shares(data)
    for group in ("classified", "all"):
        start, end = (pooled[year][group] for year in YEARS)
        print(f"Tree share across {len(changes)} watersheds ({group} pixels): "
              f"{start:.2f}% in 2017 to {end:.2f}% in 2025 ({end - start:+.2f} pp).")
    print(f"Validated {len(rows)} histograms across {len(data)} paired zones. "
          f"Tree share changes have opposite signs in {len(flips)} of {len(eligible)} eligible watersheds.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--gpkg", type=Path, default=PACKAGE,
                        help="Read a copy of the workshop GeoPackage (default: bundled carchi.gpkg)")
    source.add_argument("--csv", action="store_true",
                        help="Use histograms.csv instead of reading the six spatial layers")
    parser.add_argument("--output", type=Path, default=Path("output"))
    args = parser.parse_args()
    try:
        run(args.output, None if args.csv else args.gpkg)
    except OSError as error:
        parser.error(f"File access failed for {error.filename} (error {error.errno}).")
    except (ValueError, csv.Error, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
