# Clustering benchmarks

The two offline datasets serve different purposes. Both contain synthetic
copy, not downloaded or copyrighted articles, and neither proves production
quality.

* `clustering_smoke.jsonl` contains 225 deliberately near-duplicate
  publications in Russian, English, and French. It is a pipeline regression
  check for loading, provenance, normalization, clustering, and metrics. Its
  perfect baseline is expected and is not evidence that the threshold works.
* `clustering_adversarial.jsonl` contains 96 hand-designed publications. It
  challenges the algorithm with paraphrases, recurring reports,
  same-entity/different-event pairs, a reused live URL, 71/73-hour boundary
  reports, lexical chains, empty summaries, short text, dates, numbers, and
  `Live`, `Breaking`, and `Update` headline forms.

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
```

The runner uses in-memory SQLite and the production clustering service without
changing its algorithm or thresholds. Reports are diagnostics, not CI quality
gates. Inspect score distributions and error memberships before performing a
threshold sweep; do not edit the data to manufacture an attractive F1 score.
