import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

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
        return json.loads(self.invoke("g,y\n" + data, "--json", *extra))["rows"]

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
        rows = json.loads(report)["rows"]
        for group in ({"g": "A"}, {"c": "phone"}, {"g": "A", "c": "phone"}):
            self.assertIn({"group": group, "status": "suppressed"}, rows)
        web = next(r for r in rows if r["group"] == {"c": "web"})
        self.assertEqual((web["selected"], web["count"]), (8, 13))

    def test_all_intersections_get_their_own_reference(self):
        csv = "g,site,team,y\n" + sample("A,X,t", 4, 5) + sample("B,X,t", 3, 5)
        csv += sample("A,Y,t", 0, 5) + sample("B,Y,t", 5, 5)
        rows = json.loads(self.invoke(csv, "--group", "site", "--group", "team", "--json"))["rows"]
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


HAS_CRYPTO = importlib.util.find_spec("cryptography") is not None
DATA = "g,y\n" + sample("A", 2, 5) + sample("B", 4, 5)


def call(*argv):
    """Run the CLI; return (exit code, stdout, stderr)."""
    from fairproof import main

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class ReportTests(unittest.TestCase):
    def test_report_is_canonical_and_versioned(self):
        from fairproof import SCHEMA_VERSION, __version__, canonical

        with tempfile.TemporaryDirectory() as folder:
            csv = Path(folder) / "d.csv"
            csv.write_text(DATA, encoding="utf-8")
            out = Path(folder) / "report.json"
            code, stdout, _ = call("run", str(csv), "--outcome", "y", "--group", "g", "--json")
            self.assertEqual(code, 0)
            self.assertEqual(call("run", str(csv), "--outcome", "y", "--group", "g",
                                  "--out", str(out))[0], 0)
            data = out.read_bytes()
        report = json.loads(data)
        self.assertEqual(data, canonical(report))
        self.assertEqual(stdout.encode("utf-8"), data)
        self.assertEqual(report["schema_version"], SCHEMA_VERSION)
        self.assertEqual(report["tool_version"], __version__)
        self.assertEqual((report["outcome"], report["groups"], report["min_cell"]), ("y", ["g"], 5))
        self.assertEqual(len(report["rows"]), 2)
        self.assertEqual(canonical({"b": 1, "a": "é"}), '{"a":"é","b":1}\n'.encode("utf-8"))


@unittest.skipUnless(HAS_CRYPTO, "needs the sign extra: pip install fairproof[sign]")
class SigningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        csv = self.dir / "d.csv"
        csv.write_text(DATA, encoding="utf-8")
        self.report = self.dir / "report.json"
        code, _, err = call("run", str(csv), "--outcome", "y", "--group", "g",
                            "--out", str(self.report))
        self.assertEqual(code, 0, err)
        self.keys = self.dir / "keys"
        code, self.keygen_out, err = call("keygen", "--out", str(self.keys))
        self.assertEqual(code, 0, err)
        self.private = self.keys / "private.pem"
        self.public = self.keys / "public.pem"
        self.sig = Path(str(self.report) + ".sig")

    def tearDown(self):
        self.tmp.cleanup()

    def sign(self):
        return call("sign", str(self.report), "--key", str(self.private))

    def verify(self, pubkey=None):
        return call("verify", str(self.report), "--sig", str(self.sig),
                    "--pubkey", str(pubkey or self.public))

    def test_keygen_writes_pem_pair_with_private_key_kept_private(self):
        self.assertIn(b"BEGIN PRIVATE KEY", self.private.read_bytes())
        self.assertIn(b"BEGIN PUBLIC KEY", self.public.read_bytes())
        if os.name == "posix":
            self.assertEqual(self.private.stat().st_mode & 0o777, 0o600)

    def test_round_trip(self):
        code, out, err = self.sign()
        self.assertEqual(code, 0, err)
        self.assertTrue(self.sig.exists())
        code, out, err = self.verify()
        self.assertEqual(code, 0, err)
        fingerprint = json.loads(self.sig.read_bytes())["key_fingerprint"]
        self.assertRegex(fingerprint, "^[0-9a-f]{64}$")
        self.assertEqual(out.strip(), f"valid, issued by key {fingerprint}")
        self.assertIn(fingerprint, self.keygen_out)

    def test_fingerprint_is_sha256_of_raw_public_key(self):
        import hashlib

        from cryptography.hazmat.primitives import serialization

        self.sign()
        key = serialization.load_pem_public_key(self.public.read_bytes())
        raw = key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.assertEqual(json.loads(self.sig.read_bytes())["key_fingerprint"],
                         hashlib.sha256(raw).hexdigest())

    def test_tampered_report_fails(self):
        self.sign()
        report = json.loads(self.report.read_bytes())
        report["rows"][0]["selected"] += 1
        from fairproof import canonical

        self.report.write_bytes(canonical(report))
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("edited", err)
        self.assertNotIn("valid,", out)

    def test_wrong_key_fails(self):
        self.sign()
        other = self.dir / "other"
        call("keygen", "--out", str(other))
        code, out, err = self.verify(other / "public.pem")
        self.assertEqual(code, 1)
        self.assertIn("wrong key", err)
        self.assertNotIn("valid,", out)

    def test_signature_from_another_key_with_copied_fingerprint_fails(self):
        self.sign()
        ours = json.loads(self.sig.read_bytes())["key_fingerprint"]
        self.sig.unlink()
        other = self.dir / "other"
        call("keygen", "--out", str(other))
        self.assertEqual(call("sign", str(self.report), "--key", str(other / "private.pem"))[0], 0)
        record = json.loads(self.sig.read_bytes())
        record["key_fingerprint"] = ours
        self.sig.write_text(json.dumps(record), encoding="utf-8")
        code, _, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("edited", err)

    def test_malformed_inputs_fail_with_reason(self):
        self.sign()
        good = self.sig.read_bytes()
        for content in [b"not json", b"[]", b'{"format":"other"}',
                        good.replace(b'"signature":"', b'"signature":"!!')]:
            with self.subTest(content=content):
                self.sig.write_bytes(content)
                code, _, err = self.verify()
                self.assertEqual(code, 2)
                self.assertIn("malformed signature", err)
        self.sig.write_bytes(good)
        code, _, err = self.verify(self.private)
        self.assertEqual(code, 2)
        self.assertIn("malformed public key", err)
        self.assertNotIn("PRIVATE", err)

    def test_sign_rejects_non_canonical_report(self):
        self.report.write_text(json.dumps(json.loads(self.report.read_bytes()), indent=2),
                               encoding="utf-8")
        code, _, err = self.sign()
        self.assertEqual(code, 2)
        self.assertIn("canonical", err)
        self.assertFalse(self.sig.exists())

    def test_refuses_to_overwrite(self):
        private = self.private.read_bytes()
        code, _, err = call("keygen", "--out", str(self.keys))
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        self.assertEqual(self.private.read_bytes(), private)
        self.public.unlink()
        self.assertEqual(call("keygen", "--out", str(self.keys))[0], 2)
        self.assertFalse(self.public.exists())
        self.assertEqual(self.private.read_bytes(), private)

        self.assertEqual(call("keygen", "--out", str(self.dir / "k2"))[0], 0)
        self.private, self.public = self.dir / "k2" / "private.pem", self.dir / "k2" / "public.pem"
        self.sign()
        sig = self.sig.read_bytes()
        code, _, err = self.sign()
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        self.assertEqual(self.sig.read_bytes(), sig)


class MissingExtraTests(unittest.TestCase):
    def test_signing_without_extra_explains_install(self):
        blocked = {name: None for name in list(sys.modules) if name.startswith("cryptography")}
        blocked["cryptography"] = None
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(sys.modules, blocked):
            for argv in [("keygen", "--out", folder),
                         ("sign", "r.json", "--key", "k.pem"),
                         ("verify", "r.json", "--sig", "r.json.sig", "--pubkey", "p.pem")]:
                with self.subTest(argv=argv[0]):
                    code, _, err = call(*argv)
                    self.assertEqual(code, 2)
                    self.assertIn("pip install 'fairproof[sign]'", err)
            self.assertEqual(os.listdir(folder), [])
            # The core command still works without the extra.
            csv = Path(folder) / "d.csv"
            csv.write_text(DATA, encoding="utf-8")
            self.assertEqual(call("run", str(csv), "--outcome", "y", "--group", "g")[0], 0)
