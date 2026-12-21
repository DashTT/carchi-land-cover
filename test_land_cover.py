"""Offline regression tests for the Carchi analysis. No GIS software required."""

import csv
import hashlib
import io
import sqlite3
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from matplotlib.image import imsave

import land_cover as lc
from land_cover import CATEGORIES, summarize


class LandCoverTests(unittest.TestCase):
    def setUp(self):
        with Path(__file__).with_name("histograms.csv").open(encoding="utf-8") as source:
            self.rows = list(csv.DictReader(source))

    def test_reference_snapshot(self):
        data = summarize(self.rows)
        self.assertEqual(len(self.rows), 82)
        self.assertEqual(len(data), 41)
        for pair in data.values():
            for shares in pair.values():
                self.assertAlmostEqual(sum(shares[c] for c in CATEGORIES), 100)
        self.assertAlmostEqual(data["protected", "all"][2017][2], 41.0172, places=4)
        self.assertAlmostEqual(data["protected", "all"][2025][2], 43.2919, places=4)
        self.assertAlmostEqual(data["unprotected", "all"][2025][7], 2.6255, places=4)

    def test_clouds_affect_coverage_only(self):
        initial = summarize(self.rows)["protected", "all"][2017]
        for code in ("10", "0"):
            with self.subTest(code=code):
                modified = [dict(self.rows[0], **{code: "1000000"}), *self.rows[1:]]
                changed = summarize(modified)["protected", "all"][2017]
                for c in CATEGORIES:
                    self.assertEqual(initial[c], changed[c])
                self.assertLess(changed["coverage"], initial["coverage"])
                self.assertLess(changed["tree_all"], initial["tree_all"])

    def test_incomplete_or_duplicate_comparisons_fail(self):
        missing_pair = [row for row in self.rows if row["unit"] != "15471"]
        for rows in [self.rows[:-1], self.rows + self.rows[:1], self.rows[2:], missing_pair]:
            with self.assertRaises(ValueError):
                summarize(rows)

    def test_invalid_keys_and_counts_fail(self):
        for field, value in [("zone", "unknown"), ("year", 2017.1), ("year", "2018"),
                             ("unit", ""), ("unit", "15471"), ("2", "1.5"), ("2", 1.5),
                             ("1", -1), ("10", None), ("0", True)]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                summarize([{**self.rows[0], field: value}, *self.rows[1:]])
        for code in CATEGORIES:
            self.rows[0][str(code)] = "0"
        with self.assertRaisesRegex(ValueError, "No classified pixels"):
            summarize(self.rows)

    def test_pooled_shares_use_counts_from_all_39_watersheds(self):
        pooled = lc.pooled_tree_shares(summarize(self.rows))
        for year, trees, classified, total in [
            (2017, 19_995_215, 36_448_685, 37_396_126),
            (2025, 20_693_290, 36_813_376, 37_396_114),
        ]:
            self.assertAlmostEqual(pooled[year]["classified"], 100 * trees / classified)
            self.assertAlmostEqual(pooled[year]["all"], 100 * trees / total)

    def test_watershed_results(self):
        rows = lc.watershed_changes(summarize(self.rows))
        units = {r["unit"]: r for r in rows}
        self.assertEqual(len(units), 39)
        self.assertEqual(sum(r["eligible"] for r in rows), 33)
        directions = [(r["tree_all_sign"], r["tree_classified_sign"]) for r in rows if r["eligible"]]
        self.assertEqual(directions.count((1, 1)), 19)
        self.assertEqual(directions.count((-1, -1)), 10)
        self.assertFalse(units["15451"]["eligible"])
        self.assertTrue(units["15451"]["opposite_signs"])
        self.assertFalse(units["15481"]["opposite_signs"])
        flips = {r["unit"]: (round(r["tree_all_change_pp"], 4), round(r["tree_classified_change_pp"], 4))
                 for r in rows if r["eligible"] and r["opposite_signs"]}
        self.assertEqual(flips, {"15445": (3.9617, -0.1402), "15454": (-0.0217, 0.0965),
                                 "15471": (5.2243, -0.3989), "15497": (-0.3035, 0.6899)})
        row = units["15471"]
        self.assertEqual(row["classified_pixels_2017"], 1_728_718)
        self.assertEqual(row["total_pixels_2025"], 1_855_164)
        self.assertAlmostEqual(row["coverage_2025_pct"], 100 * 1_837_131 / 1_855_164)
        self.assertAlmostEqual(row["tree_all_change_pp"], 100 * (1758760 / 1855164 - 1661867 / 1855193))
        self.assertAlmostEqual(row["tree_classified_change_pp"], 100 * (1758760 / 1837131 - 1661867 / 1728718))
        self.assertAlmostEqual(units["15493"]["built_classified_change_pp"], 7.1782, places=4)
        self.assertAlmostEqual(units["15493"]["tree_classified_change_pp"], -6.6851, places=4)

    def test_cutoff_is_inclusive_and_signs_precede_rounding(self):
        for row in self.rows:
            if row["unit"] == "15471":
                row.update({str(c): 0 for c in lc.CODES})
                row.update({"1": 49_999, "2": 1})
                if row["year"] == "2025":
                    row.update({"2": 2, "10": 50_000})
        changes = lc.watershed_changes(summarize(self.rows))
        example = next(r for r in changes if r["unit"] == "15471")
        self.assertTrue(example["eligible"])
        self.assertEqual(example["tree_classified_sign"], 1)
        self.assertEqual(example["tree_all_sign"], -1)
        self.assertTrue(example["opposite_signs"])


def build_fixture(path):
    """Construct just the six count tables from the snapshot, with no geometry."""
    rows = lc.read_snapshot(lc.SNAPSHOT)
    with closing(sqlite3.connect(path)) as db, db:
        for zone, (layer, prefix) in lc.ZONES.items():
            for year in lc.YEARS:
                suffix = year % 100
                table = f"{layer}_h{suffix}"
                codes = [0, 1, 2, 4, 5, 7, 8, 10, 11]
                if table == "areas_protegidas_h17":
                    codes.remove(0)
                fields = [f"{prefix}{suffix}_{code}" for code in codes]
                if zone == "watershed":
                    fields.insert(0, "NIVEL_5")
                if table == "areas_protegidas_h25":
                    fields.append("a17_2")
                db.execute(f"CREATE TABLE {table} ({', '.join(fields)})")
                for row in rows:
                    if row["zone"] != zone or int(row["year"]) != year:
                        continue
                    # Spread each protected count across four features without changing the sum.
                    n = 4 if zone == "protected" else 1
                    for i in range(n):
                        values = [(int(row[str(c)]) + i) // n for c in codes]
                        if zone == "watershed":
                            values.insert(0, row["unit"])
                        if table == "areas_protegidas_h25":
                            values.append(-999)  # Must ignore the old year's field.
                        db.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(values))})", values)


class OfflineRunTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "out"
        self.output.mkdir()
        self.gpkg = self.root / "six layers #1.gpkg"
        self.previous = {name: b"preserve me" for name in
                         ("dashboard.png", "histograms.csv", "shares.csv", "watershed_changes.csv")}
        for name, content in self.previous.items():
            (self.output / name).write_bytes(content)

    def results(self):
        return {p.name: p.read_bytes() for p in self.output.iterdir()}

    def trust_fixture(self):
        return patch.object(lc, "GPKG_SHA256", hashlib.sha256(self.gpkg.read_bytes()).hexdigest())

    def test_both_routes_and_line_endings_produce_identical_outputs(self):
        build_fixture(self.gpkg)
        original = self.gpkg.read_bytes()
        snapshot = self.root / "input.csv"
        with redirect_stdout(io.StringIO()), patch.object(lc, "SNAPSHOT", snapshot):
            text = Path(__file__).with_name("histograms.csv").read_text(encoding="utf-8")
            snapshot.write_bytes(text.encode())
            lc.run(self.output)
            first = self.results()
            self.assertEqual(first.keys(), self.previous.keys())
            self.assertTrue(first["dashboard.png"].startswith(b"\x89PNG\r\n\x1a\n"))
            for table in ("histograms.csv", "shares.csv", "watershed_changes.csv"):
                self.assertEqual(first[table].decode(), Path(__file__).with_name(table).read_text(encoding="utf-8"))
            snapshot.write_bytes(text.replace("\n", "\r\n").encode())
            lc.run(self.output)
            self.assertEqual(first, self.results())
            with self.trust_fixture(), patch.object(lc, "read_snapshot", side_effect=AssertionError):
                lc.run(self.output, self.gpkg)
            self.assertEqual(first, self.results())
        self.assertEqual(self.gpkg.read_bytes(), original)
        self.assertEqual(list(self.root.glob("*.gpkg*")), [self.gpkg])

    def test_missing_or_altered_csv_preserves_results(self):
        snapshot = self.root / "input.csv"
        text = lc.SNAPSHOT.read_text(encoding="utf-8")
        with patch.object(lc, "SNAPSHOT", snapshot):
            with self.assertRaisesRegex(ValueError, "not found"):
                lc.run(self.output)
            for bad in [text.replace("zone,unit", "unit,unit"), text.replace("1470167", "1470168"),
                        text.replace("15471", "12345"), text.replace("10527,", "10527,0,"),
                        text.replace("10527,", ""), text.replace("10527", "-1")]:
                snapshot.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError):
                    lc.run(self.output)
                self.assertEqual(self.results(), self.previous)

    def test_bad_packages_never_open_sqlite_or_fall_back(self):
        with patch.object(lc.sqlite3, "connect") as connect, patch.object(lc, "read_snapshot") as read:
            with self.assertRaisesRegex(ValueError, "not found"):
                lc.run(self.output, self.gpkg)
            self.gpkg.write_bytes(b"wrong version")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                lc.run(self.output, self.gpkg)
            for suffix in ("-journal", "-wal"):
                sidecar = Path(str(self.gpkg) + suffix)
                sidecar.write_bytes(b"pending")
                with self.trust_fixture(), self.assertRaisesRegex(ValueError, "Pending"):
                    lc.run(self.output, self.gpkg)
                sidecar.write_bytes(b"")
            connect.assert_not_called()
            read.assert_not_called()
        self.assertEqual(self.results(), self.previous)

    def test_last_schema_must_pass_before_any_count_query(self):
        build_fixture(self.gpkg)
        statements = []
        with closing(sqlite3.connect(self.gpkg)) as db:
            db.execute("ALTER TABLE cuencas_h25 DROP COLUMN c25_2")
            db.set_trace_callback(statements.append)
            with self.trust_fixture(), patch.object(lc.sqlite3, "connect", return_value=db):
                with self.assertRaisesRegex(ValueError, "count fields in cuencas_h25"):
                    lc.extract(self.gpkg)
        self.assertFalse(any(sql.lstrip().upper().startswith("SELECT") for sql in statements))

    def test_package_cannot_alias_an_output_file(self):
        build_fixture(self.gpkg)
        with self.trust_fixture():
            for name in self.previous:
                with self.subTest(name=name):
                    (self.output / name).write_bytes(self.gpkg.read_bytes())
                    before = self.results()
                    alias = self.output / ".." / self.output.name / name
                    with self.assertRaisesRegex(ValueError, "GeoPackage input overlaps"):
                        lc.run(self.output, alias)
                    self.assertEqual(self.results(), before)

    def test_layer_contract_and_extracted_counts(self):
        build_fixture(self.gpkg)
        original = self.gpkg.read_bytes()
        cases = [
            ("DROP TABLE cuencas_h17", "Missing layer"),
            ("ALTER TABLE cuencas_h25 DROP COLUMN NIVEL_5", "Missing NIVEL_5"),
            ("ALTER TABLE areas_protegidas_h25 DROP COLUMN a25_2", "count fields"),
            ("ALTER TABLE areas_no_protegidas_h17 DROP COLUMN n17_0", "count fields"),
            ("ALTER TABLE cuencas_h17 ADD COLUMN c17_12", "count fields"),
            ("DELETE FROM areas_protegidas_h17 WHERE rowid = 1", "Expected 4"),
            ("DELETE FROM areas_no_protegidas_h25", "Expected 1"),
            ("DELETE FROM cuencas_h17 WHERE rowid = 1", "Expected 39"),
            ("UPDATE cuencas_h17 SET NIVEL_5 = NULL", "Invalid unit"),
            ("UPDATE cuencas_h25 SET NIVEL_5 = '15471'", "Duplicate watershed"),
            ("UPDATE areas_protegidas_h17 SET a17_2 = -1 WHERE rowid = 1", "integer counts"),
            ("UPDATE cuencas_h17 SET c17_1 = 1.5", "integer counts"),
            ("UPDATE cuencas_h25 SET c25_0 = NULL", "integer counts"),
            ("UPDATE cuencas_h17 SET c17_2 = c17_2 + 1", "reference snapshot"),
        ]
        for statement, message in cases:
            with self.subTest(statement=statement):
                self.gpkg.write_bytes(original)
                with closing(sqlite3.connect(self.gpkg)) as db, db:
                    db.execute(statement)
                with self.trust_fixture(), self.assertRaisesRegex(ValueError, message):
                    lc.run(self.output, self.gpkg)
                self.assertEqual(self.results(), self.previous)

    def test_bundled_layers_and_csv_produce_identical_reports(self):
        args = ["land_cover.py", "--output", str(self.output)]
        with patch("sys.argv", args), redirect_stdout(io.StringIO()), \
                patch.object(lc, "read_snapshot", side_effect=AssertionError):
            lc.main()
        reports = self.results()
        self.assertEqual(reports["histograms.csv"].decode(), lc.SNAPSHOT.read_text(encoding="utf-8"))
        with patch("sys.argv", args + ["--csv"]), redirect_stdout(io.StringIO()), \
                patch.object(lc, "extract", side_effect=AssertionError):
            lc.main()
        self.assertEqual(reports, self.results())
        lc.verify_package(lc.PACKAGE)

    def test_default_cli_never_substitutes_csv_for_an_invalid_package(self):
        args = ["land_cover.py", "--output", str(self.output)]
        self.gpkg.write_bytes(b"incomplete")
        stderr = io.StringIO()
        with patch("sys.argv", args), patch.object(lc, "PACKAGE", self.gpkg), \
                redirect_stderr(stderr), self.assertRaises(SystemExit):
            lc.main()
        self.assertIn("SHA-256", stderr.getvalue())
        self.assertEqual(self.results(), self.previous)

    def test_cli_reports_a_missing_package_without_traceback(self):
        stderr = io.StringIO()
        with patch("sys.argv", ["land_cover.py", "--gpkg", str(self.gpkg), "--output", str(self.output)]):
            with redirect_stderr(stderr), self.assertRaises(SystemExit) as error:
                lc.main()
        self.assertNotEqual(error.exception.code, 0)
        self.assertIn("Local GeoPackage not found", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())
        self.assertEqual(self.results(), self.previous)

    def test_failed_render_preserves_previous_run(self):
        with patch.object(lc, "draw", side_effect=OSError), self.assertRaises(OSError):
            lc.run(self.output)
        self.assertEqual(self.results(), self.previous)

    def test_corrupt_outputs_fail_before_publication(self):
        original = lc.share_rows

        def changed_shares(data):
            for row in original(data):
                row["class_7_pct"] += 1
                yield row

        with patch.object(lc, "share_rows", changed_shares), self.assertRaisesRegex(ValueError, "shares.csv"):
            lc.run(self.output)
        self.assertEqual(self.results(), self.previous)

        def invalid_png(data, eligible, path):
            path.write_bytes(b"truncated chart")

        with patch.object(lc, "draw", invalid_png), self.assertRaisesRegex(ValueError, "dashboard PNG"):
            lc.run(self.output)
        self.assertEqual(self.results(), self.previous)

    def test_mirrored_dashboard_preserves_previous_run(self):
        def mirror_chart(data, eligible, path):
            reference = lc.imread(Path(__file__).with_name("dashboard.png"))
            imsave(path, reference[:, ::-1])

        with patch.object(lc, "draw", mirror_chart), self.assertRaisesRegex(ValueError, "reference chart"):
            lc.run(self.output)
        self.assertEqual(self.results(), self.previous)

    def test_locked_file_restores_the_previous_set(self):
        replace = Path.replace

        def block_one(path, target):
            if target.name == "watershed_changes.csv":
                raise PermissionError("File in use")
            return replace(path, target)

        (self.output / "shares.csv").unlink()
        del self.previous["shares.csv"]
        with patch.object(Path, "replace", block_one), self.assertRaises(PermissionError):
            lc.run(self.output)
        self.assertEqual(self.results(), self.previous)


if __name__ == "__main__":
    unittest.main()
