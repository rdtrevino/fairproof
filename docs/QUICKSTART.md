# FairProof quickstart

FairProof compares selection rates between groups in a CSV of hiring decisions.
It runs on your machine, prints to standard output, makes no network calls and
collects no telemetry. This page takes you from install to reading every column.

Nothing here is legal advice. The numbers below are statistics about one file;
they say nothing about what the law requires.

## 1. Install

You need Python 3.10 or later. From a clone of this repository:

```sh
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
fairproof --help
```

`pip install -e .` installs the `fairproof` command and its two dependencies,
NumPy and SciPy (`pyproject.toml`). `fairproof --help` should print
`usage: fairproof [-h] [--version] {run,keygen,sign,verify,report} ...`. To run the
test suite, use `python -m unittest -v`.

## 2. Shape your CSV

One row per decision, UTF-8, with a header row and unique column names.

- **One outcome column**, coded `1` for selected (advanced, offered, hired) and
  `0` otherwise. Any other value stops the run.
- **One or more group columns**, such as an age band or an application source.
  Empty values stop the run.
- Other columns, such as an ID, are ignored.

[`examples/screening.csv`](../examples/screening.csv) is a made-up resume
screen: 29 synthetic candidates, none of them real people. Its first rows are

```csv
candidate_id,advanced,age_band,source
C001,0,40_plus,referral
C002,1,under_40,job_board
C003,0,40_plus,job_board
C004,0,under_40,job_board
```

## 3. Run it

Pass the file, the outcome column and each group column with its own `--group`:

```sh
fairproof run examples/screening.csv --outcome advanced --group age_band --group source
```

Output from this repository on 2026-12-20:

```text
Group                                        N   Selected  Rate    Reference                                   Ratio   <0.8  Fisher p  95% ratio interval  Note
'age_band'='40_plus'                         -   -         -       -                                           -       -     -         -                   suppressed
'age_band'='under_40'                        17  12        70.59%  'age_band'='under_40'                       1       -     -         -                   reference
'source'='job_board'                         19  10        52.63%  'source'='job_board'                        1       -     -         -                   reference
'source'='referral'                          -   -         -       -                                           -       -     -         -                   suppressed
'age_band'='40_plus', 'source'='job_board'   9   3         33.33%  'age_band'='under_40', 'source'='referral'  0.4667  yes   0.3147    [0.1719, 1.284]     can't tell yet
'age_band'='40_plus', 'source'='referral'    -   -         -       -                                           -       -     -         -                   suppressed
'age_band'='under_40', 'source'='job_board'  10  7         70.00%  'age_band'='under_40', 'source'='referral'  0.98    no    1         [0.5295, 2.034]     can't tell yet
'age_band'='under_40', 'source'='referral'   7   5         71.43%  'age_band'='under_40', 'source'='referral'  1       -     -         -                   reference
<0.8 = yes means on this data, these tests found a gap of this size.
<0.8 = no means on this data, these tests did not find a gap of this size.
```

The report has three breakdowns: age band alone, source alone, and every
observed age band by source pair. Each breakdown is compared within itself.
Add `--json` for the same rows in a JSON report, with `null` where a value is
unavailable, or `--out report.json` to write that report to a file. To sign a
report, see "Signed reports" in the [README](../README.md#signed-reports).
`fairproof report report.json` prints a plain-language reading of that report,
and `--pdf` writes it as a PDF; see the
[README](../README.md#plain-language-reading-and-pdf-report).

## 4. Read each column

- **N, Selected, Rate.** The number of decisions in the group, how many were
  `1`, and the selection rate (Selected ÷ N). 40_plus/job_board advanced 3 of 9,
  a rate of 33.33%.
- **Reference.** The group with the highest selection rate in the same
  breakdown, among groups that are shown. Its own row reads `reference` and has
  no test results. Ties go to the first group in sorted order.
- **Ratio (four-fifths ratio).** The group's rate divided by the reference rate.
  33.33% ÷ 71.43% = 0.4667. A ratio of 1 means equal rates.
- **<0.8.** `yes` when the unrounded ratio is below 0.8, that is, the group's
  observed rate is more than 20% lower than the reference rate. It is a
  threshold on the observed ratio only and does not depend on the p-value or
  the interval. With nine people, one more or one fewer selection moves the
  ratio by about 0.16.
- **Fisher p.** The two-sided Fisher exact test on the 2×2 table of selected
  and not-selected counts in the group and the reference. Assuming both groups
  had the same odds of selection, it is the probability of a table at least as
  extreme as the observed one, given the row and column totals. 0.3147 means a
  gap this large would be common if the rates were equal. A small p-value is
  evidence against equal odds; a large one is not evidence of equal rates.
- **95% ratio interval.** A Bayesian interval for the true rate ratio. Each
  group's rate gets a uniform Beta(1,1) prior, updated with its counts. The
  endpoints are the 2.5th and 97.5th percentiles of 50,000 sampled ratios
  (NumPy seed 42 per run, so reruns print the same numbers). [0.1719, 1.284]
  means ratios from about 0.17 to 1.28 are all consistent with this data.
- **Note: can't tell yet.** The interval includes ratios below 0.8 and also
  includes 1.0, so the data are consistent both with a gap of that size and
  with equal rates. At these sample sizes this is the usual result; more
  decisions narrow the interval.
- **Note: suppressed.** A hidden small cell. Any group with fewer than
  `--min-cell` decisions (default 5) shows only its name, with no counts or
  statistics, and is never used as a reference. Here 40_plus/referral has 3
  decisions, so it is hidden. Every subtotal that contains it, the 40_plus total
  and the referral total, is hidden as well, so subtraction within this one
  report cannot give its counts back.

## 5. Hidden cells and separate runs

Hiding works within a single report only. Two separate runs over overlapping
data can be combined to recover a hidden cell. Run the same file by age band
alone:

```sh
fairproof run examples/screening.csv --outcome advanced --group age_band
```

```text
Group                  N   Selected  Rate    Reference              Ratio   <0.8  Fisher p  95% ratio interval  Note
'age_band'='40_plus'   12  5         41.67%  'age_band'='under_40'  0.5903  yes   0.1479    [0.2706, 1.139]     can't tell yet
'age_band'='under_40'  17  12        70.59%  'age_band'='under_40'  1       -     -         -                   reference
<0.8 = yes means on this data, these tests found a gap of this size.
```

In this run 40_plus has 12 decisions, so it is shown. Subtract the
40_plus/job_board row from the first run (9 decisions, 3 selected) and the
hidden 40_plus/referral cell comes back: 3 decisions, 2 selected. Totals from
outside the tool can do the same. Treat a hidden cell as hidden from one
report, not from anyone holding other reports or totals for the same data.

## 6. What these numbers cannot tell you

The tests assume each decision is independent. They do not adjust for other
factors, for picking the reference from the same data, or for running many
comparisons at once. They describe the gap observed in this file; they cannot
show what caused it, rule a gap out, or say whether a hiring process meets any
legal requirement.
