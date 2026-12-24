# Held DA NCR Average candidate extraction (one report)

This is a separate local review lane. It is not the December 3 review queue, and does not alter it. It reads a pinned legacy paired capture and exactly one selected range report, using the existing two-identity geometry parser. It does not collect data, authorize a mapping, produce model observations, assign a feature-ready timestamp or issue a forecast.

Requirements: Python 3.10+ and the same local `pdfplumber` dependency used by the existing geometry transcription. There is no network or database call. The command uses the existing paired-capture audit and checks the caller's independent manifest pin on both passes. The adjacent parser is the exact existing diagnostic source, copied without modification (its LF SHA-256 is verified). All paths/reads are scoped to the declared package, using that audit's bounds.

```sh
python -IB model_trainer/tools/review_da_price_report.py --capture "<existing local run>" --manifest-sha256 "<previously retained SHA256>" --as-of "<same Manila-day cutoff>" --report-id report-001 --report-date YYYY-MM-DD --cell Fish "Round Scad" Standard kg Local 5 1 10 left
```

The shown locator is an example, not a universal location. Request the independently observed report date, page, table, row and side; repeat `--cell` for up to eight distinct identities and locators. Only the exact five-field Local/Imported Round Scad identities are supported by this narrow parser. The column is always printed NCR **Average** (not Low, High or Prevailing): the parser checks both geometric table headers, source date, exact label, unit/category region, unique matching identity and requested locator; it separately returns the label and Average bounding boxes. Never reinterpret another price statistic.

Successful output is private JSON on stdout. A candidate may contain a literal decimal transcription, locator and bounding boxes; that is not a reviewed price or model-ready input. Unsupported or ambiguous identity/locator is held with a reason and **no value**. Each record has false source, identity and time authentication flags, no feature-ready timestamp or approval, and false eligibility. The result always counts zero reviewed/model-ready rows. A rejected manifest, unsupported date/statistic, integrity/shape mismatch or later input fails closed (no partial value-bearing output). Usage errors exit 2; rejection exits 1; completion exits 0 even if all candidates were held.

The retained capture pin verifies local bytes, not official authorship or timely availability. Recorded source, parse and capture times are not a trusted clock and not feature-readiness. The current tool does not feed the old queue or make its per-series observations. Keep review decisions, independent source/type/identity verification, feature-readiness and prospective authorization in their separate protocol. Never commit a capture, a private report or its value-bearing output.
