"""Local selection rate comparisons for binary decisions."""

import argparse
import base64
import binascii
import csv
import hashlib
import json
import os
import re
import sys
import textwrap
from collections import Counter
from contextlib import suppress
from datetime import datetime, timezone
from io import BytesIO
from fractions import Fraction
from itertools import combinations
from pathlib import Path

import numpy as np
from scipy.stats import fisher_exact

__version__ = "0.3.0"
SCHEMA_VERSION = 1
SIGNATURE_FORMAT = "fairproof-signature-1"
INSTALL_SIGN = "signing needs the optional extra: pip install 'fairproof[sign]'"
INSTALL_PDF = "PDF output needs the optional extra: pip install 'fairproof[pdf]'"
REPORT_FIELDS = ("schema_version", "tool", "tool_version", "outcome", "groups",
                 "min_cell", "rows")
ROW_STATUSES = ("reference", "comparison", "suppressed")
FINGERPRINT = re.compile(r"[0-9a-f]{64}")


def read_decisions(path, outcome, groups):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = [name.strip() for name in next(reader, [])]
        if not header or len(set(header)) != len(header) or "" in header:
            raise ValueError("expected a header with distinct, nonempty column names")
        for name in [outcome, *groups]:
            if name not in header:
                found = ", ".join(map(repr, header))
                raise ValueError(f"missing column {name!r}. Columns found: {found}")
        counts = Counter()
        excluded = 0
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f"line {reader.line_num}: wrong number of fields")
            record = dict(zip(header, row))
            selected = record[outcome].strip()
            if selected not in ("0", "1"):
                raise ValueError(f"line {reader.line_num}: outcome must be 0 or 1")
            values = tuple(record[name].strip() for name in groups)
            if not all(values):
                excluded += 1
                continue
            counts[values, int(selected)] += 1
        if excluded:
            # Keep stdout and the schema-1 report clean for existing verifiers.
            noun = "row" if excluded == 1 else "rows"
            print(f"Excluded {excluded} {noun} with missing group values.", file=sys.stderr)
        if not counts:
            raise ValueError("expected at least one decision with all group values")
        return counts


def ratio_interval(cell, reference, rng):
    def draw(counts):
        rejected, selected = counts
        return rng.beta(selected + 1, rejected + 1, size=50_000)

    ratios = draw(cell) / draw(reference)
    return np.quantile(ratios, [0.025, 0.975]).tolist()


def compare(columns, cells, suppressed, rng):
    # Sort before max so tied rates have a stable reference across file orders.
    keys = sorted(cells)
    rates = {
        key: Fraction(cells[key][1], sum(cells[key]))
        for key in keys if key not in suppressed
    }
    ref = max(rates, key=rates.get, default=None)
    for key in keys:
        group = dict(zip(columns, key))
        if key not in rates:
            yield {"group": group, "status": "suppressed"}
            continue

        cell = cells[key]
        ratio = rates[key] / rates[ref] if rates[ref] else None
        flag = ratio < Fraction(4, 5) if key != ref and ratio is not None else None
        p_value = interval = uncertainty = result = None
        if key != ref:
            p_value = float(fisher_exact([cell, cells[ref]], alternative="two-sided").pvalue)
            interval = ratio_interval(cell, cells[ref], rng)
            if interval[0] < 0.8 and interval[1] >= 1:
                uncertainty = "can't tell yet"
            if flag is not None:
                finding = "found" if flag else "did not find"
                result = f"on this data, these tests {finding} a gap of this size"

        yield {
            "group": group,
            "status": "reference" if key == ref else "comparison",
            "reference": dict(zip(columns, ref)),
            "count": sum(cell),
            "selected": cell[1],
            "rate": float(rates[key]),
            "impact_ratio": float(ratio) if ratio is not None else None,
            "four_fifths_flag": flag,
            "p_value": p_value,
            "interval": interval,
            "uncertainty": uncertainty,
            "result": result,
        }


def analyze(counts, groups, minimum):
    rng = np.random.default_rng(42)
    # Hide every subtotal containing a small full intersection, so no
    # published count depends on the decisions in that intersection.
    totals = Counter()
    for (values, _), n in counts.items():
        totals[values] += n
    small = {values for values, n in totals.items() if n < minimum}
    for size in range(1, len(groups) + 1):
        for indexes in combinations(range(len(groups)), size):
            columns = [groups[i] for i in indexes]
            cells = {}
            suppressed = set()
            for (values, selected), n in counts.items():
                key = tuple(values[i] for i in indexes)
                if values in small:
                    suppressed.add(key)
                cells.setdefault(key, [0, 0])[selected] += n
            yield from compare(columns, cells, suppressed, rng)


def label(group):
    return ", ".join(f"{k!r}={v!r}" for k, v in group.items())


TABLE_HEADER = ["Group", "N", "Selected", "Rate", "Reference", "Ratio",
                "<0.8", "Fisher p", "95% ratio interval", "Note"]


def table_rows(rows, name=label):
    """The results table as strings, one list per row, without the header."""
    table = []
    for row in rows:
        group = name(row["group"])
        if row["status"] == "suppressed":
            table.append([group, *(["-"] * 8), "suppressed"])
            continue
        ratio, p, interval = row["impact_ratio"], row["p_value"], row["interval"]
        note = "reference" if row["status"] == "reference" else row["uncertainty"]
        table.append([
            group, str(row["count"]), str(row["selected"]), f"{row['rate']:.2%}",
            name(row["reference"]), "-" if ratio is None else f"{ratio:.4g}",
            {True: "yes", False: "no", None: "-"}[row["four_fifths_flag"]],
            "-" if p is None else f"{p:.4g}",
            "-" if interval is None else f"[{interval[0]:.4g}, {interval[1]:.4g}]",
            note or "",
        ])
    return table


def print_table(rows):
    table = [TABLE_HEADER, *table_rows(rows)]
    findings = {}
    for row in rows:
        if row.get("result"):
            findings[{True: "yes", False: "no"}[row["four_fifths_flag"]]] = row["result"]
    widths = [max(map(len, column)) for column in zip(*table)]
    for line in table:
        print("  ".join(v.ljust(w) for v, w in zip(line, widths)).rstrip())
    for flag, result in findings.items():
        print(f"<0.8 = {flag} means {result}.")


def canonical(value):
    """The exact bytes of a report: sorted keys, no spaces, UTF-8, one newline."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)
    return text.encode("utf-8") + b"\n"


def reject_constant(name):
    raise ValueError(f"{name} is not allowed in JSON")


def load_json(data):
    """Parse strict UTF-8 JSON and return (value, its canonical bytes).

    Raises ValueError for anything else: NaN or Infinity, numbers too large for
    a double, lone surrogates, or nesting deeper than Python can follow.
    """
    try:
        value = json.loads(data.decode("utf-8"), parse_constant=reject_constant)
        return value, canonical(value)
    except UnicodeEncodeError:
        raise ValueError("lone surrogate in a string") from None
    except RecursionError:
        raise ValueError("nested too deeply") from None


VISIBLE_FIELDS = {"group", "status", "reference", "count", "selected", "rate",
                  "impact_ratio", "four_fifths_flag", "p_value", "interval",
                  "uncertainty", "result"}


def number(value, maximum=1):
    # Exclude bool and integers too large for the numeric formatters.
    return type(value) in (int, float) and 0 <= value <= maximum


def group_mapping(value):
    return (isinstance(value, dict) and bool(value)
            and all(isinstance(v, str) and v.strip() for v in value.values()))


def row_problem(row, groups):
    if not isinstance(row, dict) or row.get("status") not in ROW_STATUSES:
        return "expected a row object with a known status"
    group = row.get("group")
    if not group_mapping(group) or not group.keys() <= groups:
        return "group must map group columns to nonempty strings"
    if row["status"] == "suppressed":
        if row.keys() != {"group", "status"}:
            return "suppressed rows must contain only group and status"
        return None
    if row.keys() != VISIBLE_FIELDS:
        return "expected exactly the fields " + ", ".join(sorted(VISIBLE_FIELDS))
    reference = row["reference"]
    if not group_mapping(reference) or reference.keys() != group.keys():
        return "reference must map the same columns as group to nonempty strings"
    count, selected = row["count"], row["selected"]
    if type(count) is not int or count < 1:
        return "count must be a positive integer"
    if type(selected) is not int or not 0 <= selected <= count:
        return "selected must be an integer between zero and count"
    if not number(row["rate"]):
        return "rate must be a number between zero and one"
    ratio = row["impact_ratio"]
    if ratio is not None and not number(ratio):
        return "impact_ratio must be null or a number between zero and one"
    if row["status"] == "reference":
        if reference != group:
            return "a reference row must name its own group"
        if any(row[k] is not None for k in ("four_fifths_flag", "p_value", "interval",
                                            "uncertainty", "result")):
            return "comparison fields must be null on a reference row"
        return None

    if not number(row["p_value"]):
        return "p_value must be a number between zero and one"
    interval = row["interval"]
    if (not isinstance(interval, list) or len(interval) != 2
            or not all(number(v, sys.float_info.max) for v in interval)
            or interval[0] > interval[1]):
        return "interval must contain two ordered, nonnegative finite numbers"
    if row["uncertainty"] is not None and not isinstance(row["uncertainty"], str):
        return "uncertainty must be a string or null"
    flag, result = row["four_fifths_flag"], row["result"]
    if ratio is None:
        if flag is not None or result is not None:
            return "four_fifths_flag and result must be null for an undefined ratio"
    elif not isinstance(flag, bool) or not isinstance(result, str):
        return "expected a boolean four_fifths_flag and a string result"
    return None


def report_problem(report):
    """Say why report is not a schema 1 Evenways report, or return None."""
    if not isinstance(report, dict):
        return "expected a JSON object"
    version = report.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        return f"schema_version must be the integer {SCHEMA_VERSION}"
    if sorted(report) != sorted(REPORT_FIELDS):
        return "expected exactly the fields " + ", ".join(REPORT_FIELDS)
    groups, min_cell, rows = report["groups"], report["min_cell"], report["rows"]
    if report["tool"] != "fairproof":
        return 'tool must be "fairproof"'
    if not isinstance(report["tool_version"], str) or not isinstance(report["outcome"], str):
        return "tool_version and outcome must be strings"
    if not isinstance(groups, list) or not groups or not all(isinstance(g, str) for g in groups):
        return "groups must be a nonempty list of strings"
    columns = set(groups)
    if len(columns) != len(groups) or report["outcome"] in columns:
        return "expected distinct group and outcome columns"
    if type(min_cell) is not int or min_cell < 1:
        return "min_cell must be an integer of at least 1"
    if not isinstance(rows, list):
        return "rows must be a list"
    if not rows:
        return "rows cannot be empty"
    for index, row in enumerate(rows, 1):
        problem = row_problem(row, columns)
        if problem:
            return f"row {index}: {problem}"
    return None


def build_report(rows, outcome, groups, min_cell):
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "fairproof",
        "tool_version": __version__,
        "outcome": outcome,
        "groups": list(groups),
        "min_cell": min_cell,
        "rows": rows,
    }


def fail(code, message):
    print(f"fairproof: {message}", file=sys.stderr)
    sys.exit(code)


def load_crypto():
    try:
        from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError:
        fail(2, INSTALL_SIGN)
    return InvalidSignature, UnsupportedAlgorithm, serialization, ed25519


def fingerprint(public_key, serialization):
    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()


def write_new(path, data, mode=0o644, undo=None):
    """Create path with data; never replace an existing file or follow a link.

    On failure, remove the partly written file, and the file undo if given.
    """
    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOFOLLOW", 0))
    try:
        fd = os.open(path, flags, mode)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
        except BaseException:
            with suppress(OSError):
                os.unlink(path)
            raise
    except OSError as exc:
        if undo is not None:
            with suppress(OSError):
                os.unlink(undo)
        if isinstance(exc, FileExistsError):
            fail(2, f"refusing to overwrite {path}")
        fail(2, f"cannot write {path}: {exc.strerror or exc}")


def read_bytes(path, what):
    try:
        return path.read_bytes()
    except OSError as exc:
        fail(2, f"cannot read {what} {path}: {exc.strerror}")


def keygen(args):
    _, _, serialization, ed25519 = load_crypto()
    private_path, public_path = args.out / "private.pem", args.out / "public.pem"
    for path in (private_path, public_path):
        if os.path.lexists(path):
            fail(2, f"refusing to overwrite {path}")
    try:
        args.out.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        fail(2, f"cannot create {args.out}: {exc.strerror}")
    key = ed25519.Ed25519PrivateKey.generate()
    public_key = key.public_key()
    write_new(private_path, key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()), mode=0o600)
    # A key pair is written whole or not at all.
    write_new(public_path, public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo),
        undo=private_path)
    print(f"wrote {private_path} (keep this file private) and {public_path}")
    print(f"key fingerprint {fingerprint(public_key, serialization)}")


def sign(args):
    _, unsupported, serialization, ed25519 = load_crypto()
    data = read_bytes(args.report, "report")
    try:
        report, text = load_json(data)
    except ValueError as exc:
        fail(2, f"malformed report {args.report}: not strict UTF-8 JSON ({exc})")
    problem = report_problem(report)
    if problem:
        fail(2, f"malformed report {args.report}: not an Evenways schema "
                f"{SCHEMA_VERSION} report ({problem})")
    if text != data:
        fail(2, f"report {args.report} is not in canonical form; "
                "write it with fairproof run ... --out <file>")
    key = load_private_key(args.key, unsupported, serialization, ed25519)
    record = signature_record(key, data, serialization)
    out = args.out or args.report.with_name(args.report.name + ".sig")
    write_new(out, canonical(record))
    print(f"wrote {out}, signed by key {record['key_fingerprint']}")


def load_private_key(path, unsupported, serialization, ed25519):
    try:
        key = serialization.load_pem_private_key(read_bytes(path, "key"), password=None)
    except (ValueError, TypeError, unsupported):
        key = None
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        fail(2, f"malformed private key {path}: expected an unencrypted Ed25519 PEM key")
    return key


def signature_record(key, data, serialization):
    return {
        "format": SIGNATURE_FORMAT,
        "algorithm": "ed25519",
        "key_fingerprint": fingerprint(key.public_key(), serialization),
        "signature": base64.b64encode(key.sign(data)).decode("ascii"),
    }


def read_signature(path):
    """Return (claimed key fingerprint, signature bytes) from a signature file."""
    # Every message below is fixed text: nothing from the signature file is printed.
    try:
        record, _ = load_json(read_bytes(path, "signature file"))
        if not isinstance(record, dict) or record.get("format") != SIGNATURE_FORMAT:
            raise ValueError(f"expected format {SIGNATURE_FORMAT}")
        if record.get("algorithm") != "ed25519":
            raise ValueError("expected algorithm ed25519")
        claimed = record.get("key_fingerprint")
        if not isinstance(claimed, str) or not FINGERPRINT.fullmatch(claimed):
            raise ValueError("key_fingerprint must be 64 lowercase hex characters")
        encoded = record.get("signature")
        if not isinstance(encoded, str):
            raise ValueError("missing signature")
        try:
            signature = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("signature is not base64") from None
        if base64.b64encode(signature).decode("ascii") != encoded:
            raise ValueError("signature is not canonical base64")
        if len(signature) != 64:
            raise ValueError("signature must be 64 bytes")
    except ValueError as exc:
        fail(2, f"malformed signature file {path}: {exc}")
    return claimed, signature


PDF_WHITESPACE = b"\x00\t\n\f\r "
PDF_SPACE = rb"[\x00\t\n\f\r ]"
PDF_EOL = rb"(?:\r\n|\r|\n)"
PDF_HEADER = re.compile(rb"%PDF-(?:1\.[0-7]|2\.0)[\r\n]")
PDF_TAIL = re.compile(rb"[\r\n]startxref" + PDF_SPACE + rb"+(\d{1,10})" + PDF_SPACE
                      + rb"+%%EOF" + PDF_SPACE + rb"*\Z")
PDF_XREF = re.compile(rb"xref[\t ]*" + PDF_EOL + rb"0 ([1-9]\d{0,6})[\t ]*" + PDF_EOL)
PDF_ENTRY = re.compile(rb"(\d{10}) (\d{5}) ([fn])(?: \r| \n|\r\n)")
PDF_TRAILER = re.compile(rb"trailer" + PDF_SPACE + rb"*<<(.*)>>", re.DOTALL)
PDF_SIZE = re.compile(rb"/Size" + PDF_SPACE + rb"+(\d{1,10})(?![\d.])")


def is_pdf(data):
    """True only for bytes laid out as a whole, single-revision PDF file.

    Evenways PDFs come from ReportLab, which writes one cross-reference table
    and no cross-reference streams, so that is all this accepts: a versioned
    header; exactly one %%EOF, at the end, with only whitespace after it; a final
    startxref that points at a line "xref" with one subsection from object 0;
    20-byte entries, each in-use one pointing at the start of a line
    "<number> <generation> obj" with an endobj before the next object or the
    xref; and then a trailer dictionary whose /Size is the number of entries.
    """
    if not PDF_HEADER.match(data) or data.count(b"%%EOF") != 1:
        return False
    tail = PDF_TAIL.search(data, max(0, len(data) - 1024))
    if tail is None:
        return False
    xref = int(tail.group(1))
    if not 0 < xref < tail.start() or data[xref - 1] not in b"\r\n":
        return False
    table = PDF_XREF.match(data, xref)
    if table is None:
        return False
    size, at = int(table.group(1)), table.end()
    if at + 20 * size > tail.start():
        return False
    places = []
    for number in range(size):
        entry = PDF_ENTRY.match(data, at)
        if entry is None:
            return False
        at = entry.end()
        place, generation, kind = int(entry.group(1)), int(entry.group(2)), entry.group(3)
        if number == 0 or kind == b"f":
            if number == 0 and kind != b"f":
                return False
            continue
        if not (0 < place < xref and data[place - 1] in b"\r\n"
                and data.startswith(b"%d %d obj" % (number, generation), place)):
            return False
        places.append(place)
    # Each object ends before the next one starts (one pass over the bytes).
    places.sort()
    for start, end in zip(places, places[1:] + [xref]):
        if data.find(b"endobj", start, end) == -1:
            return False
    trailer = PDF_TRAILER.fullmatch(data[at:tail.start()].strip(PDF_WHITESPACE))
    if trailer is None:
        return False
    return bool(places) and PDF_SIZE.findall(trailer.group(1)) == [b"%d" % size]


def verify(args):
    invalid_signature, unsupported, serialization, ed25519 = load_crypto()
    data = read_bytes(args.report, "report")
    claimed, signature = read_signature(args.sig)
    try:
        public_key = serialization.load_pem_public_key(read_bytes(args.pubkey, "public key"))
    except (ValueError, TypeError, unsupported):
        public_key = None
    if not isinstance(public_key, ed25519.Ed25519PublicKey):
        fail(2, f"malformed public key {args.pubkey}: expected an Ed25519 PEM public key")
    actual = fingerprint(public_key, serialization)
    if claimed != actual:
        fail(1, f"invalid: wrong key; the signature names key {claimed}, "
                f"but {args.pubkey} is key {actual}")
    try:
        public_key.verify(signature, data)
    except invalid_signature:
        fail(1, "invalid: the report was edited after signing, "
                "or the signature file was altered")
    # The key signed these bytes; check they are a report or a PDF before calling them one.
    try:
        report, text = load_json(data)
    except ValueError:
        problem = "expected strict UTF-8 JSON or a PDF"
    else:
        problem = report_problem(report) if text == data else "JSON is not in canonical form"
    if problem and not is_pdf(data):
        fail(2, f"malformed report {args.report}: the signature matches, but the bytes "
                f"are not a canonical Evenways schema {SCHEMA_VERSION} report or a PDF "
                f"({problem})")
    print(f"valid, issued by key {actual}")


def column_order(columns):
    """Sort a group's column names in the order given to run (reports sort them)."""
    rank = {column: i for i, column in enumerate(columns)}
    return lambda group: sorted(group, key=lambda k: (rank.get(k, len(rank)), k))


def describer(columns):
    """Name groups in prose: 'source = referral, shift = night'."""
    order = column_order(columns)
    return lambda group: ", ".join(f"{k} = {group[k]}" for k in order(group))


def comparison_reading(row, describe):
    """One plain-English paragraph for one comparison row."""
    group, ratio, p_value = describe(row["group"]), row["impact_ratio"], row["p_value"]
    low, high = row["interval"]
    parts = [f"{group}: {row['selected']} of {row['count']} selected ({row['rate']:.2%})."]
    if ratio is None:
        parts.append("No group shown in this breakdown had anyone selected, so the impact "
                     "ratio is undefined and the four-fifths threshold does not apply.")
    else:
        parts.append(f"The impact ratio is {ratio:.4g}: this group's rate divided by "
                     "the reference rate, where 1 means equal rates.")
        if row["four_fifths_flag"]:
            parts.append("That is below 0.8, so on this data, these tests found a gap "
                         "of this size.")
        else:
            parts.append("That is at or above 0.8, so on this data, these tests did not "
                         "find a gap of this size.")
    parts.append(f"The 95% interval for the ratio runs from {low:.4g} to {high:.4g}.")
    if low < 0.8 and high >= 1:
        parts.append("That interval is wide: it holds ratios below 0.8 and also 1.0, "
                     "so on this data the test cannot tell yet whether the true ratio "
                     "is below 0.8 or at 1.0 (equal rates). Small groups often give this "
                     "result; more decisions narrow the interval.")
    elif high < 0.8:
        parts.append("The whole interval is below 0.8.")
    elif low >= 0.8:
        parts.append("The whole interval is at or above 0.8.")
    else:
        parts.append("It holds ratios below 0.8 but stays below 1.0.")
    parts.append(f"Fisher's exact test gives p = {p_value:.4g}: if both groups had the same "
                 "odds of selection, a split at least this uneven would turn up with "
                 f"probability {p_value:.4g}.")
    if p_value < 0.05:
        parts.append("That is below 0.05, so a split this uneven would be unusual if the "
                     "odds were equal. It does not show what caused the gap.")
    else:
        parts.append("That is not below 0.05, so a split this uneven would not be unusual "
                     "if the odds were equal. This does not show that the rates are equal.")
    return " ".join(parts)


def reading(report):
    """Plain-English paragraphs for a schema 1 report, as (heading, paragraphs) pairs.

    Built from the numbers alone, with fixed wording, so the same report always
    reads the same way. Suppressed groups are named, never given numbers.
    """
    describe, order = describer(report["groups"]), column_order(report["groups"])
    grouped = {}
    for row in report["rows"]:
        grouped.setdefault(tuple(order(row["group"])), []).append(row)
    sections = []
    for columns, rows in grouped.items():
        paragraphs = []
        references = [r for r in rows if r["status"] == "reference"]
        comparisons = [r for r in rows if r["status"] == "comparison"]
        hidden = [describe(r["group"]) for r in rows if r["status"] == "suppressed"]
        for ref in references:
            text = (f"The reference is {describe(ref['group'])}: {ref['selected']} of "
                    f"{ref['count']} selected ({ref['rate']:.2%}), the highest rate among "
                    "the groups shown in this breakdown.")
            if comparisons:
                text += " Each group below is compared with it."
            else:
                text += " No other group is shown, so there is nothing to compare."
            paragraphs.append(text)
        paragraphs.extend(comparison_reading(row, describe) for row in comparisons)
        if hidden:
            these = "This group is" if len(hidden) == 1 else "These groups are"
            paragraphs.append(
                f"Suppressed: {'; '.join(hidden)}. {these} named only. Counts and "
                "statistics are hidden because a group, or a smaller group inside it, "
                "falls below the minimum group size for this report.")
        sections.append(("By " + " and ".join(columns), paragraphs))
    return sections


METHODS = [
    "Selection rate: the number selected divided by the number of decisions in the "
    "group.",
    "Reference: in each breakdown, the shown group with the highest selection rate. "
    "Ties go to the first group in sorted order. Groups are compared only within their "
    "own breakdown, and each observed combination of the group columns is a breakdown "
    "of its own.",
    "Impact ratio and four-fifths threshold: a group's rate divided by the reference "
    "rate. The threshold marks an unrounded ratio below 0.8, an observed rate more than "
    "20% lower than the reference rate. It does not depend on the p-value or the "
    "interval.",
    "Fisher p: the two-sided Fisher exact test on the table of selected and "
    "not-selected counts in the group and the reference. Assuming equal odds of "
    "selection and fixed totals, it sums the probabilities of tables as likely as or "
    "less likely than the observed one.",
    "95% ratio interval: each rate gets a uniform Beta(1,1) prior updated with its "
    "counts. The endpoints are the 2.5th and 97.5th percentiles of 50,000 sampled rate "
    "ratios (NumPy seed 42 per run). \"Can't tell yet\" means the interval holds ratios "
    "below 0.8 and also 1.0.",
    "Small-cell suppression: a group with fewer decisions than the minimum group size "
    "is hidden, along with every subtotal that contains it, so subtraction within this "
    "report cannot give its counts back. Hidden groups are never a reference.",
]

LIMITS = [
    "This report gives statistics on the buyer's data only: the decisions in the one "
    "file it was run on.",
    "It gives no reading of any law or regulation and does not say whether a hiring "
    "process meets one.",
    "It gives no verdict on the model or process behind the decisions. It cannot show "
    "what caused a gap, and \"did not find a gap\" does not rule one out.",
    "The tests assume each decision is independent. They do not adjust for other "
    "factors, for choosing the reference from the same data, or for running many "
    "comparisons.",
    "Small-cell suppression reduces but does not remove the risk of identifying people. "
    "Group names stay visible, and other reports or totals for the same data can reveal "
    "hidden counts.",
]


def reading_text(sections):
    lines = []
    for heading, paragraphs in [*sections, ("Limits", LIMITS)]:
        lines.append(heading)
        for paragraph in paragraphs:
            lines.extend(["", textwrap.fill(paragraph, 79)])
        lines.append("")
    return "\n".join(lines)


def report_date():
    """Today's UTC date, or the date of SOURCE_DATE_EPOCH for repeatable output."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if not epoch:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        if not re.fullmatch(r"[0-9]+", epoch):
            raise ValueError
        return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, OverflowError, OSError):
        fail(2, "SOURCE_DATE_EPOCH must be a whole number of seconds since 1970")


def load_pdf():
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate,
                                        Table, TableStyle)
        from reportlab.platypus.doctemplate import LayoutError
    except ImportError:
        fail(2, INSTALL_PDF)
    return {"colors": colors, "letter": letter, "ParagraphStyle": ParagraphStyle,
            "styles": getSampleStyleSheet(), "KeepTogether": KeepTogether,
            "Paragraph": Paragraph, "SimpleDocTemplate": SimpleDocTemplate,
            "Table": Table, "TableStyle": TableStyle, "LayoutError": LayoutError}


def signature_text(signed):
    """The signature block: a list of paragraphs, each a list of (text, is_code) runs."""
    if signed is None:
        return [[("Unsigned. This PDF carries no signature, and it shows no signature "
                  "for the JSON report, so nothing here shows who issued the results or "
                  "that they are unchanged. The SHA-256 above only lets you compare the "
                  "report file against a checksum you got some other way.", False)]]
    key, report_name, report_sig, pdf_name, pdf_sig = signed
    return [
        [("The JSON report and this PDF are each signed with Ed25519 by key ", False),
         (key, True), (".", False)],
        [("To check the JSON report, install Evenways (its package and command are named "
          "fairproof) with the sign extra and run ", False),
         (f"fairproof verify {report_name} --sig {report_sig} --pubkey public.pem",
          True), (".", False)],
        [("To check this PDF, run ", False),
         (f"fairproof verify {pdf_name} --sig {pdf_sig} --pubkey public.pem", True),
         (". Each prints \"valid, issued by key\" and the fingerprint above when the "
          "file is unchanged.", False)],
        [("A signature shows which key signed and that the file has not changed since. "
          "Check the fingerprint against one you got from the issuer some other way. It "
          "says nothing about the decisions behind the data.", False)],
    ]


def pdf_sections(report, report_name, digest, date, signed):
    """Everything the PDF says, in order, as (heading, paragraphs) pairs.

    The results table is rendered between the details and the reading.
    """
    details = [
        f"Report file: {report_name}",
        f"SHA-256 of the report file: {digest}",
        f"Date: {date} (UTC)",
        f"Tool version: Evenways (fairproof) {report['tool_version']} computed the "
        f"results; Evenways (fairproof) {__version__} made this PDF.",
        f"Outcome column: {report['outcome']}. Group columns: "
        f"{', '.join(report['groups'])}. Minimum group size: {report['min_cell']}.",
    ]
    limits = list(LIMITS)
    if signed is not None:
        limits.append("When issuing a signed report, Evenways sees only the summary results "
                      "and cannot confirm the underlying decisions.")
    return [("Details", details), *reading(report), ("Methods", METHODS),
            ("Limits", limits)], signature_text(signed)


def render_pdf(report, report_name, digest, date, signed, lib):
    from xml.sax.saxutils import escape

    styles = lib["styles"]
    ParagraphStyle, Paragraph = lib["ParagraphStyle"], lib["Paragraph"]
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9.5, leading=12.5)
    cell = ParagraphStyle("cell", parent=body, fontSize=7, leading=8.5)
    heading = ParagraphStyle("heading", parent=styles["Heading2"], fontSize=12,
                             spaceBefore=10, spaceAfter=4)
    subheading = ParagraphStyle("subheading", parent=styles["Heading3"], fontSize=10,
                                spaceBefore=6, spaceAfter=2)
    sections, signature = pdf_sections(report, report_name, digest, date, signed)
    details, *readings, methods, limits = sections

    story = [Paragraph("Statistical disparity report", styles["Title"])]

    def add(title, paragraphs, style=heading):
        story.append(Paragraph(escape(title), style))
        story.extend(Paragraph(escape(text), body) for text in paragraphs)

    add(*details)
    story.append(Paragraph("Results", heading))
    header = [Paragraph(escape(h), cell) for h in TABLE_HEADER]
    cells = [[Paragraph(escape(v), cell) for v in line]
             for line in table_rows(report["rows"], describer(report["groups"]))]
    # splitInRow lets a row taller than a page (a very long group name) break
    # across pages instead of failing the layout.
    table = lib["Table"]([header, *cells], repeatRows=1, splitInRow=1,
                         colWidths=[100, 24, 34, 38, 100, 32, 24, 36, 64, 52])
    colors = lib["colors"]
    table.setStyle(lib["TableStyle"]([
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8e8e8")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
    ]))
    story.append(table)
    story.append(Paragraph("Plain-language reading", heading))
    for title, paragraphs in readings:
        add(title, paragraphs, subheading)
    add(*methods)
    add(*limits)
    code = "<font face='Courier'>{}</font>"
    story.append(lib["KeepTogether"]([Paragraph("Signature", heading), *(
        Paragraph("".join(code.format(escape(t)) if is_code else escape(t)
                          for t, is_code in runs), body)
        for runs in signature)]))

    buffer = BytesIO()
    # With SOURCE_DATE_EPOCH set, ReportLab stamps that time and a repeatable ID.
    repeatable = bool(os.environ.get("SOURCE_DATE_EPOCH", "").strip())
    try:
        lib["SimpleDocTemplate"](
            buffer, pagesize=lib["letter"], leftMargin=54, rightMargin=54, topMargin=54,
            bottomMargin=54, title="Statistical disparity report",
            creator=f"Evenways (fairproof) {__version__}", invariant=int(repeatable),
        ).build(story)
    except lib["LayoutError"]:
        fail(2, f"cannot lay out a PDF of {report_name}: some text is too large "
                "to fit on a page")
    return buffer.getvalue()


def report_command(args, parser):
    if args.key and not args.pdf:
        parser.error("--key signs the PDF, so it needs --pdf")
    if args.sig and not args.key:
        parser.error("--sig needs --key")
    if args.pdf is not None and not args.pdf.name:
        parser.error("--pdf needs a file name")
    data = read_bytes(args.report, "report")
    try:
        report, text = load_json(data)
    except ValueError as exc:
        fail(2, f"malformed report {args.report}: not strict UTF-8 JSON ({exc})")
    problem = report_problem(report)
    if problem:
        fail(2, f"malformed report {args.report}: not an Evenways schema "
                f"{SCHEMA_VERSION} report ({problem})")
    # A signed PDF tells the reader to verify the JSON, and verify only accepts
    # the canonical bytes, so never sign a PDF of any other form.
    if args.key and text != data:
        fail(2, f"report {args.report} is not in canonical form, so fairproof verify "
                "would reject it; write it with fairproof run ... --out <file>")
    if not args.pdf:
        sys.stdout.write(reading_text(reading(report)))
        return
    lib = load_pdf()
    date = report_date()
    signed = key = None
    pdf_sig = args.pdf.with_name(args.pdf.name + ".sig")
    if args.key:
        invalid_signature, unsupported, serialization, ed25519 = load_crypto()
        key = load_private_key(args.key, unsupported, serialization, ed25519)
        report_sig = args.sig or args.report.with_name(args.report.name + ".sig")
        claimed, signature = read_signature(report_sig)
        actual = fingerprint(key.public_key(), serialization)
        if claimed != actual:
            fail(1, f"invalid: {report_sig} names key {claimed}, "
                    f"but {args.key} is key {actual}")
        try:
            key.public_key().verify(signature, data)
        except invalid_signature:
            fail(1, f"invalid: {report_sig} does not match {args.report}; "
                    "sign the report again with fairproof sign")
        signed = (actual, args.report.name, report_sig.name, args.pdf.name, pdf_sig.name)
    pdf = render_pdf(report, args.report.name, hashlib.sha256(data).hexdigest(), date,
                     signed, lib)
    write_new(args.pdf, pdf)
    if key is None:
        print(f"wrote {args.pdf} (unsigned)")
        return
    # A signed PDF is written with its signature or not at all.
    write_new(pdf_sig, canonical(signature_record(key, pdf, serialization)),
              undo=args.pdf)
    print(f"wrote {args.pdf} and {pdf_sig}, signed by key {signed[0]}")


def run(args, parser):
    if args.min_cell < 1:
        parser.error("--min-cell must be at least 1")
    if len(set(args.group)) != len(args.group) or args.outcome in args.group:
        parser.error("choose distinct outcome and group columns")
    try:
        counts = read_decisions(args.csv, args.outcome, args.group)
    except (OSError, csv.Error, ValueError) as exc:
        parser.error(str(exc))
    rows = list(analyze(counts, args.group, args.min_cell))
    if args.out:
        data = canonical(build_report(rows, args.outcome, args.group, args.min_cell))
        try:
            args.out.write_bytes(data)
        except OSError as exc:
            parser.error(f"cannot write {args.out}: {exc.strerror}")
    elif args.json:
        data = canonical(build_report(rows, args.outcome, args.group, args.min_cell))
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer is None:
            sys.stdout.write(data.decode("utf-8"))
        else:
            sys.stdout.flush()
            buffer.write(data)
            buffer.flush()
    else:
        print_table(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fairproof", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    run_parser = commands.add_parser("run", help="compare groups")
    run_parser.add_argument("csv", type=Path)
    run_parser.add_argument("--outcome", required=True,
                            help="binary column (1 selected, 0 otherwise)")
    run_parser.add_argument("--group", action="append", required=True,
                            help="repeat for intersections")
    run_parser.add_argument("--min-cell", type=int, default=5,
                            help="minimum group size (default 5)")
    report_output = run_parser.add_mutually_exclusive_group()
    report_output.add_argument("--json", action="store_true",
                               help="print the canonical JSON report")
    report_output.add_argument("--out", type=Path,
                               help="write the canonical JSON report to this file")

    keygen_parser = commands.add_parser("keygen", help="make an Ed25519 key pair")
    keygen_parser.add_argument("--out", type=Path, required=True,
                               help="folder for private.pem and public.pem")

    sign_parser = commands.add_parser("sign", help="sign a JSON report")
    sign_parser.add_argument("report", type=Path)
    sign_parser.add_argument("--key", type=Path, required=True, help="private key PEM")
    sign_parser.add_argument("--out", type=Path,
                             help="signature file (default <report>.sig)")

    verify_parser = commands.add_parser("verify", help="check a report's signature")
    verify_parser.add_argument("report", type=Path)
    verify_parser.add_argument("--sig", type=Path, required=True, help="signature file")
    verify_parser.add_argument("--pubkey", type=Path, required=True, help="public key PEM")

    report_parser = commands.add_parser(
        "report", help="read a JSON report in plain English, or make a PDF of it")
    report_parser.add_argument("report", type=Path, help="JSON report from run --out")
    report_parser.add_argument("--pdf", type=Path, help="write a PDF report to this file")
    report_parser.add_argument("--key", type=Path,
                               help="private key PEM: check the report's signature "
                                    "and sign the PDF (writes <pdf>.sig)")
    report_parser.add_argument("--sig", type=Path,
                               help="the report's signature file (default <report>.sig)")

    args = parser.parse_args(argv)
    if args.command == "run":
        run(args, run_parser)
    elif args.command == "report":
        report_command(args, report_parser)
    elif args.command == "keygen":
        keygen(args)
    elif args.command == "sign":
        sign(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
