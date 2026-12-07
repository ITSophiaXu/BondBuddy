# Synthetic financial checker regression

Run from the repository root (Python 3.11+ with `python/requirements.txt`):

```powershell
$env:PYTHONPATH='python;python/tests'
python -m unittest discover -s python/tests/financial_checker -t python/tests -v
python -m financial_checker.replay --output <private-output-path>
```

`baseline.json` is the frozen PR0 measurement of the unmodified checker at
`ada18d0`. Never regenerate that file to accommodate a product change. It
contains scores and synthetic location IDs only. Use separate files for later
scores. Its answers come directly from the generator, not the checker plan.
Comma grouping and full-width numeric spelling are semantically equivalent.

The generator writes real DOCX originals, DOCX notes, and XLSX statements.
There are 19 transformations, four scenario classes, a 353-position correct
cohort, and orthogonal mechanism probes. The replay scores the unchanged
synthetic model artifact and host-repaired artifact separately. Missing and
ambiguous evidence must preserve the original. The baseline intentionally
contains product failures; expected failures identify known root-cause debt.
R5 is a transport/status mechanism, covered by worker tests rather than a
numeric Word position. Follow-up PRs must add decidable positive and adversarial
cases for their own mechanism; these broad probes alone do not prove coverage.

Static checks scan direct financial/delivery Python, financial submodules and
worker financial/delivery TypeScript. `STANDARD` documents every allowed large
numeric constant. The pre-existing native extractor's literal period/legacy
identity rules are explicitly recorded as expected-failure debt; this is not
a claim that all existing production code already satisfies G1. The guard
rejects new violations. `FC_PRIVATE_NAMES` may point to a local-only list of
sample proprietary names; no matched text is printed.

Private replay and an untouched authorized holdout are separate acceptance
requirements. None has been scored by this synthetic harness: **泛化未证明**.
Do not copy originals, extracted text, financial values, complete logs or
customer identifiers into this directory, commits, PRs or issue comments.
Development self-tests do not imply user acceptance or production deployment.
