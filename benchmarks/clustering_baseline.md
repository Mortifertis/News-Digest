# Clustering diagnostics baseline

This baseline was recorded on 2026-07-31 from commit
`d63a36eb5b37d8355acc18a9e79e3cc276f1309d`. The smoke dataset is
`benchmarks/clustering_smoke.jsonl`; the other default results use the full,
dev, and holdout variants of `clustering_adversarial.jsonl`.

| Dataset | Articles | Expected | Predicted | Precision | Recall | F1 | False merges | False splits |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Smoke | 225 | - | - | 1.000 | 1.000 | 1.000 | 0 | 0 |
| Full adversarial | 147 | 81 | 115 | 0.222 | 0.174 | 0.195 | 16 | 51 |
| Adversarial dev | 74 | - | - | 0.231 | 0.167 | 0.194 | 7 | 26 |
| Adversarial holdout | 73 | - | - | 0.250 | 0.182 | 0.211 | - | - |

## Dev threshold sweep

The following values were produced by a real run against
`benchmarks/clustering_adversarial_dev.jsonl` in the requested threshold
order.

| Threshold | Precision | Recall | F1 | False merges | False splits |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 60 | 0.298 | 0.389 | 0.337 | 10 | 18 |
| 65 | 0.278 | 0.278 | 0.278 | 9 | 22 |
| 70 | 0.233 | 0.194 | 0.212 | 9 | 25 |
| 75 | 0.259 | 0.194 | 0.222 | 7 | 25 |
| 80 | 0.231 | 0.167 | 0.194 | 7 | 26 |
| 82 | 0.231 | 0.167 | 0.194 | 7 | 26 |
| 85 | 0.231 | 0.167 | 0.194 | 7 | 26 |
| 88 | 0.286 | 0.167 | 0.211 | 6 | 26 |
| 90 | 0.300 | 0.167 | 0.214 | 5 | 26 |
| 92 | 0.316 | 0.167 | 0.218 | 4 | 26 |

The dev partition is intended for development and threshold experiments.
The holdout result is one fixed default run; repeatedly consulting holdout
while tuning would invalidate it as an independent check. These metrics are
diagnostics and are not currently a CI quality gate.
