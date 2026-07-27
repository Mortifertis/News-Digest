# Clustering quality benchmark

`clustering_golden.jsonl` is an offline golden dataset for measuring the
existing clustering implementation. It contains realistic, synthetic news
copy rather than downloaded copyrighted articles. Every line is one JSON
object with the following required fields:

* `article_id`: unique publication identifier;
* `expected_story_id`: human-assigned event identifier;
* `language`: `ru`, `en`, or `fr`;
* `title`, `summary`, `canonical_url`, and ISO-8601 `published_at`.

The initial baseline has 180 publications in 45 stories, evenly divided
between Russian, English, and French. Four source variants per story exercise
reused/live URLs, exact text hashes, fuzzy copy, updated summaries, and event
times close to the 72-hour candidate-window boundary. Closely related recurring
subjects (budgets, rates, appointments, quarterly labour reports, disasters,
and transport interruptions) provide negative pairs that share vocabulary.

Run the benchmark without touching the application's configured database:

```bash
python -m app.cli evaluate-clustering \
    --dataset benchmarks/clustering_golden.jsonl
```

The runner creates a temporary in-memory database and invokes the production
clustering service without changing its algorithm or thresholds. The metric
module also exposes language breakdowns, similarity-score distribution, and
the membership of false-merge and false-split errors for programmatic use.

Pairwise precision and recall treat every pair of publications as a decision.
A false merge is a predicted cluster containing more than one expected story;
a false split is an expected story occurring in more than one predicted
cluster. The false-merge rate is false-merge clusters divided by all predicted
clusters. Initial acceptance targets are precision >= 0.92, recall >= 0.75,
and false-merge rate <= 5%; the command reports measurements but deliberately
does not enforce them as a test gate while the baseline is being established.
