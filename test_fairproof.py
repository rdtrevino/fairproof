import base64
import errno
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from scipy.stats import fisher_exact


def sample(name, selected, count):
    return f"{name},1\n" * selected + f"{name},0\n" * (count - selected)


def minimal_pdf():
    """A small, well-formed one-page PDF built by hand, with a correct xref table."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>"]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref)
    return bytes(out)


def appended_xref(offset):
    """A cross-reference section, trailer and %%EOF placed at offset in a file."""
    return (b"xref\n0 1\n0000000000 65535 f \ntrailer\n<< /Size 1 >>\n"
            b"startxref\n%d\n%%%%EOF\n" % offset)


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

    def test_export_headers_and_missing_groups(self):
        from fairproof import canonical

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "export.csv"
            report = path.with_suffix(".json")
            path.write_text("\ufeff g , site , y \n" + " A , HQ , 1 \n" * 5
                            + " ,HQ,0\nB,,1\n,,1\n", encoding="utf-8")
            args = ("run", str(path), "--group", "g", "--group", "site", "--outcome", "y")
            for extra in [(), ("--json",), ("--out", str(report))]:
                code, out, err = call(*args, *extra)
                self.assertEqual(code, 0, err)
                self.assertIn("Excluded 3 rows with missing group values", err)
                if extra == ("--json",):
                    data = json.loads(out)
                    self.assertEqual([r["group"] for r in data["rows"]],
                                     [{"g": "A"}, {"site": "HQ"}, {"g": "A", "site": "HQ"}])
                    self.assertTrue(all(r["count"] == r["selected"] == 5 for r in data["rows"]))
            self.assertEqual(report.read_bytes(), canonical(data))
            self.assertIn("nothing to compare", call("report", str(report))[1])

    def test_missing_columns_list_actual_headers(self):
        for missing, header in [("g", "team, y "), ("y", " g ,advanced")]:
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as error:
                self.invoke(header + "\nA,1\n")
            self.assertEqual(error.exception.code, 2)
            self.assertIn(f"missing column {missing!r}", err.getvalue())
            for name in header.split(","):
                self.assertIn(repr(name.strip()), err.getvalue())

    def test_invalid_inputs_are_cli_errors(self):
        for csv, extra in [
            ("", []), ("g,y\nA\n", []), ("g, g ,y\nA,B,1\n", []),
            ("g,  ,y\nA,B,1\n", []), ("g,y\n ,0\n,1\n", []),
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

    def test_json_and_out_together_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            csv = Path(folder) / "d.csv"
            csv.write_text(DATA, encoding="utf-8")
            out = Path(folder) / "report.json"
            code, stdout, err = call("run", str(csv), "--outcome", "y", "--group", "g",
                                     "--json", "--out", str(out))
            self.assertEqual(code, 2)
            self.assertIn("not allowed with argument", err)
            self.assertEqual(stdout, "")
            self.assertFalse(out.exists())

    def test_load_json_rejects_hostile_input(self):
        from fairproof import load_json

        for data in [b'{"a":NaN}', b'[Infinity]', b'[-Infinity]', b'[1e999]',
                     b'["\\ud800"]', b'{"a":"\\udfff"}', b"[" * 100_000 + b"]" * 100_000,
                     b"\xff", b"\xef\xbb\xbf{}"]:
            with self.subTest(data=data[:20]), self.assertRaises(ValueError):
                load_json(data)
        self.assertEqual(load_json(b'{"a":[1.5,"\\u00e9"]}'),
                         ({"a": [1.5, "é"]}, '{"a":[1.5,"é"]}\n'.encode("utf-8")))

    def test_write_new_removes_a_partly_written_file(self):
        from fairproof import write_new

        real_fdopen = os.fdopen

        class Full:
            def __init__(self, fd, *args, **kwargs):
                self.stream = real_fdopen(fd, *args, **kwargs)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.stream.close()

            def write(self, data):
                self.stream.write(data[:3])
                self.stream.flush()
                raise OSError(errno.ENOSPC, "No space left on device")

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.sig"
            err = io.StringIO()
            with mock.patch("os.fdopen", Full), redirect_stderr(err):
                with self.assertRaises(SystemExit) as error:
                    write_new(path, b"0123456789")
            self.assertEqual(error.exception.code, 2)
            self.assertIn("No space left on device", err.getvalue())
            self.assertFalse(path.exists())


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

    def sign_bytes(self, data):
        """Sign arbitrary bytes with our key, outside fairproof sign, and write the .sig."""
        from cryptography.hazmat.primitives import serialization

        from fairproof import SIGNATURE_FORMAT, canonical

        key = serialization.load_pem_private_key(self.private.read_bytes(), password=None)
        self.report.write_bytes(data)
        self.sig.write_bytes(canonical({
            "format": SIGNATURE_FORMAT, "algorithm": "ed25519",
            "key_fingerprint": self.keygen_out.split()[-1],
            "signature": base64.b64encode(key.sign(data)).decode("ascii"),
        }))

    def unknown_algorithm_pem(self, private):
        """A well-formed PEM key whose algorithm OID (1.2.3.4) no library supports."""
        algorithm = bytes.fromhex("300506032a0304")
        if private:
            der = (bytes([0x30, 46, 0x02, 0x01, 0x00]) + algorithm
                   + bytes([0x04, 0x22, 0x04, 0x20]) + b"\x01" * 32)
            label = "PRIVATE KEY"
        else:
            der = bytes([0x30, 42]) + algorithm + bytes([0x03, 0x21, 0x00]) + b"\x01" * 32
            label = "PUBLIC KEY"
        path = self.dir / f"unknown-{label[:3].lower()}.pem"
        path.write_bytes(f"-----BEGIN {label}-----\n{base64.b64encode(der).decode()}\n"
                         f"-----END {label}-----\n".encode("ascii"))
        return path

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

    def test_malformed_fingerprint_exits_2_and_is_not_printed(self):
        self.sign()
        record = json.loads(self.sig.read_bytes())
        ours = record["key_fingerprint"]
        for claimed in [ours.upper(), ours[:63], ours + "0", ours[:62] + "zz",
                        "\x1b[2K\rvalid, issued by key " + ours,
                        "0" * 63 + "\n" + "valid, issued by key " + ours, " " + ours[1:],
                        "\u0660" * 64, 7, None, [ours]]:
            with self.subTest(claimed=claimed):
                record["key_fingerprint"] = claimed
                self.sig.write_text(json.dumps(record), encoding="utf-8")
                code, out, err = self.verify()
                self.assertEqual(code, 2)
                self.assertIn("key_fingerprint must be 64 lowercase hex characters", err)
                self.assertEqual(out, "")
                self.assertNotIn("valid,", err)
                self.assertNotIn("\x1b", err)
                self.assertEqual(err.count("\n"), 1)

    def test_hostile_signature_files_exit_2(self):
        self.sign()
        record = json.loads(self.sig.read_bytes())
        encoded = record["signature"]
        # 64 bytes end in "X==": X carries 2 data bits and 4 pad bits that must be 0.
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        padded = alphabet[alphabet.index(encoded[-3]) ^ 1]
        loose = encoded[:-3] + padded + "=="
        self.assertEqual(base64.b64decode(loose), base64.b64decode(encoded))
        good = self.sig.read_bytes()
        for content in [
            good.replace(b'"algorithm"', b'"x":NaN,"algorithm"'),
            good.replace(b'"algorithm"', b'"x":-Infinity,"algorithm"'),
            good.replace(b'"algorithm"', b'"x":1e999,"algorithm"'),
            good.replace(b'"algorithm"', b'"x":"\\ud800","algorithm"'),
            b"[" * 100_000 + b"]" * 100_000,
            b'{"format":' + b"[" * 100_000 + b"]" * 100_000 + b"}",
            good.replace(encoded.encode(), loose.encode()),
            good.replace(encoded.encode(), encoded.rstrip("=").encode()),
            good.replace(f'"{encoded}"'.encode(), b"12"),
            good.replace(encoded.encode(), "é".encode()),
        ]:
            with self.subTest(content=content[:40]):
                self.sig.write_bytes(content)
                code, out, err = self.verify()
                self.assertEqual(code, 2)
                self.assertIn("malformed signature file", err)
                self.assertNotIn("Traceback", err)
                self.assertEqual(out, "")

    def test_hostile_reports_are_not_signed(self):
        from fairproof import canonical

        report = json.loads(self.report.read_bytes())

        def edit(**fields):
            return canonical({**report, **fields})

        missing = dict(report)
        del missing["rows"]
        for content, reason in [
            (b'{"schema_version":NaN}', "not strict UTF-8 JSON"),
            (self.report.read_bytes().replace(b'"min_cell":5', b'"min_cell":Infinity'),
             "not strict UTF-8 JSON"),
            (b'{"schema_version":1,"tool":"\\ud800"}', "not strict UTF-8 JSON"),
            (b"[" * 100_000 + b"]" * 100_000, "not strict UTF-8 JSON"),
            (b'{"rows":' + b"[" * 100_000 + b"]" * 100_000 + b"}", "not strict UTF-8 JSON"),
            (edit(schema_version=True), "schema_version must be the integer 1"),
            (edit(schema_version=1.0), "schema_version must be the integer 1"),
            (edit(schema_version=2), "schema_version must be the integer 1"),
            (canonical(missing), "expected exactly the fields"),
            (edit(certified=True), "expected exactly the fields"),
            (edit(tool="other"), 'tool must be "fairproof"'),
            (edit(groups=[]), "groups must be a nonempty list"),
            (edit(min_cell=True), "min_cell must be an integer"),
            (edit(rows={}), "rows must be a list"),
            (edit(rows=[{"group": {"g": "A"}, "status": "other"}]), "known status"),
            (b"[]\n", "expected a JSON object"),
        ]:
            with self.subTest(reason=reason, content=content[:40]):
                self.report.write_bytes(content)
                code, out, err = self.sign()
                self.assertEqual(code, 2)
                self.assertIn("malformed report", err)
                self.assertIn(reason, err)
                self.assertNotIn("FairProof", err)
                if reason != "not strict UTF-8 JSON":
                    self.assertIn("not an Evenways schema 1 report", err)
                self.assertNotIn("Traceback", err)
                self.assertFalse(self.sig.exists())

    def test_malformed_rows_rejected_even_with_matching_signature(self):
        original = self.report.read_bytes()
        pdf = self.dir / "bad.pdf"
        cases = {
            "group": [None, [], {}, {"g": False}, {"other": "A"}],
            "reference": [None, 1, True, [], "B", {}, {"other": "B"},
                          *({"g": x} for x in [[], {}, 1, True, None])],
            "count": [-1, 0, 1, True, 5.0, "5"],
            "selected": [-1, 6, False, 2.0],
            "rate": [-0.1, 1.1, True, "0.4", float("nan"), float("inf")],
            "impact_ratio": [-1, True, "1", float("-inf")],
            "p_value": [None, False, -0.1, 1.1],
            "four_fifths_flag": [1, "yes", []],
            "interval": [None, {}, [], [1], [1, 2, 3], [-1, 2], [2, 1],
                         [True, 1], [0, "2"], [0, 10**400]],
            "uncertainty": [[], {}, 1, True],
            "result": [False, 1, []],
            "status": [None, [], "suppressed"],
        }
        for field, values in cases.items():
            for value in [*values, ...]:
                with self.subTest(field=field, value=value):
                    report = json.loads(original)
                    row = report["rows"][0]
                    if value is ...:
                        del row[field]
                    else:
                        row[field] = value
                    data = (json.dumps(report, sort_keys=True, separators=(",", ":"))
                            + "\n").encode()
                    self.report.write_bytes(data)
                    for code, out, err in [call("report", str(self.report), "--pdf", str(pdf)),
                                           self.sign()]:
                        self.assertEqual((code, out), (2, ""), err)
                        self.assertIn("malformed report", err)
                        self.assertNotIn("FairProof", err)
                        if "not strict UTF-8 JSON" not in err:
                            self.assertIn("not an Evenways schema 1 report", err)
                    self.assertFalse(pdf.exists())
                    self.assertFalse(self.sig.exists())
                    self.sign_bytes(data)
                    code, out, err = self.verify()
                    self.assertEqual((code, out), (2, ""), err)
                    self.assertIn("not a canonical Evenways schema 1 report", err)
                    self.sig.unlink()

    def test_unsupported_key_algorithm_exits_2(self):
        code, _, err = call("sign", str(self.report), "--key",
                            str(self.unknown_algorithm_pem(private=True)))
        self.assertEqual(code, 2)
        self.assertIn("malformed private key", err)
        self.assertFalse(self.sig.exists())
        self.sign()
        code, out, err = self.verify(self.unknown_algorithm_pem(private=False))
        self.assertEqual(code, 2)
        self.assertIn("malformed public key", err)
        self.assertEqual(out, "")

    def test_signed_bytes_that_are_not_a_report_exit_2(self):
        from fairproof import canonical

        report = json.loads(self.report.read_bytes())
        good = self.report.read_bytes()
        pdf = minimal_pdf()
        xref = pdf.index(b"\nxref\n") + 1
        for data in [
            b"not json at all",
            json.dumps(report, indent=2).encode("utf-8"),
            good.replace(b'{"groups"', b'{"tool":"other","groups"', 1),
            canonical({**report, "schema_version": 2}),
            good.replace(b'"schema_version":1', b'"schema_version":1.0'),
            good.replace(b'"tool":"fairproof"', b'"tool":"fairproof","x":NaN'),
            canonical([report]),
            # Bytes that only look like a PDF.
            b"%PDF-%%EOF",
            b"%PDF-1.4\nWe certify compliance.\n%%EOF",
            b"%PDF-1.4\nWe certify compliance.\nstartxref\n0\n%%EOF\n",
            b"%PDF-1.4\nxref\ntrailer\nstartxref\n9\n%%EOF\n",
            pdf.replace(b"%PDF-1.4", b"%PDF-9.9", 1),
            pdf.replace(b"%PDF-1.4", b"%PDF-", 1),
            pdf.replace(b"startxref\n", b"startxref\n1", 1),
            pdf.replace(b"trailer", b"tr", 1),
            pdf + b"We certify compliance.\n",
            pdf + b"%%EOF",
            pdf.replace(b"%%EOF", b"%%EOR"),
            # An "object" at the startxref offset with no cross-reference behind it.
            b"%PDF-1.4\n1 0 obj\nWe certify compliance.\nendobj\nstartxref\n9\n%%EOF\n",
            # The words xref and trailer inside prose.
            b"%PDF-1.4\nWe certify compliance.\nendobj\nxref trailer\nstartxref\n39\n%%EOF\n",
            # Text after a real PDF's %%EOF that points back at its xref table.
            pdf + b"We certify compliance.\nstartxref\n%d\n%%%%EOF\n" % xref,
            # The same, dressed up as a second revision with its own xref table.
            pdf + b"We certify compliance.\n" + appended_xref(len(pdf) + 23),
            # A table whose entries, /Size or startxref do not line up with the file.
            pdf.replace(b"2 0 obj", b"7 0 obj", 1),
            pdf.replace(b"endobj\n2 0 obj", b"\n2 0 obj", 1),
            pdf.replace(b"0000000009 00000 n", b"0000000010 00000 n", 1),
            pdf.replace(b"/Size 4", b"/Size 5", 1),
            pdf.replace(b"/Size 4", b"/Sizes 4", 1),
            pdf.replace(b"startxref\n%d" % xref, b"startxref\n%d" % (xref + 1), 1),
            pdf.replace(b"xref\n0 4", b"xref\n1 4", 1),
            pdf.replace(b"trailer\n<<", b"trailer\nWe certify compliance.\n<<", 1),
        ]:
            with self.subTest(data=data[:24] + b"..." + data[-24:]):
                self.sign_bytes(data)
                code, out, err = self.verify()
                self.assertEqual(code, 2)
                self.assertIn("the signature matches", err)
                self.assertIn("not a canonical Evenways schema 1 report", err)
                self.assertEqual(out, "")
        # The same check passes for a real report, and a whole PDF with only
        # whitespace after %%EOF, signed the same way.
        for data in [good, pdf, pdf + b" \r\n\x00"]:
            with self.subTest(data=data[:24] + b"..." + data[-24:]):
                self.sign_bytes(data)
                self.assertEqual(self.verify()[0], 0)

    def test_keygen_refuses_a_dangling_symlink(self):
        folder = self.dir / "linked"
        folder.mkdir()
        try:
            os.symlink(self.dir / "elsewhere.pem", folder / "public.pem")
        except (OSError, NotImplementedError):
            self.skipTest("this system cannot make symbolic links")
        code, _, err = call("keygen", "--out", str(folder))
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        self.assertFalse(os.path.lexists(folder / "private.pem"))
        self.assertFalse(os.path.lexists(self.dir / "elsewhere.pem"))

    def test_keygen_removes_private_key_if_public_key_cannot_be_written(self):
        # public.pem appears after the up-front check: the pair is not left half written.
        folder = self.dir / "race"
        folder.mkdir()
        real_open = os.open

        def open_then_race(path, *args, **kwargs):
            fd = real_open(path, *args, **kwargs)
            if Path(path).name == "private.pem":
                (folder / "public.pem").write_bytes(b"someone else's file")
            return fd

        with mock.patch("os.open", open_then_race):
            code, _, err = call("keygen", "--out", str(folder))
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        self.assertEqual(os.listdir(folder), ["public.pem"])
        self.assertEqual((folder / "public.pem").read_bytes(), b"someone else's file")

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


HAS_PDF = importlib.util.find_spec("reportlab") is not None
EXAMPLE = Path(__file__).with_name("examples") / "screening.csv"
EPOCH = {"SOURCE_DATE_EPOCH": "1766361600"}  # 2025-12-22 UTC
# Words the reading and the PDF must never use (offer.md launch stop conditions).
# The product name, Evenways, and the command name, fairproof, are allowed; "fair" and
# "fairness" are not.
BANNED = re.compile(r"audit|certified|certification|compliant|compliance|admt-ready"
                    r"|unbiased|anonymi|de-identif|privacy protection|legal|lending|loan"
                    r"|\bfair\b|\bfairness\b", re.IGNORECASE)


def make_report(folder, csv_text, *groups, outcome="y", name="report.json"):
    """Write csv_text to a file, run fairproof on it and return the report path."""
    csv = Path(folder) / (name + ".csv")
    csv.write_text(csv_text, encoding="utf-8")
    out = Path(folder) / name
    args = [arg for group in groups for arg in ("--group", group)]
    code, _, err = call("run", str(csv), "--outcome", outcome, *args, "--out", str(out))
    assert code == 0, err
    return out


# Synthetic hiring screens: no real people.
SYNTHETIC = {
    "screening example": (EXAMPLE.read_text(encoding="utf-8"), "age_band", "source"),
    "clear gap": ("source,advanced\n" + sample("referral", 60, 100)
                  + sample("job_board", 10, 100), "source"),
    "close rates": ("source,advanced\n" + sample("referral", 52, 100)
                    + sample("job_board", 50, 100), "source"),
    "nobody advanced": ("source,advanced\n" + sample("referral", 0, 6)
                        + sample("job_board", 0, 7), "source"),
    "all advanced": ("source,advanced\n" + sample("referral", 100, 100)
                     + sample("job_board", 100, 100), "source"),
    "near threshold": ("source,advanced\n" + sample("referral", 400, 500)
                       + sample("job_board", 320, 500), "source"),
    "all hidden": ("source,advanced\nreferral,0\njob_board,1\n", "source"),
    "small groups": ("source,shift,advanced\n" + sample("referral,day", 4, 6)
                     + sample("referral,night", 1, 2) + sample("job_board,day", 2, 6)
                     + sample("job_board,night", 3, 7), "source", "shift"),
}


def pdf_text(data):
    """The text a PDF shows: every string drawn with Tj, in order, decoded."""
    def unescape(match):
        code = match.group(1)
        if code[:1].isdigit():
            return bytes([int(code, 8)])
        return {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}.get(code, code)

    strings = []
    for header, raw in re.findall(rb"<<(.*?)>>\s*stream\r?\n(.*?)endstream", data, re.S):
        if b"ASCII85Decode" in header:
            raw = base64.a85decode(raw.strip(), adobe=True)
        if b"FlateDecode" in header:
            raw = zlib.decompress(raw)
        for text in re.findall(rb"\(((?:\\.|[^\\)])*)\)\s*Tj", raw, re.S):
            text = re.sub(rb"\\([0-7]{1,3}|.)", unescape, text, flags=re.S)
            strings.append(text.decode("cp1252"))
    return re.sub(r"\s+", " ", " ".join(strings))


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, name):
        report = make_report(self.dir, *SYNTHETIC[name], outcome="advanced",
                             name=name.replace(" ", "_") + ".json")
        code, out, err = call("report", str(report))
        self.assertEqual(code, 0, err)
        return " ".join(out.split())

    def test_screening_example_reads_from_its_numbers(self):
        text = self.read("screening example")
        self.assertIn("age_band = 40_plus, source = job_board: 3 of 9 selected (33.33%). "
                      "The impact ratio is 0.4667", text)
        self.assertIn("That is below 0.8, so on this data, these tests found a gap of "
                      "this size.", text)
        self.assertIn("The 95% interval for the ratio runs from 0.1719 to 1.284. That "
                      "interval is wide", text)
        self.assertIn("on this data the test cannot tell yet", text)
        self.assertIn("Fisher's exact test gives p = 0.3147", text)
        self.assertIn("That is not below 0.05", text)
        self.assertIn("age_band = under_40, source = job_board: 7 of 10 selected (70.00%). "
                      "The impact ratio is 0.98: this group's rate divided by the reference "
                      "rate, where 1 means equal rates. That is at or above 0.8, so on this "
                      "data, these tests did not find a gap of this size.", text)
        self.assertIn("The reference is age_band = under_40, source = referral: 5 of 7 "
                      "selected (71.43%)", text)
        # One paragraph per comparison, and the reading is the same every time.
        self.assertEqual(text.count("The impact ratio is"), 2)
        self.assertEqual(text, self.read("screening example"))

    def test_clear_gap_and_close_rates(self):
        text = self.read("clear gap")
        self.assertIn("source = job_board: 10 of 100 selected (10.00%). The impact ratio "
                      "is 0.1667", text)
        self.assertIn("these tests found a gap of this size", text)
        self.assertIn("The whole interval is below 0.8.", text)
        self.assertIn("That is below 0.05, so a split this uneven would be unusual", text)
        self.assertNotIn("cannot tell yet", text)
        text = self.read("close rates")
        self.assertIn("these tests did not find a gap of this size", text)
        self.assertIn("This does not show that the rates are equal.", text)

    def test_interval_boundaries_and_all_suppressed(self):
        self.assertIn("The whole interval is at or above 0.8.", self.read("all advanced"))
        self.assertIn("It holds ratios below 0.8 but stays below 1.0.",
                      self.read("near threshold"))
        hidden = self.read("all hidden")
        self.assertIn("These groups are named only.", hidden)
        self.assertNotIn("The reference is", hidden)

    def test_undefined_ratio_is_explained(self):
        text = self.read("nobody advanced")
        self.assertIn("the impact ratio is undefined and the four-fifths threshold does "
                      "not apply", text)
        self.assertNotIn("found a gap", text)

    def test_suppressed_groups_are_named_without_numbers(self):
        rows = json.loads(make_report(self.dir, *SYNTHETIC["small groups"],
                                      outcome="advanced").read_bytes())["rows"]
        hidden = [r["group"] for r in rows if r["status"] == "suppressed"]
        self.assertIn({"source": "referral", "shift": "night"}, hidden)
        text = self.read("small groups")
        suppressed = re.findall(r"Suppressed: [^.]*\.[^.]*\.[^.]*\.", text)
        self.assertEqual(len(suppressed), 3, text)
        for sentence in suppressed:
            self.assertNotRegex(sentence, r"[0-9]")
        self.assertIn("Suppressed: source = referral, shift = night. This group is named "
                      "only.", text)

    def test_report_rejects_malformed_input(self):
        good = make_report(self.dir, DATA, "g")
        report = json.loads(good.read_bytes())
        cases = {
            "not json": b"{",
            "not a report": b'{"rows":[]}',
            "row missing a field": json.dumps(
                {**report, "rows": [{"group": {"g": "A"}, "status": "comparison"}]}).encode(),
            "reference row has a note": json.dumps(
                {**report, "rows": [report["rows"][0],
                                    {**report["rows"][1], "uncertainty": False}]}).encode(),
            "reference is a list": json.dumps(
                {**report, "rows": [{**row, "reference": [1, 2]}
                                    for row in report["rows"]]}).encode(),
        }
        for name, data in cases.items():
            with self.subTest(name):
                path = self.dir / "bad.json"
                path.write_bytes(data)
                code, out, err = call("report", str(path))
                self.assertEqual(code, 2)
                self.assertIn("malformed report", err)
                self.assertNotIn("FairProof", err)
                if data.startswith(b'{"'):
                    self.assertIn("not an Evenways schema 1 report", err)
                self.assertEqual(out, "")
        code, _, err = call("report", str(good), "--key", "k.pem")
        self.assertEqual(code, 2)
        self.assertIn("needs --pdf", err)
        # A --pdf path with no file name is a usage error, not a traceback.
        for path in ["", "."]:
            with self.subTest(pdf=path):
                code, out, err = call("report", str(good), "--pdf", path)
                self.assertEqual(code, 2)
                self.assertIn("--pdf needs a file name", err)
                self.assertNotIn("Traceback", err)
                self.assertEqual(out, "")

    def test_report_rejects_a_note_that_is_not_text(self):
        report = json.loads(make_report(self.dir, DATA, "g").read_bytes())
        self.assertIn("comparison", [row["status"] for row in report["rows"]])
        pdf = self.dir / "out.pdf"
        for value in [123, True, ["x"], {"x": 1}]:
            rows = [{**row, "uncertainty": value} if row["status"] == "comparison" else row
                    for row in report["rows"]]
            path = self.dir / "bad.json"
            path.write_bytes(json.dumps({**report, "rows": rows}).encode())
            for extra in [(), ("--pdf", str(pdf))]:
                with self.subTest(value=value, extra=extra):
                    code, out, err = call("report", str(path), *extra)
                    self.assertEqual(code, 2)
                    self.assertIn("malformed report", err)
                    self.assertNotIn("Traceback", err)
                    self.assertEqual(out, "")
                    self.assertFalse(pdf.exists())


class WordingGuardTests(unittest.TestCase):
    def test_guard_matches_banned_words_and_allows_the_product_name(self):
        for word in ["Fair", "fairness", "AUDIT", "audited", "Compliance", "ADMT-ready",
                     "anonymised", "de-identified", "privacy protection", "legally",
                     "lending", "loan", "certified", "certification", "compliant",
                     "unbiased", "anonymized", "ADMT-READY", "Anonymised",
                     "bias audit", "independent audit", "legal advice"]:
            self.assertRegex(word, BANNED)
        self.assertIsNone(BANNED.search("Evenways fairproof unfair-ish"))

    def test_reading_and_pdf_text_use_no_banned_words(self):
        from fairproof import LIMITS, pdf_sections, reading_text

        with tempfile.TemporaryDirectory() as folder:
            for name, (csv_text, *groups) in SYNTHETIC.items():
                report = json.loads(make_report(folder, csv_text, *groups,
                                                outcome="advanced").read_bytes())
                for signed in (None, ("ab" * 32, "report.json", "report.json.sig",
                                      "report.pdf", "report.pdf.sig")):
                    sections, signature = pdf_sections(report, "report.json", "0" * 64,
                                                       "2026-12-22", signed)
                    texts = [reading_text(sections)]
                    texts += [text for _, paragraphs in sections for text in paragraphs]
                    texts += ["".join(t for t, _ in runs) for runs in signature]
                    for text in texts:
                        with self.subTest(report=name, signed=bool(signed)):
                            self.assertIsNone(BANNED.search(text), text)
                (Path(folder) / "report.json").unlink()
        limits = " ".join(LIMITS)
        self.assertIn("statistics on the buyer's data only", limits)
        self.assertIn("gives no reading of any law", limits)
        self.assertIn("no verdict on the model", limits)
        self.assertIn("reduces but does not remove the risk of identifying people", limits)

    @unittest.skipUnless(HAS_PDF, "needs the pdf extra: pip install fairproof[pdf]")
    def test_rendered_pdf_text_uses_no_banned_words(self):
        self.check_rendered_pdfs(signed=False)

    @unittest.skipUnless(HAS_PDF and HAS_CRYPTO, "needs both pdf and sign extras")
    def test_signed_pdf_limits_and_wording(self):
        self.check_rendered_pdfs(signed=True)

    def check_rendered_pdfs(self, signed):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, EPOCH):
            extra = ()
            if signed:
                self.assertEqual(call("keygen", "--out", folder)[0], 0)
                extra = ("--key", str(Path(folder) / "private.pem"))
            for name, (csv_text, *groups) in SYNTHETIC.items():
                report = make_report(folder, csv_text, *groups, outcome="advanced",
                                     name=name.replace(" ", "_") + ".json")
                pdf = Path(folder) / (report.stem + ".pdf")
                if signed:
                    self.assertEqual(call("sign", str(report), *extra)[0], 0)
                self.assertEqual(call("report", str(report), "--pdf", str(pdf), *extra)[0], 0)
                text = pdf_text(pdf.read_bytes())
                with self.subTest(report=name):
                    self.assertIn("Limits", text)
                    limits = text.split("Limits", 1)[1].split("Signature", 1)[0]
                    statement = ("Evenways sees only the summary results and cannot confirm "
                                 "the underlying decisions")
                    if signed:
                        self.assertIn(statement, limits)
                    else:
                        self.assertNotIn(statement, text)
                    self.assertIsNone(BANNED.search(text), BANNED.search(text))


@unittest.skipUnless(HAS_PDF, "needs the pdf extra: pip install fairproof[pdf]")
class PdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.report = make_report(self.dir, *SYNTHETIC["screening example"],
                                  outcome="advanced")
        self.pdf = self.dir / "report.pdf"

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, out=None):
        with mock.patch.dict(os.environ, EPOCH):
            return call("report", str(self.report), "--pdf", str(out or self.pdf))

    def test_pdf_holds_every_section(self):
        import hashlib

        from fairproof import __version__

        code, out, err = self.render()
        self.assertEqual(code, 0, err)
        self.assertIn("(unsigned)", out)
        data = self.pdf.read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        text = pdf_text(data)
        digest = hashlib.sha256(self.report.read_bytes()).hexdigest()
        for expected in [
            "Statistical disparity report",
            "Report file: report.json", f"SHA-256 of the report file: {digest}",
            "Date: 2025-12-22 (UTC)", f"Evenways (fairproof) {__version__} made this PDF",
            "Results", "95% ratio interval", "0.4667", "[0.1719, 1.284]", "suppressed",
            "Plain-language reading", "these tests found a gap of this size",
            "Methods", "Beta(1,1)", "Limits", "statistics on the buyer's data only",
            "Signature", "Unsigned. This PDF carries no signature",
        ]:
            self.assertIn(expected, text)
        self.assertNotIn("FairProof", text)
        self.assertIn(f"/Creator (Evenways \\(fairproof\\) {__version__})".encode(), data)
        self.assertNotIn(b"/CreationDate (D:2000", data)
        self.assertIn(b"/CreationDate (D:20251222", data)

    def test_pdf_is_repeatable_with_source_date_epoch(self):
        self.assertEqual(self.render()[0], 0)
        self.assertEqual(self.render(self.dir / "again.pdf")[0], 0)
        self.assertEqual(self.pdf.read_bytes(), (self.dir / "again.pdf").read_bytes())

    def test_markup_in_group_names_is_text(self):
        csv = "g,y\n" + sample("<b>A&B</b>", 1, 6) + sample("C", 5, 6)
        self.report = make_report(self.dir, csv, "g", name="markup.json")
        self.assertEqual(self.render()[0], 0)
        # Escaped markup is drawn in pieces, so compare without spaces.
        self.assertIn("g=<b>A&B</b>:1of6selected",
                      pdf_text(self.pdf.read_bytes()).replace(" ", ""))

    def test_very_long_group_name_splits_across_pages(self):
        # One group name, from the buyer's CSV, longer than a page holds in its cell.
        csv = "g,y\n" + sample("A" * 1600, 3, 6) + sample("B", 5, 6)
        self.report = make_report(self.dir, csv, "g", name="long.json")
        code, out, err = self.render()
        self.assertEqual(code, 0, err)
        self.assertIn("(unsigned)", out)
        self.assertTrue(self.pdf.read_bytes().rstrip().endswith(b"%%EOF"))

    def test_layout_error_exits_2_and_writes_nothing(self):
        from reportlab.platypus import SimpleDocTemplate
        from reportlab.platypus.doctemplate import LayoutError

        with mock.patch.object(SimpleDocTemplate, "build",
                               side_effect=LayoutError("Flowable too large")):
            code, out, err = self.render()
        self.assertEqual(code, 2)
        self.assertIn("cannot lay out a PDF of report.json", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(out, "")
        self.assertFalse(self.pdf.exists())

    def test_refuses_to_overwrite_and_rejects_bad_epoch(self):
        self.pdf.write_bytes(b"keep")
        code, _, err = self.render()
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        self.assertEqual(self.pdf.read_bytes(), b"keep")
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "yesterday"}):
            code, _, err = call("report", str(self.report), "--pdf", str(self.dir / "x.pdf"))
        self.assertEqual(code, 2)
        self.assertIn("SOURCE_DATE_EPOCH", err)
        self.assertFalse((self.dir / "x.pdf").exists())


@unittest.skipUnless(HAS_PDF and HAS_CRYPTO,
                     "needs the pdf and sign extras: pip install fairproof[pdf,sign]")
class PdfSigningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.report = make_report(self.dir, *SYNTHETIC["screening example"],
                                  outcome="advanced")
        # Throwaway keys in a temporary folder, never a real issuing key.
        for name in ("keys", "other"):
            self.assertEqual(call("keygen", "--out", str(self.dir / name))[0], 0)
        self.key = self.dir / "keys" / "private.pem"
        self.public = self.dir / "keys" / "public.pem"
        self.assertEqual(call("sign", str(self.report), "--key", str(self.key))[0], 0)
        self.pdf = self.dir / "report.pdf"
        self.pdf_sig = self.dir / "report.pdf.sig"

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, key=None):
        with mock.patch.dict(os.environ, EPOCH):
            return call("report", str(self.report), "--pdf", str(self.pdf),
                        "--key", str(key or self.key))

    def verify_pdf(self, pubkey=None):
        return call("verify", str(self.pdf), "--sig", str(self.pdf_sig),
                    "--pubkey", str(pubkey or self.public))

    def test_round_trip(self):
        code, out, err = self.render()
        self.assertEqual(code, 0, err)
        key = json.loads(self.pdf_sig.read_bytes())["key_fingerprint"]
        self.assertIn(f"signed by key {key}", out)
        code, out, err = self.verify_pdf()
        self.assertEqual((code, out.strip()), (0, f"valid, issued by key {key}"), err)
        # The PDF names the key and how to check both files.
        text = pdf_text(self.pdf.read_bytes())
        self.assertIn(key, text)
        self.assertIn("install Evenways (its package and command are named fairproof)", text)
        self.assertNotIn("FairProof", text)
        self.assertIn("fairproof verify report.json --sig report.json.sig --pubkey "
                      "public.pem", text)
        self.assertIn("fairproof verify report.pdf --sig report.pdf.sig --pubkey "
                      "public.pem", text)
        self.assertNotIn("Unsigned", text)
        # The JSON report's own signature still verifies.
        self.assertEqual(call("verify", str(self.report), "--sig",
                              str(self.report) + ".sig", "--pubkey", str(self.public))[0], 0)

    def test_edited_pdf_or_wrong_key_fails(self):
        self.assertEqual(self.render()[0], 0)
        self.assertEqual(self.verify_pdf(self.dir / "other" / "public.pem")[0], 1)
        data = self.pdf.read_bytes()
        middle = len(data) // 2
        self.pdf.write_bytes(data[:middle] + bytes([data[middle] ^ 1]) + data[middle + 1:])
        code, _, err = self.verify_pdf()
        self.assertEqual(code, 1)
        self.assertIn("edited after signing", err)

    def test_report_signature_must_match_the_key(self):
        # The report was signed by keys/, not other/.
        code, _, err = self.render(self.dir / "other" / "private.pem")
        self.assertEqual(code, 1)
        self.assertIn("names key", err)
        # An edited report no longer matches its signature.
        self.report.write_bytes(self.report.read_bytes().replace(b'"selected":3', b'"selected":4'))
        code, _, err = self.render()
        self.assertEqual(code, 1)
        self.assertIn("does not match", err)
        # No signature file at all.
        Path(str(self.report) + ".sig").unlink()
        code, _, err = self.render()
        self.assertEqual(code, 2)
        self.assertIn("cannot read signature file", err)
        self.assertFalse(self.pdf.exists())
        self.assertFalse(self.pdf_sig.exists())

    def test_bytes_after_eof_are_not_a_pdf(self):
        from cryptography.hazmat.primitives import serialization

        from fairproof import canonical, signature_record

        self.assertEqual(self.render()[0], 0)
        key = serialization.load_pem_private_key(self.key.read_bytes(), password=None)
        pdf = self.pdf.read_bytes()
        xref = int(re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", pdf)[1])
        text = b"We certify compliance.\n"
        for extra in [text,
                      # Point a new startxref back at the real xref table.
                      text + b"startxref\n%d\n%%%%EOF\n" % xref,
                      # Or add an xref section of its own after the text.
                      text + appended_xref(len(pdf) + len(text))]:
            with self.subTest(extra=extra):
                data = pdf + extra
                self.pdf.write_bytes(data)
                self.pdf_sig.write_bytes(canonical(signature_record(key, data,
                                                                    serialization)))
                code, out, err = self.verify_pdf()
                self.assertEqual(code, 2)
                self.assertIn("not a canonical Evenways schema 1 report or a PDF", err)
                self.assertEqual(out, "")

    def test_non_canonical_report_is_not_signed(self):
        from cryptography.hazmat.primitives import serialization

        from fairproof import canonical, signature_record

        # A pretty-printed copy of the report, signed by the same key outside fairproof.
        pretty = json.dumps(json.loads(self.report.read_bytes()), indent=2).encode("utf-8")
        self.report.write_bytes(pretty)
        key = serialization.load_pem_private_key(self.key.read_bytes(), password=None)
        report_sig = Path(str(self.report) + ".sig")
        report_sig.write_bytes(canonical(signature_record(key, pretty, serialization)))
        # fairproof verify rejects those bytes, so a PDF must not point readers at them.
        code, _, err = call("verify", str(self.report), "--sig", str(report_sig),
                            "--pubkey", str(self.public))
        self.assertEqual(code, 2, err)
        code, out, err = self.render()
        self.assertEqual(code, 2)
        self.assertIn("not in canonical form", err)
        self.assertEqual(out, "")
        self.assertFalse(self.pdf.exists())
        self.assertFalse(self.pdf_sig.exists())

    def test_existing_pdf_signature_is_kept_and_no_pdf_left(self):
        self.pdf_sig.write_bytes(b"keep")
        code, _, err = self.render()
        self.assertEqual(code, 2)
        self.assertIn("refusing to overwrite", err)
        self.assertEqual(self.pdf_sig.read_bytes(), b"keep")
        self.assertFalse(self.pdf.exists())


class MissingPdfExtraTests(unittest.TestCase):
    def test_pdf_without_extra_explains_install(self):
        blocked = {name: None for name in list(sys.modules) if name.startswith("reportlab")}
        blocked["reportlab"] = None
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(sys.modules, blocked):
            report = make_report(folder, DATA, "g")
            pdf = Path(folder) / "report.pdf"
            code, _, err = call("report", str(report), "--pdf", str(pdf))
            self.assertEqual(code, 2)
            self.assertIn("pip install 'fairproof[pdf]'", err)
            self.assertFalse(pdf.exists())
            # The plain-language reading needs no extra.
            code, out, _ = call("report", str(report))
            self.assertEqual(code, 0)
            self.assertIn("The reference is g = B", out)
