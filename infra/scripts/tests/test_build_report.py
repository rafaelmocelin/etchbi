"""Exercise the distributed script as a CLI with no installed packages."""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
KIT = ROOT / "deploy/etchbi-report"
BUILDER = KIT / "build_report.py"
EXAMPLE = ROOT / "shared/portable-report/example.etchbi.json"
SEMANTIC = KIT / "semantic/example.semantic.json"
TABLE = {"title": "Rows", "type": "table"}
RATIO = {
    "title": "CTR",
    "type": "number",
    "aggregate": "ratio",
    "y": "clicks",
    "denominator": "impressions",
    "format": "percent",
}


class BuilderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.output = self.folder / "result.etchbi.json"
        self.spec = self.folder / "spec.json"
        self.set_spec([TABLE])

    def set_spec(self, views, **extra):
        self.spec.write_text(json.dumps(dict(title="Trial", views=views, **extra)))

    def cli(self, *args, stdin=None, error=None):
        result = subprocess.run(
            [sys.executable, "-IBS", BUILDER, *args],
            cwd=self.folder,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
        )
        self.assertNotIn("Traceback", result.stderr)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stderr

    def build(self, data, ext="csv", *flags, error=None):
        path = self.folder / ("data." + ext)
        path.write_text(data, encoding="utf-8")
        self.warning = self.cli(
            "--input",
            path,
            "--spec",
            self.spec,
            "--output",
            self.output,
            *flags,
            error=error,
        )
        if not error:
            return json.loads(self.output.read_bytes())

    def test_csv_and_tsv(self):
        report = self.build(
            '\ufeffday,name,ok,amount,n\r\n2026-03-01,"São,\nPaulo",TRUE,1.5,\r\n'
        )
        self.assertEqual(
            report["rows"], [["2026-03-01", "São,\nPaulo", True, 1.5, None]]
        )
        self.assertIn("São".encode(), self.output.read_bytes())
        self.assertEqual(report["as_of"], datetime.now(timezone.utc).date().isoformat())
        self.assertEqual(
            self.build("a\tb\tc\nfalse\tnull\t2e-1", "tsv")["rows"],
            [[False, None, 0.2]],
        )

    def test_json_shapes_and_types(self):
        rows = [[1, "009", False, None], [1.25, "", True, "2026-04-01"]]
        objects = [
            {"n": 1, "id": "009", "flag": False, "day": None},
            {"day": "2026-04-01", "flag": True, "n": 1.25, "id": ""},
        ]
        for ext, source in [
            ("json", json.dumps(objects)),
            ("json", json.dumps({"columns": list(objects[0]), "rows": rows})),
            ("jsonl", "\n".join(map(json.dumps, objects))),
        ]:
            with self.subTest(ext=ext):
                self.assertEqual(self.build(source, ext)["rows"], rows)

    def test_stdin_and_override(self):
        args = ("--input", "-", "--spec", self.spec, "--output", self.output)
        self.cli(*args, stdin="n\n1", error="--format")
        self.cli(*args, "--format", "csv", stdin="n\n1")
        self.assertEqual(json.loads(self.output.read_bytes())["rows"], [[1]])
        self.assertEqual(self.build("n\n2", "txt", "--format", "csv")["rows"], [[2]])

    def test_long_integers(self):
        for ext, data in [
            ("csv", "id,n\n1,999999999999999\n1000000000000000,2\n-9007199254740993,3"),
            (
                "json",
                '[{"id":1,"n":999999999999999},{"id":1000000000000000,"n":2},{"id":-9007199254740993,"n":3}]',
            ),
        ]:
            self.assertEqual(
                self.build(data, ext)["rows"],
                [
                    ["1", 999999999999999],
                    ["1000000000000000", 2],
                    ["-9007199254740993", 3],
                ],
            )
        for ext, data in [
            ("csv", "id,n\n1000000000000000.0,1e14\n1e15,1000000000000000.5"),
            (
                "json",
                '[{"id":1000000000000000.0,"n":1e14},{"id":1e15,"n":1000000000000000.5}]',
            ),
        ]:
            self.assertEqual(
                self.build(data, ext)["rows"],
                [
                    ["1000000000000000.0", 1e14],
                    ["1e15", 1000000000000000.5],
                ],
            )

    def test_preserve_digits_and_sources(self):
        digits = "7" * 5000
        report = self.build('[{"id":' + digits + "}]", "json")
        self.assertEqual(report["rows"], [[digits]])
        self.build("n\n1e-900", error="too small")
        self.cli(
            "--input",
            self.spec,
            "--spec",
            self.spec,
            "--output",
            self.spec,
            error="separate output",
        )

    def test_normalization(self):
        long = "a" * 70
        source = f"3 Pró,Site Name,Site Name,,{long},{long}\n1,2,3,4,5,6"
        self.set_spec([dict(TABLE, type="bar", x="site_name", y="site_name_2")])
        self.assertEqual(
            self.build(source)["columns"],
            [
                "col_3_pro",
                "site_name",
                "site_name_2",
                "column_4",
                "a" * 55,
                "a" * 53 + "_2",
            ],
        )
        self.assertIn("Column 3: 'Site Name' -> site_name_2", self.warning)
        self.build(source, "csv", "--no-normalize-headers", error="snake_case")
        self.set_spec([dict(TABLE, x="Site Name")])
        self.build(source, error="Unknown x")

    def test_ratio_and_semantic_precedence(self):
        self.set_spec([RATIO], definitions={"clicks": "Custom"}, as_of="2026-11-30")
        args = ("clicks,impressions\n2,10\n0,0", "csv", "--semantic", SEMANTIC)
        report = self.build(*args)
        before = self.output.read_bytes()
        self.build(*args)
        self.assertEqual(before, self.output.read_bytes())
        self.assertEqual(report["views"], [RATIO])
        defs = report["definitions"]
        self.assertEqual(defs["clicks"], "Custom")
        self.assertIn("UTC", defs["day"])
        self.assertIn("Unit: fraction", defs["Click-through rate"])
        self.assertIn("Formula: Total clicks", defs["Click-through rate"])
        self.assertIn("paid search", defs["exclusions"])

    def test_invalid_views(self):
        for view, error in [
            (dict(TABLE, type="pie"), "type"),
            (dict(TABLE, aggregate="median"), "aggregate"),
            (dict(TABLE, format="usd"), "format"),
            (dict(TABLE, type="line"), "x column"),
            (dict(TABLE, type="number"), "numeric y"),
            (dict(TABLE, denominator="clicks"), "Only"),
            (dict(RATIO, denominator="missing"), "Unknown denominator"),
            (dict(RATIO, y="missing"), "Unknown y"),
            (dict(RATIO, y="site"), "numeric y"),
            (dict(RATIO, denominator="site"), "numeric denominator"),
            (dict(RATIO, type="table"), "denominator"),
            (dict(TABLE, type="number", aggregate="ratio", y="clicks"), "denominator"),
        ]:
            with self.subTest(view=view):
                self.set_spec([view])
                self.build("clicks,impressions,site\n3,4,A", error=error)
        for views in ([], [TABLE] * 13):
            self.set_spec(views)
            self.build("n\n1", error="1 to 12")
        self.set_spec([dict(TABLE, type="number", aggregate="count")])
        self.build("site\nCedar")

    def test_bad_cells_and_rows(self):
        for token in ("NaN", "Infinity", "-Infinity", "1e999"):
            self.build("n\n" + token, error="Non-finite")
            self.build('[{"n":' + token + "}]", "json", error="Non-finite")
        for data, error in [
            ("[]", "row"),
            ('[{"a":1},{"b":2}]', "same keys"),
            ('[{"a":1},{"a":true}]', "Mixed types"),
            ('[{"a":[]}]', "Invalid text"),
            ('[{"a":1,"a":2}]', "Duplicate"),
            ('[{"a":1e20}]', "Unsafe"),
        ]:
            self.build(data, "json", error=error)
        self.build("n\n", error="at least one")
        self.build("n\n\n", error="Row 1")
        self.build("a,b\n1", error="2 cells")
        self.build("a\nx\x00y", error="Invalid text")

    def test_limits(self):
        self.build("x" * (10 * 1024 * 1024 + 1), error="Input exceeds 10 MiB")
        self.build("a\n" + ("\t" * 20000 + "\n") * 300, error="Output exceeds 10 MiB")
        self.build("n\n" + "1\n" * 50001, error="50,000 rows")
        self.build(",".join(f"a{i}" for i in range(129)), error="128 columns")
        self.build(
            ",".join(f"a{i}" for i in range(100)) + "\n" + ("1," * 99 + "1\n") * 5001,
            error="500,000 cells",
        )
        self.build("n\n" + "é" * 16384)
        self.build("n\n" + "é" * 16385, error="32 KiB")

    def test_symlinks(self):
        link = self.folder / "link.csv"
        link.symlink_to(self.spec)
        self.cli("--validate", link, error="symlink")
        self.cli(
            "--input",
            link,
            "--spec",
            self.spec,
            "--output",
            self.output,
            error="symlink",
        )
        self.output.symlink_to(self.spec)
        before = self.spec.read_bytes()
        self.build("a\n1", error="symlink")
        self.assertEqual(self.spec.read_bytes(), before)

    def test_validate(self):
        self.cli("--validate", EXAMPLE)
        report = self.build("n\n1")
        self.cli("--validate", self.output)
        for change, error in [
            ({"version": True}, "version"),
            ({"title": " "}, "title"),
            ({"as_of": "2026-02-30"}, "day"),
            ({"other": 1}, "fields"),
            ({"summary": None}, "summary"),
            ({"rows": [[2**53]]}, "Unsafe"),
            ({"definitions": {"": "bad"}}, "definition"),
            ({"columns": ["N"]}, "snake_case"),
        ]:
            self.output.write_text(json.dumps({**report, **change}))
            self.cli("--validate", self.output, error=error)
        kpi = {
            **report,
            "views": [{"title": "Total", "type": "number", "y": "n"}],
        }
        for raw, error in [
            ("9007199254740991.1", "Unsafe"),
            ("-0.0", "Negative zero"),
            ("1e-1001", "precision"),
        ]:
            payload = json.dumps(kpi).replace("[[1]]", f"[[{raw}]]")
            self.output.write_text(payload, encoding="utf-8")
            self.cli("--validate", self.output, error=error)
        self.build('[{"n":9007199254740991.1}]', "json", error="Unsafe")
        self.assertEqual(self.build('[{"n":-0.0}]', "json")["rows"], [[0.0]])
        self.cli("--validate", self.output)

    def test_workspace_round_trip(self):
        # A linked checkout can reuse the main checkout's installed dependencies.
        python = ROOT / "backend/.venv/bin/python"
        if not python.exists() and (ROOT / ".git").is_file():
            common = subprocess.check_output(
                ["git", "rev-parse", "--git-common-dir"], cwd=ROOT, text=True
            ).strip()
            python = Path(common).parent / "backend/.venv/bin/python"
        if not python.exists():
            python = sys.executable
        self.set_spec([RATIO, TABLE, dict(TABLE, type="number", y="blank")])
        self.build(
            "day,site,clicks,impressions,id,blank\n2026-11-16,Cédar,2,10,9007199254740993,\n",
            "csv",
            "--semantic",
            SEMANTIC,
        )
        subprocess.run(
            [
                python,
                "-B",
                "-c",
                """
from backend.imports.portable import read_portable
from pathlib import Path
import sys
table, report = read_portable(Path(sys.argv[1]).read_bytes())
assert [col.data_type for col in table.columns] == ["date", "text", "bigint", "bigint", "text", "numeric"]
assert table.rows[0][1:] == ["Cédar", 2, 10, "9007199254740993", None]
assert report.views[0].denominator == "impressions"
assert "UTC" in report.definitions["day"]
""",
                self.output,
            ],
            cwd=ROOT,
            check=True,
        )

    def test_kit(self):
        (self.folder / "etchbi-report.html").write_text("viewer")
        (self.folder / "private.csv").write_text("private")
        subprocess.run(
            [
                sys.executable,
                "-B",
                ROOT / "infra/scripts/build_report_kit.py",
                "--dist",
                self.folder,
            ],
            check=True,
            capture_output=True,
        )
        with ZipFile(self.folder / "etchbi-offline.zip") as archive:
            self.assertNotIn("private.csv", archive.namelist())
            for file in (
                "README.md",
                "SKILL.md",
                "build_report.py",
                "semantic/TEMPLATE.md",
                "semantic/example.semantic.json",
                "semantic/README.md",
            ):
                self.assertEqual(
                    archive.read("etchbi-report/" + file), (KIT / file).read_bytes()
                )
            self.assertEqual(archive.read("example.etchbi.json"), EXAMPLE.read_bytes())
