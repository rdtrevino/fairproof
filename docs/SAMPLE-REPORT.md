# Evenways sample report

**The data here is invented.** It is a made-up resume screen of 29 candidates,
[`examples/screening.csv`](../examples/screening.csv). None of them is a real
person, and the results say nothing about any real company.

This page shows what the planned $149 Evenways report looks like. **The paid
report is planned and not on sale yet.** Questions are welcome at
fairproof@lastsetstudio.com.

The report is a statistical summary of one file of hiring decisions. It is not
an audit, and nothing here is legal advice.

- **[Open the sample PDF](sample-report-invented-data.pdf)** — unsigned; shows
  a SHA-256 checksum of the results file it was made from (a bare SHA-256 hash
  is not a signature).
- **Try it yourself:** follow the [quickstart](QUICKSTART.md) (which also walks
  through a 45-row synthetic staffing ATS export,
  [`examples/staffing-screening.csv`](../examples/staffing-screening.csv)), or
  see the [README](../README.md) for the full command reference.

## What the $149 would add

- **The report itself is free.** Anyone who runs the free tool gets this same
  report, including the PDF and the plain-language reading.
- **The planned $149 version is the same report, issued by Evenways with an
  Ed25519 signature.** A customer you send it to could run `fairproof verify`
  against Evenways' published public key to check that it came from us and has
  not been changed since (see
  [quickstart: verify an issued report](QUICKSTART.md#6-verify-an-issued-report)).
  That needs an issuing key that we have published, and there isn't one yet.
- **You would send us only the summary results file**, not your file of decisions.
  So we could not confirm that the decisions behind it are complete or correct,
  and the report would say so.

## What this sample shows

The invented screen advanced some candidates and not others. The report compares
how often each group advanced, by age band, by application source and by both
together.

- Candidates aged 40 or over from the job board advanced 3 times out of 9
  (33.33%). Candidates under 40 who were referred had the highest rate shown: 5
  out of 7 (71.43%).
- The first rate divided by the second is 0.4667. That is below 0.8, so on this
  data, these tests found a gap of this size.
- The 95% interval for that ratio runs from 0.1719 to 1.284. With groups this
  small, the report says "can't tell yet": the data fit a large gap and also
  equal rates.
- In the example file, only 3 candidates were 40 or over and referred. That is
  below the minimum group size of 5, so the report names the group and hides its
  numbers, along with the totals that contain it.

## Results table

These are the rows in the PDF. The
[quickstart](QUICKSTART.md#4-read-each-column-in-plain-language) explains each
column.

| Group | N | Selected | Rate | Reference | Ratio | &lt;0.8 | Fisher p | 95% ratio interval | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| age\_band = 40\_plus | - | - | - | - | - | - | - | - | suppressed |
| age\_band = under\_40 | 17 | 12 | 70.59% | age\_band = under\_40 | 1 | - | - | - | reference |
| source = job\_board | 19 | 10 | 52.63% | source = job\_board | 1 | - | - | - | reference |
| source = referral | - | - | - | - | - | - | - | - | suppressed |
| age\_band = 40\_plus, source = job\_board | 9 | 3 | 33.33% | age\_band = under\_40, source = referral | 0.4667 | yes | 0.3147 | [0.1719, 1.284] | can't tell yet |
| age\_band = 40\_plus, source = referral | - | - | - | - | - | - | - | - | suppressed |
| age\_band = under\_40, source = job\_board | 10 | 7 | 70.00% | age\_band = under\_40, source = referral | 0.98 | no | 1 | [0.5295, 2.034] | can't tell yet |
| age\_band = under\_40, source = referral | 7 | 5 | 71.43% | age\_band = under\_40, source = referral | 1 | - | - | - | reference |

## Plain-language reading

This is the text the tool wrote from those numbers, unedited. The PDF holds the
same text.

```text
By age_band

The reference is age_band = under_40: 12 of 17 selected (70.59%), the highest
rate among the groups shown in this breakdown. No other group is shown, so
there is nothing to compare.

Suppressed: age_band = 40_plus. This group is named only. Counts and statistics
are hidden because a group, or a smaller group inside it, falls below the
minimum group size for this report.

By source

The reference is source = job_board: 10 of 19 selected (52.63%), the highest
rate among the groups shown in this breakdown. No other group is shown, so
there is nothing to compare.

Suppressed: source = referral. This group is named only. Counts and statistics
are hidden because a group, or a smaller group inside it, falls below the
minimum group size for this report.

By age_band and source

The reference is age_band = under_40, source = referral: 5 of 7 selected
(71.43%), the highest rate among the groups shown in this breakdown. Each group
below is compared with it.

age_band = 40_plus, source = job_board: 3 of 9 selected (33.33%). The impact
ratio is 0.4667: this group's rate divided by the reference rate, where 1 means
equal rates. That is below 0.8, so on this data, these tests found a gap of
this size. The 95% interval for the ratio runs from 0.1719 to 1.284. That
interval is wide: it holds ratios below 0.8 and also 1.0, so on this data the
test cannot tell yet whether the true ratio is below 0.8 or at 1.0 (equal
rates). Small groups often give this result; more decisions narrow the
interval. Fisher's exact test gives p = 0.3147: if both groups had the same
odds of selection, a split at least this uneven would turn up with probability
0.3147. That is not below 0.05, so a split this uneven would not be unusual if
the odds were equal. This does not show that the rates are equal.

age_band = under_40, source = job_board: 7 of 10 selected (70.00%). The impact
ratio is 0.98: this group's rate divided by the reference rate, where 1 means
equal rates. That is at or above 0.8, so on this data, these tests did not find
a gap of this size. The 95% interval for the ratio runs from 0.5295 to 2.034.
That interval is wide: it holds ratios below 0.8 and also 1.0, so on this data
the test cannot tell yet whether the true ratio is below 0.8 or at 1.0 (equal
rates). Small groups often give this result; more decisions narrow the
interval. Fisher's exact test gives p = 1: if both groups had the same odds of
selection, a split at least this uneven would turn up with probability 1. That
is not below 0.05, so a split this uneven would not be unusual if the odds were
equal. This does not show that the rates are equal.

Suppressed: age_band = 40_plus, source = referral. This group is named only.
Counts and statistics are hidden because a group, or a smaller group inside it,
falls below the minimum group size for this report.

Limits

This report gives statistics on the buyer's data only: the decisions in the one
file it was run on.

It gives no reading of any law or regulation and does not say whether a hiring
process meets one.

It gives no verdict on the model or process behind the decisions. It cannot
show what caused a gap, and "did not find a gap" does not rule one out.

The tests assume each decision is independent. They do not adjust for other
factors, for choosing the reference from the same data, or for running many
comparisons.

Small-cell suppression reduces but does not remove the risk of identifying
people. Group names stay visible, and other reports or totals for the same data
can reveal hidden counts.
```

## What else is in the PDF

- **Details:** the report file's name and SHA-256 checksum, the date, the tool
  version, the columns compared and the minimum group size.
- **Methods:** how each number is worked out.
- **Signature:** in this sample, a note that the PDF is unsigned. On a signed
  PDF, this block names the Ed25519 key fingerprint and the `fairproof verify`
  commands for both the JSON report and the PDF.

## Make it yourself

The free tool made everything in this sample. Install it with the PDF extra from
a clone of this repository, in a virtual environment
([quickstart](QUICKSTART.md#1-install)):

```sh
pip install -e ".[pdf]"
fairproof run examples/screening.csv --outcome advanced --group age_band --group source --out sample-report-invented-data.json
fairproof report sample-report-invented-data.json
fairproof report sample-report-invented-data.json --pdf sample-report-invented-data.pdf
```

The first `fairproof` command writes the results file, the second prints the
reading, and the third writes the PDF with the day's date. The sample was made on
2026-12-26 (UTC) with version 0.3.0 of the tool, NumPy 2.5.5 and SciPy 1.18.1.
The SHA-256 checksum of its results file is
`869465e34d5136b0a56854e422b8d218c83046716683d8a33c5d6c22f42bfad2`.
Other versions may give a different checksum.
