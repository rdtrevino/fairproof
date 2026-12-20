# FairProof

Compare selection rates in a CSV of automated decisions. The command runs locally
and prints results to standard output. It makes no network calls and collects no
telemetry.

New to FairProof? [docs/QUICKSTART.md](docs/QUICKSTART.md) goes from install to
reading each column on a synthetic hiring example.

Nothing here is legal advice, and FairProof makes no compliance claim until a lawyer has reviewed its wording.

## Run

From this checkout with Python 3.10 or later in a virtual environment, run

```sh
pip install -e .
fairproof run decisions.csv --outcome selected --group region
fairproof run decisions.csv --outcome selected --group region --group channel --json
```

Use a UTF-8 CSV with a header and one decision per row. Code the outcome as
`1` for selected and `0` otherwise. For example, save this as `decisions.csv`.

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

Column names must be unique. The command trims surrounding whitespace in values
and stops on missing group values, invalid outcomes or rows with the wrong number
of fields. Repeat `--group` to see each column separately and all observed
intersections. With region and channel, this includes region-by-channel pairs.

## Read the results

- **N, selected and rate** give the number of decisions, the number selected and
  the fraction selected. Groups below `--min-cell` (default 5) appear as
  `suppressed` with no counts or statistics. They cannot serve as references.
  Complementary suppression hides every subtotal containing a small intersection
  before choosing references. For example, if A/phone is small, both A and phone
  totals are hidden so subtraction within the report cannot reveal A/phone.
  Group names remain visible. Separate runs or external totals can reveal counts.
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

For example, A had 2 of 5 selected and B had 4 of 5. The ratio of 0.5 triggers
the flag. The interval spans about 0.16 to 1.46, so the data also support equal
rates. The reference has no comparison against itself. Dashes indicate unavailable
values. Use `--json` for an array of rows with numeric values, `null` for
unavailable comparisons and only `group` and `status` for suppressed rows.

These comparisons assume independent decisions. They do not adjust for other
factors, choosing the reference from the data or running multiple comparisons.
They cannot establish the cause of a gap, rule out a gap or determine whether
a decision process meets legal requirements.

Run `python -m unittest -v` to execute the tests.

In short: `pip install -e .`, then `fairproof run <file.csv> --outcome <column> --group <column>`.

## Licence

FairProof is released under the MIT licence; see [LICENSE](LICENSE).
