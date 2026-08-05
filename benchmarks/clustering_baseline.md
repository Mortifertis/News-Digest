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

## Reusable URL content guard experiment

The experiment was run on 2026-07-31 from base commit
`c612715d55f776175fe45644239374571397935e`. Only the adversarial dev
partition was used; the holdout was not run. The tested guard thresholds were
60, 65, 70, 75, 80, 82, 85, 88, and 90. Threshold 60 gave the highest
reusable-URL recall and was selected; higher values all produced the same
lower recall.

| Result | Precision | Recall | F1 | False merges | False splits |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dev before | 0.231 | 0.167 | 0.194 | 7 | 26 |
| Dev after | 0.238 | 0.139 | 0.175 | 6 | 27 |
| `reused_live_url` after | 0.385 | 0.833 | 0.526 | 2 | 1 |

The scenario did not reach the requested perfect result. Six dev records use
URLs such as `/live/harborview`, whose final segment is not one of the
specified conservative reusable basenames; they therefore intentionally keep
permalink behavior. The experiment numbers are retained here rather than
relaxing the URL classifier or changing benchmark labels outside this
policy's scope.

## Reusable URL route-family correction

This correction was run on 2026-07-31 from base commit
`55827acd5890efb4d97fe3fa4187bc71039c04c2`. The dev-only sweep tested guard
thresholds 35, 40, 45, 50, 55, 60, 65, and 70. Both 35 and 40 produced the
perfect scenario result, so the higher threshold, 40, was selected. The
holdout partition was not run.

| Result | Precision | Recall | F1 | False merges | False splits |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dev before | 0.238 | 0.139 | 0.175 | 6 | 27 |
| Dev after | 0.429 | 0.167 | 0.240 | 4 | 26 |
| `reused_live_url` before | 0.385 | 0.833 | 0.526 | 2 | 1 |
| `reused_live_url` after | 1.000 | 1.000 | 1.000 | 0 | 0 |

The policy now recognizes exact reusable segments within route families, for
example `/live/harborview`, while continuing to reject substring matches. A
match also requires two shared Unicode event anchors from title and summary;
conservative prefix keys cover limited inflection without token-level fuzzy
matching.

## Short-text evidence experiment

The experiment used the PR 21 base
`dda792729acb5fa615f99c033dc1c148b6ac38da` and only the adversarial dev
partition. Marker-supported score floors 20, 25, 30, 35, 40, 45, and 50 were
tested. A floor of 20 and a conservative high-title threshold of 95 were
selected: this was the highest-recall combination with no short-text false
merges. The candidate window is 24 hours. Neither the holdout partition nor
the full adversarial corpus was run.

| Result | Precision | Recall | F1 | False merges | False splits |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dev before | 0.429 | 0.167 | 0.240 | 4 | 26 |
| Dev after | 0.529 | 0.250 | 0.340 | 4 | 23 |
| `short_text` before | 1.000 | 0.000 | 0.000 | 0 | 3 |
| `short_text` after | 1.000 | 1.000 | 1.000 | 0 | 0 |
| `reused_live_url` after | 1.000 | 1.000 | 1.000 | 0 | 0 |

## Short-text contract hardening

This corrective run is based on PR 21 commit
`dda792729acb5fa615f99c033dc1c148b6ac38da`. It preserves the accepted
short-text and reusable-URL assignments on the adversarial dev partition.
Generic short exact hashes are no longer sufficient to merge articles;
short hash matches now require an informative title and two anchors on both
sides. Long exact-hash and long fuzzy behavior are unchanged.

Short-text traces now distinguish high-title from marker-supported matches,
record the effective threshold, typed shared markers, marker-conflict
categories, and the best rejected candidate with rejection reasons.

| Result | Precision | Recall | F1 | False merges | False splits |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dev before | 0.529 | 0.250 | 0.340 | 4 | 23 |
| Dev after | 0.529 | 0.250 | 0.340 | 4 | 23 |
| `short_text` after | 1.000 | 1.000 | 1.000 | 0 | 0 |
| `reused_live_url` after | 1.000 | 1.000 | 1.000 | 0 | 0 |

The smoke result remains precision, recall, and F1 1.000, with no false
merges or splits. Neither the holdout partition nor the full adversarial
corpus was run for this correction.

## Structured marker conflict experiment

The experiment is based on main commit
`ab71804bffac399adf51e7794ea463042a3da14b` (after PR #22). It treats quarter,
year, percentage, and explicit calendar date as hard-conflict categories.
Generic numbers are diagnostic only and cannot veto or support a match.

The recorded pre-change dev result was precision 0.529, recall 0.250, F1 0.340,
4 false merges, and 23 false splits. The structured-marker run produced
precision 0.643, recall 0.250, F1 0.360, 5 reported false-merge cluster
compositions, and 23 false splits. The recurring-report slice improved from 2
to 0 false merges (with 3 false splits). Short-text and reused-live-URL slices
remained at precision, recall, and F1 1.000 with no false merges or splits; the
smoke suite also remained 1.000 throughout.

Only smoke and adversarial dev were evaluated. Holdout and the complete
adversarial corpus were deliberately not run.

## Case-aware evaluation correction

This correction is based on commit
`0f65eff573b7c8496bf3dc802e2f605d8cbd66a1`, after PR #23. The legacy global
dev result was precision 0.643, recall 0.250, F1 0.360, 5 false merges, and 23
false splits. Isolating each `case_id` produced the authoritative result:
precision 0.900, recall 0.250, F1 0.391, 1 false merge, and 23 false splits.

Isolation removed four cross-case compositions: the independent 71-hour
boundary pairs and chain fixtures no longer share a candidate search space.
The only remaining false merge is the production-policy conflict between
`en-minister-appointed` and `en-minister-fired`, which intentionally remains
for the subsequent action-polarity change. This correction changes only the
evaluator, its CLI, tests, CI invocation, and documentation; production
clustering, thresholds, labels, and benchmark records are unchanged. The
holdout partition and complete adversarial corpus were not run.

## Action-polarity evidence experiment

The experiment is based on commit
`95099203d8b0eb6591869c07a9747f750c0d3596`. It adds conservative
`personnel_role`, `decision_outcome`, and `policy_rate` families. Resolution is
title-first, with summary fallback only when the title has no state. Multiple
states in the selected source make the family ambiguous and therefore prevent
a hard veto.

On the isolated 24-case authoritative development split, precision changed
from 0.900 to 1.000, recall remained 0.250, F1 changed from 0.391 to 0.400,
false merges fell from 1 to 0, and false splits remained 23. In particular,
the Elena Ward appointed/fired merge was eliminated. The holdout split was
not evaluated during this experiment.

## Action evidence contract sealing

Base commit: `c06a049c38e941b0520b3575fe21bdb8380bdcd5`.

This update seals the action-evidence diagnostic contract without changing
clustering thresholds, windows, scoring, labels, or benchmark partitions. It
fixes confirmed multilingual action patterns for French `nomination`, French
policy-rate `relève` / `relevé` / `relevée`, and Russian approval forms split
between active `утвердил` / `утвердила` / `утвердили` and passive `утверждён` /
`утвержден` / `утверждена` / `утверждено` / `утверждены`.

Production regression coverage now exercises action conflicts through the real
clustering/evaluation path, including fuzzy, short-text, reusable-URL fallback,
and mixed marker/action evidence. Rejection reasons are serialized in decision
traces for reusable and fuzzy evidence so diagnostics expose why a candidate was
rejected.

A typed quality gate was added for smoke and authoritative adversarial-dev
checks. The authoritative constraints preserve precision at `1.000`, allow
recall improvements above the `0.250` floor, require F1 to remain at or above
`0.400`, and keep false merges at zero with false splits no higher than `23`.
No holdout run was performed for this daily-CI contract change.

## End-to-end action contract coverage

Base commit: `f8220b4599f1a16002244d0ff943c1b824c1138c`.

This contract update adds a production regression suite in
`tests/test_action_conflicts.py` and a deterministic synthetic fixture in
`tests/fixtures/clustering_action_conflicts.jsonl`. The suite exercises the
real clustering/evaluation path for multilingual personnel action conflicts,
same-state compatibility, decision outcomes, policy-rate actions, short-text
vetoes, reusable-URL rejection, reusable-to-fuzzy fallback, fuzzy fallback, mixed
marker/action conflicts, and ambiguous action profiles.

The fixture is intentionally isolated from the authoritative adversarial
development and holdout corpora. It protects specific trace and provenance
contracts: rejected candidates stay inside nested evidence traces, compatible
fallback candidates populate the main candidate fields, reusable and fuzzy
candidate provenance are not mixed, and JSON trace output remains deterministic
and JSON-compatible.

No clustering policy, threshold, candidate window, scoring behavior, benchmark
label, dev/holdout split, or quality-profile constraint was changed. The smoke
and adversarial-dev quality gates remain the authoritative regression checks for
current production metrics. The holdout corpus was not run for this contract
commit.

## Conservative same-event paraphrase experiment

Base commit: `2d530f1792212e9187b1819ada1a6fc1868f2a99`.

This experiment adds a separate conservative paraphrase fallback after the
standard fuzzy policy. It keeps the fuzzy score formula and language thresholds
unchanged, and introduces two narrower acceptance modes:

- `anchor_rich`, with score floor `55`, for long articles that share at least
  four non-numeric content anchors and have no marker/action conflicts.
- `concept_supported`, with score floor `40`, for the narrow rail-transit
  service-opening concept pair, requiring shared concepts plus distinctive
  shared place/entity anchors.

Expected adversarial-dev movement is from precision `1.000`, recall `0.250`,
F1 `0.400`, false merges `0`, false splits `23` to precision `1.000`, recall
`0.333`, F1 `0.500`, false merges `0`, false splits `20`. The three removed
false splits are the authoritative same-event paraphrase EN museum, FR metro,
and RU metro pairs. No holdout run was performed for this experiment.
