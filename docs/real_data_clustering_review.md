# Real-data clustering review workflow

This workflow creates a private, reproducible local review batch from articles
already stored in the SQLite database. It does not fetch RSS, recluster, or
change clustering settings during export. The exported article content and
manual labels live under `local/real_reviews/`, which is ignored by Git.

## Step 1: refresh local RSS data

```bash
python -m app.cli refetch
```

## Step 2: export a continuous review slice

```bash
python -m app.cli export-real-clustering-review \
  --output-dir local/real_reviews/batch-001 \
  --latest-articles 150 \
  --languages en,fr,ru
```

The exporter writes `manifest.json`, `articles.jsonl`, `labels.tsv`,
`near_misses.jsonl`, and `review.html`. The manifest records the real
clustering settings, article and near-miss hashes, snapshot ID, language counts,
and source counts.

## Step 3: review blind first

Open:

```text
local/real_reviews/batch-001/review.html
```

Start in blind mode. Only enable **Show production predictions** after forming
independent judgments. The toggle reveals predicted clusters, match type,
similarity scores, predicted grouping, and near-miss pairs.

## Step 4: label stories manually

Fill in:

```text
labels.tsv
```

Rule: one real-world story equals one `expected_story_id`. Do not copy or derive
manual labels automatically from production cluster IDs. Keep `expected_story_id`
empty for `pending`, `unsure`, and `exclude` rows. `pending` blocks compilation.
Rows may be sorted in any order: compilation follows canonical `articles.jsonl`
order. Rows must never be added or removed.

## Step 5: compile a private evaluator dataset

```bash
python -m app.cli compile-real-clustering-benchmark \
  --snapshot-dir local/real_reviews/batch-001 \
  --output local/real_reviews/batch-001/real_benchmark.jsonl
```

The compiler validates the complete manifest, snapshot ID, canonical order,
near-miss evidence, hashes, and read-only TSV columns, excludes
`unsure` and `exclude`, and writes evaluator-compatible JSONL without `case_id`.
The required evaluation scope is global.

Source, feed, and article IDs are logical hashes of stable natural fields, not
database primary keys. An article uses its published time when available and
falls back to its creation time, so RSS records without a published time still
have stable, time-sensitive logical IDs. Near-miss evidence uses the production
clustering settings captured by the snapshot. Review HTML links only absolute
HTTP and HTTPS article URLs without credentials or control characters; all
other URI forms are rendered as unavailable.

The compiler resolves its output path before checking collisions. Aliases that
use `.`, `..`, absolute paths, or symlinks therefore cannot overwrite any
snapshot contract file.

## Step 6: evaluate production clustering on the private baseline

```bash
python -m app.cli evaluate-clustering \
  --dataset local/real_reviews/batch-001/real_benchmark.jsonl \
  --case-scope global \
  --trace-output local/real_reviews/batch-001/real_traces.jsonl \
  --json-output local/real_reviews/batch-001/real_report.json
```

## Annotation protocol for the first baseline

Create the first real baseline only after the reproducibility corrective commit
that introduced these guarantees.

Pre-pilot verification is complete. A file-backed SQLite integration test runs
the real export, annotation, compilation, and global evaluation CLI entrypoints
without network access. The first manually labeled baseline remains pending.

- Label at least 100 articles completely; 150–300 is preferable.
- Use a continuous time slice rather than cherry-picking suspicious clusters.
- Label every article in the slice.
- Use `unsure` only for genuinely ambiguous cases.
- Do not change the clustering algorithm before saving the first report.
- Do not add a real-data quality gate until the first batch is complete.
- Treat the first labeled batch as a baseline, not as a tuning result.
- If EN/FR/RU data is sparse, do not force equal language quotas; the manifest
  should honestly record the observed distribution.

## Paraphrase note

The current `anchor_rich` contract is a narrow museum-specific anchor-rich
fallback. It requires the shared anchor `museum`; it is not a general policy for
any four shared anchors.

## Privacy and Git safety

Real RSS article content, labels, compiled benchmarks, traces, and reports are
private local artifacts. They should remain under `local/real_reviews/` unless an
explicit review approves committing sanitized material.
