# Changelog

## [0.1.0] - 2026-12-06

First release of meps-x, a research toolkit for studying Members of the European Parliament on X.

* Roster and national-party / EP-group history from EP Open Data, clipped to the parliamentary term.
* Pluggable post source, with a reference adapter for the official X API v2 and an offline replay source.
* Dictionary topic tagging and summaries by party, EP group and month as of the post date.
* Blind hand-coding sheets driven by a YAML codebook, a codings table, and inter-coder agreement:
  Cohen's kappa, Krippendorff's alpha (nominal), per-class F1, and a disagreement list.
* xAI (Grok) coder (`mepsx code --coder xai` / `meps-x code`). It reads the codebook from files
  (prose plus allowed labels), calls `https://api.x.ai/v1` with structured JSON output at temperature 0
  and `reasoning_effort` high, and writes a CSV that imports into the same agreement step.
  The prompt omits codebook chapter 10 and sends opaque post indices instead of platform ids.
  Runs store the model id, codebook hash, prompt version 2 and timestamp, cache results
  (the cache key includes batch size and, above 1, the ordered batch), and can estimate cost with `--dry-run`.
  `--batch-size` greater than 1 prints a warning; use 1 for a coding compared with humans.
  Blame on the v1.1 scheme is capped at three labels, matching the hand sheet.
  `coding agree --sheet-format owner` reads the Polish hand sheet; `coding export-owner` writes the
  wide SQLite table the private agreement script reads. `coding agree` on a toolkit sheet is the
  canonical published metric.
  The reference scheme shipped with this release is the Polish v1.1 pilot codebook
  (stance toward the EU, target of critique, frame, direction of integration, Polexit discourse
  function, blame attribution, sentiment toward the EU and toward Russia, confidence, justification).
* CSV re-import clears a label when the cell is empty and leaves it when the column is absent, for every
  dimension including multi-value frames and blame. A short row or a row with extra fields is rejected
  before any write. A model import that changes a label must restate model, codebook hash, prompt version,
  reasoning effort, temperature and timestamp together; a partial set, or a label change with no model
  columns on a coding that already has them, is rejected. Confidence, justification and `rt` stay when
  their columns are absent and that same run is imported again. A different run clears an omitted
  annotation instead of keeping the previous model's sentence or confidence.
* The Polish sheet adapter requires the pilot headers and reads an Excel hyperlink when the cell text
  is not a status URL. `coding export-owner` checks the header, requires a data row, and only then
  replaces that coder's rows in one transaction.
* An LLM coder still has to be validated against human coding before its labels are used as a measure.

The repository contains code only: no posts, no X user data, and no API keys.
