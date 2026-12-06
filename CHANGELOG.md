# Changelog

## [0.1.0] - 2026-12-06

First release of meps-x, a research toolkit for studying Members of the European Parliament on X.

* Roster and national-party / EP-group history from EP Open Data, clipped to the parliamentary term.
* Pluggable post source, with a reference adapter for the official X API v2 and an offline replay source.
* Dictionary topic tagging and summaries by party, EP group and month as of the post date.
* Blind hand-coding sheets driven by a YAML codebook, a codings table, and inter-coder agreement:
  Cohen's kappa, Krippendorff's alpha (nominal), per-class F1, and a disagreement list.
* xAI (Grok) coder (`mepsx code --coder xai` / `meps-x code`). It reads the codebook from files
  (prose plus allowed labels), calls `https://api.x.ai/v1` with structured JSON output at temperature 0,
  and writes a CSV that imports into the same agreement step. Runs store the model id, codebook hash,
  prompt version and timestamp, cache results, and can estimate cost with `--dry-run`.
  The reference scheme shipped with this release is the Polish v1.1 pilot codebook
  (stance toward the EU, target of critique, frame, direction of integration, Polexit discourse
  function, blame attribution, sentiment toward the EU and toward Russia, confidence, justification).
* An LLM coder still has to be validated against human coding before its labels are used as a measure.

The repository contains code only: no posts, no X user data, and no API keys.
