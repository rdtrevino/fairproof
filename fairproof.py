"""Local selection rate comparisons for binary decisions."""

import argparse
import base64
import binascii
import csv
import hashlib
import json
import os
import sys
from collections import Counter
from fractions import Fraction
from itertools import combinations
from pathlib import Path

import numpy as np
from scipy.stats import fisher_exact

__version__ = "0.2.0"
SCHEMA_VERSION = 1
SIGNATURE_FORMAT = "fairproof-signature-1"
INSTALL_SIGN = "signing needs the optional extra: pip install 'fairproof[sign]'"


def read_decisions(path, outcome, groups):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if not header or len(set(header)) != len(header) or "" in header:
            raise ValueError("expected a header with distinct, nonempty column names")
        for name in [outcome, *groups]:
            if name not in header:
                raise ValueError(f"missing column {name!r}")
        counts = Counter()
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
                raise ValueError(f"line {reader.line_num}: missing group value")
            counts[values, int(selected)] += 1
        if not counts:
            raise ValueError("expected at least one decision")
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


def print_table(rows):
    table = [["Group", "N", "Selected", "Rate", "Reference", "Ratio",
              "<0.8", "Fisher p", "95% ratio interval", "Note"]]
    findings = {}
    for row in rows:
        group = label(row["group"])
        if row["status"] == "suppressed":
            table.append([group, *(["-"] * 8), "suppressed"])
            continue
        ratio, p, interval = row["impact_ratio"], row["p_value"], row["interval"]
        flag = {True: "yes", False: "no", None: "-"}[row["four_fifths_flag"]]
        if row["result"]:
            findings[flag] = row["result"]
        table.append([
            group, str(row["count"]), str(row["selected"]), f"{row['rate']:.2%}",
            label(row["reference"]), "-" if ratio is None else f"{ratio:.4g}", flag,
            "-" if p is None else f"{p:.4g}",
            "-" if interval is None else f"[{interval[0]:.4g}, {interval[1]:.4g}]",
            "reference" if row["status"] == "reference" else row["uncertainty"] or "",
        ])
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
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError:
        fail(2, INSTALL_SIGN)
    return InvalidSignature, serialization, ed25519


def fingerprint(public_key, serialization):
    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()


def write_new(path, data, mode=0o644):
    """Create path with data; never replace an existing file."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags, mode)
    except FileExistsError:
        fail(2, f"refusing to overwrite {path}")
    except OSError as exc:
        fail(2, f"cannot write {path}: {exc.strerror}")
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def read_bytes(path, what):
    try:
        return path.read_bytes()
    except OSError as exc:
        fail(2, f"cannot read {what} {path}: {exc.strerror}")


def keygen(args):
    _, serialization, ed25519 = load_crypto()
    private_path, public_path = args.out / "private.pem", args.out / "public.pem"
    for path in (private_path, public_path):
        if path.exists():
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
    write_new(public_path, public_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    print(f"wrote {private_path} (keep this file private) and {public_path}")
    print(f"key fingerprint {fingerprint(public_key, serialization)}")


def sign(args):
    _, serialization, ed25519 = load_crypto()
    data = read_bytes(args.report, "report")
    try:
        report = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        fail(2, f"malformed report {args.report}: not UTF-8 JSON")
    if not isinstance(report, dict) or report.get("schema_version") != SCHEMA_VERSION:
        fail(2, f"malformed report {args.report}: not a FairProof report "
                f"(schema_version {SCHEMA_VERSION})")
    if canonical(report) != data:
        fail(2, f"report {args.report} is not in canonical form; "
                "write it with fairproof run ... --out <file>")
    try:
        key = serialization.load_pem_private_key(read_bytes(args.key, "key"), password=None)
    except (ValueError, TypeError):
        key = None
    if not isinstance(key, ed25519.Ed25519PrivateKey):
        fail(2, f"malformed private key {args.key}: expected an unencrypted Ed25519 PEM key")
    key_fingerprint = fingerprint(key.public_key(), serialization)
    record = {
        "format": SIGNATURE_FORMAT,
        "algorithm": "ed25519",
        "key_fingerprint": key_fingerprint,
        "signature": base64.b64encode(key.sign(data)).decode("ascii"),
    }
    out = args.out or args.report.with_name(args.report.name + ".sig")
    write_new(out, canonical(record))
    print(f"wrote {out}, signed by key {key_fingerprint}")


def verify(args):
    invalid_signature, serialization, ed25519 = load_crypto()
    data = read_bytes(args.report, "report")
    try:
        record = json.loads(read_bytes(args.sig, "signature file").decode("utf-8"))
        if not isinstance(record, dict) or record.get("format") != SIGNATURE_FORMAT:
            raise ValueError(f"expected format {SIGNATURE_FORMAT}")
        if record.get("algorithm") != "ed25519":
            raise ValueError("expected algorithm ed25519")
        claimed = record.get("key_fingerprint")
        if not isinstance(claimed, str):
            raise ValueError("missing key_fingerprint")
        signature = base64.b64decode(record.get("signature", ""), validate=True)
        if len(signature) != 64:
            raise ValueError("signature must be 64 bytes")
    except (UnicodeDecodeError, ValueError, TypeError, binascii.Error) as exc:
        fail(2, f"malformed signature file {args.sig}: {exc}")
    try:
        public_key = serialization.load_pem_public_key(read_bytes(args.pubkey, "public key"))
    except (ValueError, TypeError):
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
    print(f"valid, issued by key {actual}")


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
    run_parser.add_argument("--json", action="store_true",
                            help="print the canonical JSON report")
    run_parser.add_argument("--out", type=Path,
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

    args = parser.parse_args(argv)
    if args.command == "run":
        run(args, run_parser)
    elif args.command == "keygen":
        keygen(args)
    elif args.command == "sign":
        sign(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
