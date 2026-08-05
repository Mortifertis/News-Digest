# Clustering benchmarks

The two offline datasets serve different purposes. Both contain synthetic
copy, not downloaded or copyrighted articles, and neither proves production
quality.

## Dataset roles

### Authoritative tuning corpus

The authoritative tuning corpus is the adversarial benchmark family under
`benchmarks/`: the source `clustering_adversarial.jsonl` plus the deterministic
`clustering_adversarial_dev.jsonl` and `clustering_adversarial_holdout.jsonl`
partitions. Only the development partition is used while choosing thresholds,
policies, or quality-profile constraints; the holdout partition is reserved for
final milestone validation.

### Synthetic regression fixtures

Fixtures under `tests/fixtures`, including
`clustering_action_conflicts.jsonl`, protect narrow deterministic contracts in
the test suite. They are not authoritative quality profiles, are not used to
tune clustering thresholds, and must not be cited as evidence of general
clustering quality.

* `clustering_smoke.jsonl` contains 225 deliberately near-duplicate
  publications in Russian, English, and French. It is a pipeline regression
  check for loading, provenance, normalization, clustering, and metrics. Its
  perfect baseline is expected and is not evidence that the threshold works.
* `clustering_adversarial.jsonl` is the source corpus of hand-designed
  publications. It challenges the algorithm with paraphrases, recurring
  reports,
  same-entity/different-event pairs, a reused live URL, 71/73-hour boundary
  reports, lexical chains, empty summaries, short text, dates, numbers, and
  `Live`, `Breaking`, and `Update` headline forms. Its time-boundary fixtures
  independently cover 0h/71h matching, a same-story 0h/73h split, unrelated
  0h/73h events, and a 0h/71h/73h chaining case.
* `clustering_adversarial_dev.jsonl` is the policy-development and tuning
  dataset. `clustering_adversarial_holdout.jsonl` is run only after all work
  for a policy milestone is complete. The full corpus remains available for
  historical and diagnostic compatibility, but is not used for tuning.
* `clustering_adversarial_dev.jsonl` and
  `clustering_adversarial_holdout.jsonl` are generated, deterministic
  partitions of that corpus. They must not be maintained as independent
  fixtures. Allocation is stratified by language and scenario, then performed
  on complete adversarial cases.

Every adversarial record has two distinct grouping labels:

* `expected_story_id` identifies one correct article cluster;
* `case_id` identifies all interacting stories in one adversarial scenario.

For example, reports about a minister's appointment and dismissal have
different `expected_story_id` values but the same `case_id`, because the
stories compete during clustering. Evaluation isolates these independent
cases in separate in-memory databases, so articles from unrelated experiments
cannot become candidates for each other. Expected stories within one case
still compete and can therefore expose a false merge. The split is made by
`case_id`,
not by story or article. No case, and consequently no expected story inside a
case, can cross the boundary. Each language/scenario combination has separate
case families on both sides, so dev and holdout exercise the same error
classes with different entities.

The evaluation scope is explicit. `global` retains the historical behavior
and lets every record share one clustering search space. `isolated` requires a
valid `case_id` on every record and runs each case independently. The default,
`auto`, selects `isolated` when all records have case IDs and `global` when
none do; partially labelled datasets are invalid. Thus dev/holdout allocation
and evaluation isolation use the same experimental unit without isolating
individual expected stories.

Adversarial records use `scenario` to enable per-challenge metrics. Labels
include `same_event_paraphrase`, `same_entity_different_event`,
`reused_live_url`, `time_boundary`, `transitive_chain`, `short_text`, and
`recurring_report`.

Run either corpus without touching the configured application database:

```bash
python -m app.cli evaluate-clustering \
    --dataset benchmarks/clustering_smoke.jsonl \
    --case-scope auto
python -m app.cli evaluate-clustering \
    --dataset benchmarks/clustering_adversarial_dev.jsonl \
    --case-scope auto \
    --threshold-sweep 60,65,70,75,80,82,85,88,90,92
```

The runner uses in-memory SQLite and the production clustering service without
changing its algorithm or thresholds. Reports are diagnostics, not CI quality
gates. Inspect score distributions and error memberships before performing a
threshold sweep; do not edit the data to manufacture an attractive F1 score.
Tune hypotheses on the dev partition and reserve holdout for final checks.
The dev split is intended for development and diagnostics. Do not use the
holdout split to choose thresholds, policies, or other parameters. Regenerate
both derived files after changing the source corpus:

```bash
python -m app.evaluation.split_dataset
```

Short articles below the ordinary fuzzy minimum use a separate evidence
policy after URL and hash checks. It requires a meaningful title, at least
two content anchors, the same language, and a 24-hour candidate window. A
match needs either very high title similarity with two shared anchors, or a
shared structured event marker, a shared anchor, and a conservative title
score floor. Quarters, years, and percentages are normalized; conflicting
marker categories cannot support a match. This policy does not alter long
text fuzzy scoring and does not perform general numeric conflict detection.
For a short exact-hash match, both articles must independently have a title
of at least 20 normalized characters and at least two title/summary content
anchors; a summary is not mandatory. Accepted diagnostics explicitly report
whether the effective path was `high_title` (the configured title threshold)
or `marker_supported` (the fixed score floor). Rejected diagnostics retain
the deterministically best candidate, typed markers, conflict categories,
both thresholds, and all applicable rejection reasons.

Normal evaluation reports include per-article JSONL decision traces. A sweep
prints a compact comparison table and does not impose a quality gate.

Reusable canonical URLs include exact route segments such as `/live`,
`/live/<slug>`, and `/news/live/<slug>`. Classification compares complete,
decoded path segments; substrings such as `live-concert` are not reusable.

## Structured event markers

Content matching recognizes explicit ISO (`2026-03-15`), dotted European
(`15.03.2026`), and named English, French, and Russian calendar dates, both
with and without a year. Quarters, years, percentages, and explicit dates are
identity markers: disjoint values in a category veto reusable-URL, short-text,
and ordinary fuzzy content matching when both articles provide that category.

Generic numeric counts are retained in decision traces for diagnosis, but are
not hard conflicts: a count can legitimately change as a story develops. A
rejected fuzzy candidate is removed before ranking, so a lower-scoring,
marker-compatible candidate can still match. When every candidate conflicts,
the best rejection is preserved only in the nested `fuzzy_marker_evidence`
trace; the main candidate provenance remains empty.

## Action-polarity evidence

Resolved action states are negative evidence only: sharing a state never makes
a candidate acceptable. Personnel, decision, and policy-rate actions require
family-specific role, decision-object, or monetary-policy context, which keeps
common uses of words such as “named” and non-monetary “rate” out of the veto.
Open/close and start/end are deliberately excluded because they commonly
represent stages of one event rather than mutually exclusive outcomes.

A family with multiple states in the title (or, when the title has none, in
the summary) is recorded as ambiguous and does not cause a hard conflict.
Diagnostics expose resolved states, ambiguous families, shared states, and
conflicts. A rejected reusable-URL or higher-scoring fuzzy candidate does not
stop the search: exact-hash, short-text, and compatible fuzzy fallbacks retain
their existing order and acceptance requirements.

## Evaluation vs quality gates

`evaluate-clustering` is a diagnostic command: it runs the production
clustering path over a JSONL corpus and reports metrics, traces, false merges,
and false splits. `check-clustering-quality` runs the same evaluator and then
applies a typed quality profile. CI uses the gate command so benchmark
regressions fail the build instead of merely printing numbers.

The authoritative daily profile is `adversarial-dev` on
`benchmarks/clustering_adversarial_dev.jsonl` with isolated `case_id` scope. Its
constraints are minimum precision/recall/F1 values and maximum false-merge /
false-split counts, not exact snapshots. This lets future production changes
improve recall or reduce false splits without breaking the gate, while still
blocking precision regressions and scenario-specific false merges.

The holdout split is intentionally not run in daily CI. It remains reserved for
less frequent validation after development decisions have been made against the
dev split, reducing accidental tuning against holdout labels.

## Standard fuzzy vs. paraphrase fallback

The standard fuzzy clustering policy remains the primary high-precision path:
it still uses title/full-text token-set scores and the existing language
thresholds. The conservative paraphrase fallback is a separate evidence policy
that runs only after exact, reusable-URL, short-text, and standard fuzzy paths
have not accepted a candidate.

The global fuzzy threshold is not lowered because doing so would make broad
lexical similarity sufficient for merges. The paraphrase fallback instead adds
structured requirements: marker/action conflicts remain hard vetoes, anchor-rich
acceptance needs many shared content anchors, and concept-supported acceptance
is limited to a rail-transit service-opening contract.

Distinctive anchors are intentionally lightweight shared place/entity evidence,
not full NER. The rail concept-supported path requires these anchors so that two
articles with the same generic transit-opening concept but different cities do
not merge.

The synthetic `tests/fixtures/clustering_paraphrase_evidence.jsonl` fixture is
isolated from the authoritative corpus and is used for regression coverage, not
threshold tuning, dev/holdout split membership, or holdout evaluation.
