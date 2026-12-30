# AGENTS.md

Repository guide, verification gate, and product guardrails for Evenways (`fairproof`).

## Purpose

Evenways (`fairproof`) is a local CLI for small-sample selection rate comparisons on
CSV files of hiring decisions. It runs offline on the user's machine, prints to standard
output or writes local files, makes no network calls, and collects no telemetry.

## Repository layout

- `fairproof.py` — single-module CLI (`fairproof`: `run`, `keygen`, `sign`, `verify`,
  `report`), statistical calculations (selection rate, impact ratio, strict `< 0.8`
  four-fifths threshold, two-sided Fisher exact test, Beta(1,1) 95% ratio interval with
  NumPy seed 42, complementary small-cell suppression), canonical schema 1 JSON,
  Ed25519 signing/verification (`sign` extra), and plain-language/PDF reporting (`pdf` extra).
- `test_fairproof.py` — standard library `unittest` suite covering CLI behavior,
  canonical JSON and hostile input rejection, Ed25519 signing/verification
  (`SigningTests`), plain-language readings, banned-word checks (`WordingGuardTests`),
  PDF generation and signing (`PdfTests`, `PdfSigningTests`), and missing-extra errors.
- `pyproject.toml` — package metadata (`fairproof`, Python `>=3.10`), core dependencies
  (`numpy>=1.23`, `scipy>=1.10`), optional extras `sign` (`cryptography>=42`) and `pdf`
  (`reportlab>=4`), and console script entry point `fairproof = "fairproof:main"`.
- `README.md` — installation, CLI usage, statistical definitions, signing, reporting,
  and test instructions.
- `docs/QUICKSTART.md`, `docs/SAMPLE-REPORT.md`, `docs/sample-report-invented-data.pdf`
  — quickstart walkthrough and sample report built from synthetic data.
- `examples/screening.csv` — 29-row synthetic hiring screen (`candidate_id`, `advanced`,
  `age_band`, `source`) containing no real people.
- `.github/owner-paths.txt` — owner-lane path globs enforced by Release Manager's guard.
- `.github/workflows/ci.yml` — cross-platform GitHub Actions CI workflow (Ubuntu Linux
  and Windows; macOS is not in GitHub Actions CI because GitHub runners cancelled
  `macos-latest` and `macos-14` immediately on this repository).
- `.gitignore` (ignores `*.pem`, `*.key`, `.venv/`, build artifacts), `.gitattributes`
  (marks `*.pdf` as binary), and `LICENSE` (MIT).

## Verification gate

Every pull request must pass the repository verification gate and include the session's
command output in the pull request description:

1. **Base install (no optional extras):** install with `pip install -e .` in an
   environment without `cryptography` or `reportlab` and run:
   ```sh
   python -m unittest -v
   ```
   Core tests must pass; signing and PDF tests must skip cleanly, proving zero hard
   dependency on optional extras.
2. **Full extras:** install with `pip install -e ".[sign,pdf]"` and run:
   ```sh
   python -m unittest -v
   ```
   All tests must pass. On Linux and macOS, the Unix symlink test
   (`test_keygen_refuses_a_dangling_symlink`) and POSIX `0o600` private-key permission
   check must run without skipping. On Windows without symlink privileges, that symlink
   test skips locally and is covered by Ubuntu in CI (macOS is not in GitHub Actions CI
   because GitHub runners cancelled `macos-latest` and `macos-14` immediately on this
   repository).
3. **Static lint:**
   ```sh
   pyflakes fairproof.py test_fairproof.py
   ```
   Must exit 0 with no warnings.
4. **Clean diff check:** before pushing or opening a pull request, inspect changed files:
   ```sh
   git diff --stat origin/main
   ```
   Confirm only files intended for the issue are modified and no temporary outputs,
   keys, or generated reports are staged.

## Product guardrails (mandatory)

- **HR-tech / hiring only:** all code, tests, examples, and documentation must stay
  scoped to hiring and employment screening decisions. Never add lending, credit, or
  loan examples or wording.
- **Statistical summaries only:** outputs report statistics on the single input CSV
  only. Never include legal interpretations, regulatory claims, or verdicts on the
  model or process behind the decisions.
- **Banned compliance and certification wording:** never use prohibited words in
  generated readings, PDFs, CLI output, or user-facing documentation:
  `audit`, `bias audit`, `certified`, `certification`, `compliant`, `compliance`,
  `ADMT-ready`, `fair`, `fairness`, `unbiased`, `anonymised` (or `anonymi*` /
  `de-identif*`), `privacy protection`, `legal`, `legal advice`, `lending`, `loan`.
  The product name (`Evenways`) and package/command name (`fairproof`) are allowed;
  standalone `fair` and `fairness` are not. `WordingGuardTests` in `test_fairproof.py`
  enforces the `BANNED` regex on generated readings and PDFs.
- **Small-cell suppression is not a privacy guarantee:** complementary suppression hides
  groups below `--min-cell` (default 5) and every subtotal containing them so
  subtraction within one report cannot recover hidden counts. Group names remain
  visible, and separate runs or external totals can reveal hidden counts. Never frame
  suppression as anonymization, de-identification, or privacy protection.
- **"Signed" means Ed25519 key signatures only:** "signed" refers strictly to Ed25519
  signatures created with `fairproof sign` / `fairproof report --pdf --key` and
  verified with `fairproof verify` against a published public key — never a bare
  SHA-256 hash or checksum. Evenways has not published an issuing key yet; unsigned
  PDFs must say plainly that they are unsigned.
- **Never commit private keys or real candidate data:** never commit `*.pem`, `*.key`,
  or real applicant/candidate records. Use synthetic data (such as
  `examples/screening.csv`) and throwaway keys in temporary directories only.

## Owner-lane paths

`.github/owner-paths.txt` defines paths in the owner's lane:

- `.github/owner-paths.txt`
- `LICENSE*`, `LICENCE*`
- `*stripe*`, `*checkout*`, `*payment*`
- `TERMS*`, `PRIVACY*`, `EULA*`, `DPA*`, `legal/*`

Pull requests touching any of these paths are blocked by Release Manager's guard unless
the pull request carries the `owner-ok` label. Only Release Manager may add `owner-ok`
after the owner's explicit approval; workers must never add `owner-ok` or modify
`.github/owner-paths.txt` without authorization.
