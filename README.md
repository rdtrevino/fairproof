# Evenways

Compare selection rates in a CSV of hiring decisions. The command runs locally
and prints results to standard output. It makes no network calls and collects no
telemetry. The project and its command are named `fairproof`.

- **Start here:** [docs/QUICKSTART.md](docs/QUICKSTART.md) walks from install
  and ATS CSV preparation to reading each column, verifying signed reports, and
  troubleshooting installs.
- **See a full report:** [docs/SAMPLE-REPORT.md](docs/SAMPLE-REPORT.md) and the
  [sample PDF](docs/sample-report-invented-data.pdf) show what this free tool
  makes from invented data, and say what a planned paid version would add. The
  paid version is not on sale yet.
- **Try synthetic examples:** [`examples/screening.csv`](examples/screening.csv)
  (29 synthetic resume-screen rows) and
  [`examples/staffing-screening.csv`](examples/staffing-screening.csv) (45
  synthetic staffing ATS rows).

Nothing here is legal advice, and Evenways makes no compliance claim until a lawyer has reviewed its wording.

## Run

From this checkout with Python 3.10 or later in a virtual environment, install
and run against one of the bundled synthetic examples:

```sh
pip install -e .
fairproof run examples/screening.csv --outcome advanced --group age_band --group source
fairproof run examples/staffing-screening.csv --outcome shortlisted --group age_band --group channel
```

You can run on any UTF-8 CSV with a header and one hiring decision per row,
coding the outcome as `1` for selected and `0` otherwise. For a minimal
self-contained example, save this as `decisions.csv`:

```csv
selected,region,channel
1,A,web
1,A,web
0,A,web
0,A,phone
0,A,phone
1,B,web
1,B,web
1,B,phone
1,B,phone
0,B,phone
```

Then run:

```sh
fairproof run decisions.csv --outcome selected --group region
fairproof run decisions.csv --outcome selected --group region --group channel --json
```

Column names must be unique. The command trims surrounding whitespace in
headers and values, ignores any columns not named by `--outcome` or `--group`,
and stops on invalid outcomes, rows with the wrong number of fields, or when no
rows have all group values present. Rows with a blank group value are excluded
with a warning printed to stderr, which reduces the denominator (`N`), and the
command exits `0` as long as at least one complete row remains. Repeat `--group`
to see each column separately and all observed intersections. With region and
channel, this includes region-by-channel pairs.

## Read the results

- **N, selected and rate** give the number of decisions, the number selected and
  the fraction selected. Groups below `--min-cell` (default 5) appear as
  `suppressed` with no counts or statistics. They cannot serve as references.
  Complementary suppression hides every subtotal containing a small intersection
  before choosing references. For example, if A/phone is small, both A and phone
  totals are hidden so subtraction within the report cannot reveal A/phone.
  Group names remain visible, and separate runs or external totals can reveal
  counts; small-cell suppression reduces but does not remove the risk of
  identifying people.
- **Impact ratio** divides the group's rate by the highest eligible rate in the
  same breakdown. Ties use the first group in lexicographic order. If all eligible
  rates are zero, the ratio and flag are undefined.
- **Four-fifths flag** applies only to comparisons and uses the unrounded ratio. Below 0.8, the result reads
  “on this data, these tests found a gap of this size”. At or above 0.8, it reads
  “on this data, these tests did not find a gap of this size”. This describes
  an observed rate more than 20% lower than the reference. The flag does not
  depend on the p-value.
- **Fisher p** is the two-sided Fisher exact p-value for selected and remaining
  counts in the group and reference. Under equal selection odds and fixed
  margins, it sums the probabilities of tables as likely as or less likely than
  the observed table.
- **95% ratio interval** uses independent Beta(1,1) priors on the two rates.
  For each group, add one to the selected and remaining counts to get its
  posterior beta parameters. The endpoints are the 2.5th and 97.5th percentiles
  of 50,000 sampled rate ratios per comparison (NumPy seed 42 per run).
  **“can't tell yet”** means the interval includes both ratios below 0.8 and 1.0.

For example, in `decisions.csv`, A had 2 of 5 selected and B had 4 of 5. The
ratio of 0.5 triggers the flag. The interval spans about 0.16 to 1.46, so the
data also support equal rates. The reference has no comparison against itself.
Dashes indicate unavailable values. Use `--json` to print a JSON report, or
`--out report.json` to write it to a file (one or the other, not both). The
report holds `schema_version`, `tool`, `tool_version`, the `outcome`, `groups`
and `min_cell` used, and `rows`: numeric values, `null` for unavailable
comparisons and only `group` and `status` for suppressed rows. It is written in
one canonical form (sorted keys, no spaces, UTF-8), so the same results always
give the same bytes.

These comparisons assume independent decisions. They do not adjust for other
factors, choosing the reference from the data or running multiple comparisons.
They cannot establish the cause of a gap, rule out a gap or determine whether
a hiring process meets legal requirements.

In short: `pip install -e .`, then `fairproof run <file.csv> --outcome <column> --group <column>`.
For a column-by-column walkthrough on hiring examples, see
[docs/QUICKSTART.md](docs/QUICKSTART.md).

## Signed reports

In Evenways, “signed” always means an Ed25519 cryptographic signature checked
against a published public key—never a bare SHA-256 hash. A signature lets a
reader check who issued a report and that it has not been changed since it was
signed. It says nothing about the model or the decisions behind the data, and
nothing about any legal requirement.

Signing needs an optional extra: `pip install -e ".[sign]"` from this checkout
(or `pip install -e ".[sign,pdf]"` for both signing and PDF output). Without it,
`keygen`, `sign` and `verify` stop with a message naming the extra; `run` works
as before.

```sh
fairproof keygen --out keys
fairproof run decisions.csv --outcome selected --group region --out report.json
fairproof sign report.json --key keys/private.pem
fairproof verify report.json --sig report.json.sig --pubkey keys/public.pem
```

- `keygen` writes an Ed25519 key pair, `private.pem` and `public.pem`, and prints
  the key fingerprint (the SHA-256 of the raw 32-byte public key, in hex). It
  never replaces an existing file. On Linux and macOS `private.pem` is readable
  only by you; on Windows it takes the folder's permissions, so keep it in a
  folder only you can read. The private key is not encrypted: anyone with the
  file can sign as you. Keep it out of version control (this repository ignores
  `*.pem` and `*.key`).
- `sign` accepts only a schema 1 report in the canonical form that `--out`
  writes, signs its exact bytes, and writes `report.json.sig` with the signature
  and the key fingerprint. It never replaces an existing signature file.
- `verify` exits 0 and prints `valid, issued by key <fingerprint>` when the
  signature matches. It exits 1 if the report was edited or the public key is
  not the one that signed it, and 2 if a file is missing or malformed, including
  when the signature matches bytes that are neither a canonical schema 1 report
  nor a PDF.

Check the fingerprint against one you got from the issuer some other way: a
signature only shows which key signed, not who holds that key. Evenways has
not yet published an issuing key, so no report is signed by Evenways yet. See
[docs/QUICKSTART.md](docs/QUICKSTART.md#6-verify-an-issued-report) for a
step-by-step verification guide.

## Plain-language reading and PDF report

`fairproof report` reads a JSON report written by `run --out` and explains
each comparison in short, fixed sentences built from its numbers alone: the
selection rates and impact ratio, whether the 95% interval is too wide to tell,
and what the Fisher p-value means. Suppressed groups are named, with no numbers.

```sh
fairproof report report.json                  # print the reading
fairproof report report.json --pdf report-unsigned.pdf # write an unsigned PDF
```

On the synthetic [`examples/screening.csv`](examples/screening.csv)
(`--outcome advanced --group age_band --group source`), one paragraph reads:

```text
age_band = 40_plus, source = job_board: 3 of 9 selected (33.33%). The impact
ratio is 0.4667: this group's rate divided by the reference rate, where 1 means
equal rates. That is below 0.8, so on this data, these tests found a gap of
this size. The 95% interval for the ratio runs from 0.1719 to 1.284. That
interval is wide: it holds ratios below 0.8 and also 1.0, so on this data the
test cannot tell yet whether the true ratio is below 0.8 or at 1.0 (equal
rates). [...]
```

The PDF needs another optional extra, `pip install -e ".[pdf]"`, which installs
ReportLab (BSD licence). Without it, `--pdf` stops with a message naming the
extra; the printed reading still works. The PDF holds the title "Statistical
disparity report", the report file's name and SHA-256, the date (UTC), the tool
versions, the results table, the reading, the methods, the limits and a
signature block. It uses the standard Helvetica font, so characters outside
Western European alphabets in group names show as boxes; the JSON keeps them.
Set `SOURCE_DATE_EPOCH` (seconds since 1970) to fix the date, and the same
report then gives the same PDF bytes.

To sign the PDF, make sure `report.json` is already signed with the same
private key (using the `fairproof sign report.json --key keys/private.pem`
command above), then pass that key to `fairproof report` with a new PDF
filename (the `sign` extra is needed too):

```sh
fairproof report report.json --pdf report.pdf --key keys/private.pem
fairproof verify report.pdf --sig report.pdf.sig --pubkey keys/public.pem
```

With `--key`, `report` first checks that `report.json.sig` (or `--sig`) was made
by that key for these exact bytes, and exits 1 if not. It then writes the PDF,
whose signature block names the key fingerprint and the two `fairproof verify`
commands, and signs the PDF's exact bytes into `report.pdf.sig`, in the same
format as a report signature. It never replaces an existing file. `verify`
accepts a signed canonical report or a signed PDF. Without `--key` the PDF says
plainly that it is unsigned. See [docs/SAMPLE-REPORT.md](docs/SAMPLE-REPORT.md)
for a full unsigned walkthrough and the [sample PDF](docs/sample-report-invented-data.pdf).

## Tests

Run `python -m unittest -v` to execute the tests. Signing tests are skipped
unless the `sign` extra is installed, and PDF tests unless the `pdf` extra is.

## Licence

Evenways is released under the MIT licence; see [LICENSE](LICENSE).
