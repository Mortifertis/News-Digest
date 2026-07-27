# Clustering benchmarks

The two offline datasets serve different purposes. Both contain synthetic
copy, not downloaded or copyrighted articles, and neither proves production
quality.

* `clustering_smoke.jsonl` contains 225 deliberately near-duplicate
  publications in Russian, English, and French. It is a pipeline regression
  check for loading, provenance, normalization, clustering, and metrics. Its
  perfect baseline is expected and is not evidence that the threshold works.
* `clustering_adversarial.jsonl` contains 111 hand-designed publications. It
  challenges the algorithm with paraphrases, recurring reports,
  same-entity/different-event pairs, a reused live URL, 71/73-hour boundary
  reports, lexical chains, empty summaries, short text, dates, numbers, and
  `Live`, `Breaking`, and `Update` headline forms. Its time-boundary fixtures
  independently cover 0h/71h matching, a same-story 0h/73h split, unrelated
  0h/73h events, and a 0h/71h/73h chaining case.
* `clustering_adversarial_dev.jsonl` and
  `clustering_adversarial_holdout.jsonl` are deterministic, story-level
  partitions of that corpus. No `expected_story_id` crosses the boundary;
  allocation is stratified by language, scenario, and story size where each
  stratum contains enough stories to divide.

Adversarial records use `scenario` to enable per-challenge metrics. Labels
include `same_event_paraphrase`, `same_entity_different_event`,
`reused_live_url`, `time_boundary`, `transitive_chain`, `short_text`, and
`recurring_report`.

Run either corpus without touching the configured application database:

```bash
python -m app.cli evaluate-clustering \
    --dataset benchmarks/clustering_smoke.jsonl
python -m app.cli evaluate-clustering \
    --dataset benchmarks/clustering_adversarial.jsonl
python -m app.cli evaluate-clustering \
    --dataset benchmarks/clustering_adversarial_dev.jsonl \
    --threshold-sweep 60,65,70,75,80,82,85,88,90,92
```

The runner uses in-memory SQLite and the production clustering service without
changing its algorithm or thresholds. Reports are diagnostics, not CI quality
gates. Inspect score distributions and error memberships before performing a
threshold sweep; do not edit the data to manufacture an attractive F1 score.
Tune hypotheses on the dev partition and reserve holdout for final checks.
Normal evaluation reports include per-article JSONL decision traces. A sweep
prints a compact comparison table and does not impose a quality gate.
