import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from scipy.stats import fisher_exact


def sample(name, selected, count):
    return f"{name},1\n" * selected + f"{name},0\n" * (count - selected)


class CliTests(unittest.TestCase):
    def invoke(self, csv, *extra):
        from fairproof import main

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "decisions.csv"
            path.write_text(csv, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                main(["run", str(path), "--outcome", "y", "--group", "g", *extra])
            return out.getvalue()

    def rows(self, data, *extra):
        return json.loads(self.invoke("g,y\n" + data, "--json", *extra))

    def test_known_table_and_two_sided_p(self):
        a, b = self.rows(sample("A", 1, 10) + sample("B", 11, 14))
        self.assertEqual((a["count"], a["selected"], a["rate"]), (10, 1, 0.1))
        self.assertEqual(a["reference"], {"g": "B"})
        self.assertAlmostEqual(a["impact_ratio"], 7 / 55)
        self.assertAlmostEqual(a["p_value"], fisher_exact([[1, 9], [11, 3]]).pvalue)
        self.assertAlmostEqual(a["p_value"], 0.002759456)
        self.assertEqual(b["impact_ratio"], 1)
        self.assertIsNone(b["p_value"])
        self.assertIsNone(b["interval"])

    def test_strict_threshold_and_gap_wording(self):
        a, b, c = self.rows(sample("A", 79, 100) + sample("B", 80, 100)
                            + sample("C", 100, 100))
        self.assertIs(a["four_fifths_flag"], True)
        self.assertIs(b["four_fifths_flag"], False)
        self.assertIsNone(c["four_fifths_flag"])
        self.assertIn("on this data, these tests found a gap of this size", a["result"])
        self.assertIn("did not find a gap of this size", b["result"])

    def test_tiny_group_suppressed_before_reference_choice(self):
        data = sample("A", 1, 1) + sample("B", 2, 5)
        a, b = self.rows(data)
        self.assertEqual(a, {"group": {"g": "A"}, "status": "suppressed"})
        self.assertEqual(b["reference"], {"g": "B"})
        self.assertEqual(self.rows(data, "--min-cell", "6")[1]["status"], "suppressed")
        self.assertIn("suppressed", self.invoke("g,y\n" + data))

    def test_small_intersection_cannot_be_recovered_by_subtraction(self):
        data = "g,c,y\n" + sample("A,web", 5, 7)
        data += sample("B,web", 3, 6) + sample("B,phone", 4, 6)
        args = ("--group", "c", "--json")
        report = self.invoke(data + sample("A,phone", 0, 3), *args)
        # Changing both hidden counts leaves the entire report unchanged.
        self.assertEqual(report, self.invoke(data + sample("A,phone", 2, 4), *args))
        rows = json.loads(report)
        for group in ({"g": "A"}, {"c": "phone"}, {"g": "A", "c": "phone"}):
            self.assertIn({"group": group, "status": "suppressed"}, rows)
        web = next(r for r in rows if r["group"] == {"c": "web"})
        self.assertEqual((web["selected"], web["count"]), (8, 13))

    def test_all_intersections_get_their_own_reference(self):
        csv = "g,site,team,y\n" + sample("A,X,t", 4, 5) + sample("B,X,t", 3, 5)
        csv += sample("A,Y,t", 0, 5) + sample("B,Y,t", 5, 5)
        rows = json.loads(self.invoke(csv, "--group", "site", "--group", "team", "--json"))
        self.assertEqual(len({tuple(r["group"]) for r in rows}), 7)
        self.assertEqual(rows[0]["reference"], {"g": "B"})
        pair = next(r for r in rows if r["group"] == {"g": "B", "site": "X"})
        self.assertEqual(pair["reference"], {"g": "B", "site": "Y"})
        self.assertEqual(pair["impact_ratio"], 0.6)

    def test_small_sample_uncertainty_and_reproducibility(self):
        data = sample("A", 2, 5) + sample("B", 4, 5)
        a, b = self.rows(data)
        self.assertEqual(self.rows(data), [a, b])
        low, high = a["interval"]
        self.assertLess(low, 0.8)
        self.assertGreater(high, 1)
        self.assertEqual(a["uncertainty"], "can't tell yet")
        self.assertIn("can't tell yet", self.invoke("g,y\n" + data))
        precise = self.rows(sample("A", 20, 200) + sample("B", 180, 200))[0]
        self.assertLess(precise["interval"][1], 0.2)
        self.assertIsNone(precise["uncertainty"])

    def test_zero_reference_and_deterministic_tie(self):
        a, b = self.rows(sample("B", 0, 5) + sample("A", 0, 5))
        self.assertEqual(b["reference"], {"g": "A"})
        self.assertIsNone(b["impact_ratio"])
        self.assertIsNone(b["four_fifths_flag"])
        self.assertEqual(b["p_value"], 1)
        self.assertGreater(b["interval"][1], 1)

    def test_invalid_inputs_are_cli_errors(self):
        for csv, extra in [
            ("g,y\nA,2\n", []), ("g,y\n,0\n", []), ("g,y\nA,0,x\n", []),
            ("g,y\n", []), ("g,g,y\nA,B,0\n", []), ("g,x\nA,0\n", []),
            ("g,y\nA,0\n", ["--min-cell", "0"]), ("g,y\nA,0\n", ["--group", "g"]),
        ]:
            with self.subTest(csv=csv, extra=extra), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    self.invoke(csv, *extra)
                self.assertEqual(error.exception.code, 2)
