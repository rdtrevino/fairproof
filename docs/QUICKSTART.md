# Evenways quickstart

Evenways compares selection rates between groups in a CSV of hiring decisions.
It runs locally on your machine, prints to standard output, makes no network
calls and collects no telemetry. This guide takes you from install and ATS CSV
preparation to reading every column and verifying a signed report.

Looking for an overview or a finished PDF? See the [README](../README.md),
the [sample report](SAMPLE-REPORT.md) and the
[sample PDF](sample-report-invented-data.pdf) (invented data).

Nothing here is legal advice. The numbers below are statistics about one file;
they say nothing about what the law requires.

## 1. Install

You need Python 3.10 or later. From a clone of this repository:

```sh
python -m venv .venv
. .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
                              # Windows cmd:        .venv\Scripts\activate.bat
pip install -e .
fairproof --help
```

`pip install -e .` installs the `fairproof` command and its two dependencies,
NumPy and SciPy (`pyproject.toml`). `fairproof --help` prints
`usage: fairproof [-h] [--version] {run,keygen,sign,verify,report} ...`.

Add optional extras when you need signing or PDF output:

```sh
pip install -e ".[sign]"      # adds cryptography for keygen, sign, verify
pip install -e ".[pdf]"       # adds ReportLab for report --pdf
pip install -e ".[sign,pdf]"  # installs both extras
```

To run the test suite, use `python -m unittest -v`.

### Troubleshooting installs

- **Wrong Python version:** Check `python --version` (or `python3 --version` on
  macOS/Linux, `py -3 --version` on Windows). If it is older than 3.10, create
  the virtual environment with a newer interpreter, such as `python3.12 -m venv .venv`
  or `py -3.12 -m venv .venv`.
- **Brackets fail in your shell:** Always quote `".[sign]"`, `".[pdf]"` and
  `".[sign,pdf]"` in zsh, bash and PowerShell so the shell does not treat `[`
  and `]` as a pattern or index expression.
- **`fairproof` command not found:** Make sure the virtual environment is active
  in your current terminal, or call the command directly from the venv
  (`.venv/bin/fairproof` on macOS/Linux, `.venv\Scripts\fairproof.exe` on
  Windows). You can also run `python -m fairproof --help` from the repository
  root while the venv is active.
- **Windows PowerShell blocks `Activate.ps1`:** Run `.venv\Scripts\activate.bat`
  in Command Prompt, or run `.venv\Scripts\python.exe` and
  `.venv\Scripts\pip.exe` directly without activating the shell.
- **Missing extra error when signing or making a PDF:** If `fairproof` says
  `pip install 'fairproof[sign]'` or `pip install 'fairproof[pdf]'`, install
  that extra from your local checkout with `pip install -e ".[sign]"` or
  `pip install -e ".[pdf]"`.

## 2. Prepare a CSV from your ATS or spreadsheet

**Keep candidate data on your own machine.** `fairproof` runs offline, makes no
network calls and collects no telemetry. Before you export from an ATS or
spreadsheet, leave out personal contact fields (names, email addresses, phone
numbers, resumes) that the statistics do not need. If you keep a row identifier
for your own cross-checks, use an internal opaque ID.

Your CSV must be UTF-8 (Excel's "CSV UTF-8" format with a byte-order mark also
works), with one header row of unique nonempty column names and one row per
hiring decision:

- **One binary outcome column**, coded `1` for selected (shortlisted, advanced,
  interviewed, offered, hired) and `0` otherwise. If your ATS exports text
  statuses such as `Shortlisted` and `Rejected`, add a helper column in Excel
  or Sheets (for example `=IF(D2="Shortlisted",1,0)`) before saving as CSV.
  Validate your statuses first—a simple formula like that maps `Pending` or
  blank cells to `0`, so unresolved rows would be silently counted as
  non-selections unless you filter them out or flag them first. Any blank or
  other value in the outcome column itself stops the run.
- **One or more group columns**, such as `age_band`, `source` or `channel`.
  Rows with blank group values are excluded with a warning to stderr
  (`Excluded N row(s) with missing group values.`), which changes the
  denominator (`N`)—the run still exits `0` unless no complete rows remain. If
  some records have no group recorded, either filter them intentionally before
  export or label them explicitly (for example `not_disclosed`).
- **Extra columns are ignored.** Columns not passed to `--outcome` or `--group`
  (such as `applicant_id`, `requisition_id` or `stage`) can stay in your export
  without causing errors.

This repository includes two clearly invented hiring examples—neither contains
real people:

1. [`examples/screening.csv`](../examples/screening.csv) — a compact 29-row
   resume screen (`candidate_id`, `advanced`, `age_band`, `source`):

   ```csv
   candidate_id,advanced,age_band,source
   C001,0,40_plus,referral
   C002,1,under_40,job_board
   C003,0,40_plus,job_board
   C004,0,under_40,job_board
   ```

2. [`examples/staffing-screening.csv`](../examples/staffing-screening.csv) — a
   45-row staffing ATS export with extra requisition and stage columns
   (`applicant_id`, `requisition_id`, `stage`, `shortlisted`, `age_band`,
   `channel`):

   ```csv
   applicant_id,requisition_id,stage,shortlisted,age_band,channel
   SYN-001,REQ-204,client_submit,1,under_40,staffing_portal
   SYN-002,REQ-204,client_submit,0,40_plus,direct_apply
   SYN-003,REQ-204,client_submit,1,under_40,referral
   SYN-004,REQ-209,client_submit,1,40_plus,staffing_portal
   ```

## 3. Run it

Pass the CSV path, the outcome column and each group column with its own
`--group`.

### Example A: compact resume screen (`examples/screening.csv`)

```sh
fairproof run examples/screening.csv --outcome advanced --group age_band --group source
```

Output:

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

### Example B: staffing ATS export (`examples/staffing-screening.csv`)

```sh
fairproof run examples/staffing-screening.csv --outcome shortlisted --group age_band --group channel
```

Output:

```text
Group                                               N   Selected  Rate    Reference                                           Ratio   <0.8  Fisher p  95% ratio interval  Note
'age_band'='40_plus'                                -   -         -       -                                                   -       -     -         -                   suppressed
'age_band'='under_40'                               25  18        72.00%  'age_band'='under_40'                               1       -     -         -                   reference
'channel'='direct_apply'                            17  8         47.06%  'channel'='staffing_portal'                         0.7273  yes   0.4905    [0.3869, 1.325]     can't tell yet
'channel'='referral'                                -   -         -       -                                                   -       -     -         -                   suppressed
'channel'='staffing_portal'                         17  11        64.71%  'channel'='staffing_portal'                         1       -     -         -                   reference
'age_band'='40_plus', 'channel'='direct_apply'      9   3         33.33%  'age_band'='under_40', 'channel'='staffing_portal'  0.4286  yes   0.1534    [0.1612, 1.05]      can't tell yet
'age_band'='40_plus', 'channel'='referral'          -   -         -       -                                                   -       -     -         -                   suppressed
'age_band'='40_plus', 'channel'='staffing_portal'   8   4         50.00%  'age_band'='under_40', 'channel'='staffing_portal'  0.6429  yes   0.3348    [0.2769, 1.341]     can't tell yet
'age_band'='under_40', 'channel'='direct_apply'     8   5         62.50%  'age_band'='under_40', 'channel'='staffing_portal'  0.8036  no    0.6199    [0.391, 1.525]      can't tell yet
'age_band'='under_40', 'channel'='referral'         8   6         75.00%  'age_band'='under_40', 'channel'='staffing_portal'  0.9643  no    1         [0.5157, 1.704]     can't tell yet
'age_band'='under_40', 'channel'='staffing_portal'  9   7         77.78%  'age_band'='under_40', 'channel'='staffing_portal'  1       -     -         -                   reference
<0.8 = yes means on this data, these tests found a gap of this size.
<0.8 = no means on this data, these tests did not find a gap of this size.
```

Each run produces one breakdown per single group column and one for every
combination of group columns (`age_band` alone, `channel` alone, and
`age_band` by `channel`). Each breakdown is compared only within itself.

To save the canonical JSON report and produce a plain-language reading or PDF:

```sh
fairproof run examples/staffing-screening.csv --outcome shortlisted --group age_band --group channel --out staffing-report.json
fairproof report staffing-report.json
fairproof report staffing-report.json --pdf staffing-report-unsigned.pdf
```

`--pdf` needs the `pdf` extra (`pip install -e ".[pdf]"`). See
[docs/SAMPLE-REPORT.md](SAMPLE-REPORT.md) for a full example of the reading
and PDF output.

## 4. Read each column in plain language

- **N, Selected, Rate (selection rate).** How many decisions fell in the group,
  how many had outcome `1`, and the selection rate (`Selected ÷ N`). In
  `examples/screening.csv`, `40_plus / job_board` advanced 3 of 9 (33.33%).
- **Reference.** The shown group with the highest selection rate in the same
  breakdown. Its own row reads `reference` and has no comparison numbers. Ties
  go to the first group in sorted order.
- **Ratio (four-fifths ratio).** The group's selection rate divided by the
  reference rate. In `examples/screening.csv`, `33.33% ÷ 71.43% = 0.4667`. A
  ratio of `1` means equal rates.
- **<0.8.** `yes` when the unrounded ratio is below `0.8` (meaning the group's
  observed rate is more than 20% lower than the reference rate): *"on this
  data, these tests found a gap of this size."* `no` at or above `0.8`: *"on
  this data, these tests did not find a gap of this size."* This marks the
  observed ratio alone and does not depend on the p-value or the interval. On
  small groups, a single decision moves the ratio sharply: with 9 people, one
  extra selection shifts the ratio by about `0.16`.
- **Fisher p (Fisher's exact test).** The two-sided Fisher exact p-value on the
  2×2 table of selected and not-selected counts for the group and reference.
  Assuming both groups had equal odds of selection and fixed row/column totals,
  it is the probability of seeing a split at least this uneven. In
  `examples/staffing-screening.csv`, `channel = direct_apply` (8 of 17) vs
  `staffing_portal` (11 of 17) has `p = 0.4905`: a split that size would happen
  almost half the time even if the odds were equal. A small p-value is evidence
  against equal odds; a large p-value is not evidence that the rates are equal.
- **95% ratio interval (Bayesian credible interval).** Each group's rate starts
  with a uniform `Beta(1,1)` prior and is updated with its observed counts; the
  endpoints are the 2.5th and 97.5th percentiles of 50,000 sampled rate ratios
  (fixed NumPy seed 42 per run, so reruns print the same numbers). In
  `examples/staffing-screening.csv`, `40_plus / direct_apply` has an interval
  of `[0.1612, 1.05]`: true ratios from about `0.16` up to `1.05` are all
  consistent with those 9 decisions.
- **Note: can't tell yet.** Shown whenever the 95% interval holds ratios below
  `0.8` and also holds `1.0`. That means the data fit both a gap below the
  four-fifths threshold and equal rates. On small hiring cohorts this is the
  usual result; collecting more decisions narrows the interval.
- **Note: suppressed.** Any group with fewer than `--min-cell` decisions
  (default `5`) shows only its name, with no counts or statistics, and is never
  used as a reference. Complementary suppression also hides every subtotal that
  contains that small group so subtraction within this report cannot recover
  the hidden counts. In `examples/staffing-screening.csv`, `40_plus / referral`
  has 3 decisions, so `40_plus / referral`, the `40_plus` total and the
  `referral` total are all suppressed. Small-cell suppression reduces, but does
  not remove, the risk of identifying individuals—it is not a substitute for
  safeguarding candidate records.

## 5. Hidden cells and separate runs

Suppression applies within a single report only. Two separate runs over
overlapping data can be combined to recover a hidden cell. For example, run
`examples/screening.csv` by `age_band` alone:

```sh
fairproof run examples/screening.csv --outcome advanced --group age_band
```

```text
Group                  N   Selected  Rate    Reference              Ratio   <0.8  Fisher p  95% ratio interval  Note
'age_band'='40_plus'   12  5         41.67%  'age_band'='under_40'  0.5903  yes   0.1479    [0.2706, 1.139]     can't tell yet
'age_band'='under_40'  17  12        70.59%  'age_band'='under_40'  1       -     -         -                   reference
<0.8 = yes means on this data, these tests found a gap of this size.
```

In this run `40_plus` has 12 decisions, so it is shown. Subtract the
`40_plus / job_board` row from the two-column run (`9` decisions, `3` selected)
and the hidden `40_plus / referral` cell comes back (`3` decisions, `2`
selected). External totals can do the same. Treat a suppressed cell as hidden
from one report, not from anyone holding other reports or totals for the same
data.

## 6. Verify an issued report

In Evenways, a **signed report** carries an Ed25519 cryptographic signature
file (`.sig`) verified against the issuer's public key—not just a bare SHA-256
checksum. Verification requires the `sign` extra:

```sh
pip install -e ".[sign]"
```

When someone sends you a signed JSON report (`report.json` + `report.json.sig`)
or a signed PDF (`report.pdf` + `report.pdf.sig`) along with the issuer's
public key (`public.pem`), verify each file:

```sh
fairproof verify report.json --sig report.json.sig --pubkey public.pem
fairproof verify report.pdf --sig report.pdf.sig --pubkey public.pem
```

Reading the result:

- **Exit code 0:** prints `valid, issued by key <64-hex-char fingerprint>`.
  Compare that fingerprint with the issuer's published fingerprint obtained
  through a separate channel.
- **Exit code 1:** the file was edited after signing, the `.sig` file was
  altered, or `public.pem` is not the key that signed it.
- **Exit code 2:** a file is missing or malformed, or the signed bytes are
  neither a canonical schema 1 Evenways report nor a single-revision PDF.

### What verification proves—and what it does not

- **Proves:** the exact bytes of the JSON report or PDF were signed by the
  private key matching that public key, and nothing in the file has changed
  since signing.
- **Does not prove:** who controls that key (unless you confirmed the
  fingerprint independently), whether the CSV of hiring decisions behind the
  summary was complete or accurate, or whether a hiring process meets any legal
  requirement.

Evenways has not yet published an issuing key, so no report is signed by
Evenways yet. To test signing and verification yourself with throwaway local
keys:

```sh
fairproof keygen --out test-keys
fairproof run examples/staffing-screening.csv --outcome shortlisted --group age_band --group channel --out staffing-report.json
fairproof sign staffing-report.json --key test-keys/private.pem
fairproof verify staffing-report.json --sig staffing-report.json.sig --pubkey test-keys/public.pem
```

If you also installed the `pdf` extra, you can sign the PDF with the same key
and verify it too:

```sh
fairproof report staffing-report.json --pdf staffing-report.pdf --key test-keys/private.pem
fairproof verify staffing-report.pdf --sig staffing-report.pdf.sig --pubkey test-keys/public.pem
```

Keep private keys (`*.pem`) out of version control.

## 7. What these numbers cannot tell you

The tests assume each decision is independent. They do not adjust for other
factors, for picking the reference from the same data, or for running many
comparisons at once. They describe the gap observed in this file; they cannot
show what caused it, rule a gap out, or say whether a hiring process meets any
legal requirement.

Next: inspect a full generated report in [docs/SAMPLE-REPORT.md](SAMPLE-REPORT.md)
or return to the [README](../README.md).
