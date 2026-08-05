from __future__ import annotations

import csv
import hashlib
import html
import json
import subprocess
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db.models import Article, ClusterArticle, FetchRun, StoryCluster
from app.services.action_evidence import compare_article_actions
from app.services.content_evidence import (
    compare_article_event_markers,
    shared_content_anchors,
)
from app.services.deduplicator import (
    article_event_time,
    score_article_pair,
)
from app.services.paraphrase_evidence import (
    compare_article_paraphrase_evidence,
    evaluate_paraphrase_acceptance,
)
from app.services.settings_service import get_int_setting

SNAPSHOT_SCHEMA_VERSION = 1
MAX_REVIEW_ARTICLES = 500
DEFAULT_MAX_ARTICLES = 300
DEFAULT_LATEST_ARTICLES = 150
SNAPSHOT_FILES = frozenset(
    {
        "manifest.json",
        "articles.jsonl",
        "labels.tsv",
        "near_misses.jsonl",
        "review.html",
    }
)
LABEL_HEADER = (
    "article_id",
    "published_at",
    "language",
    "source_name",
    "title",
    "predicted_cluster_id",
    "review_status",
    "expected_story_id",
    "notes",
)
SETTING_KEYS = (
    ("exact_url_window_hours", 720),
    ("exact_hash_window_hours", 72),
    ("short_text_candidate_window_hours", 24),
    ("short_text_title_similarity_threshold", 95),
    ("fuzzy_candidate_window_hours", 24),
    ("fuzzy_threshold_default", 82),
    ("fuzzy_threshold_en", 82),
    ("fuzzy_threshold_fr", 82),
    ("fuzzy_threshold_ru", 82),
    ("paraphrase_candidate_window_hours", 12),
    ("paraphrase_anchor_score_floor", 55),
    ("paraphrase_concept_score_floor", 40),
)


class RealReviewError(ValueError):
    pass


class ReviewStatus(StrEnum):
    PENDING = "pending"
    LABELED = "labeled"
    UNSURE = "unsure"
    EXCLUDE = "exclude"


@dataclass(frozen=True)
class RealReviewArticle:
    review_article_id: str
    database_article_id: int
    language: str
    source_id: str
    source_name: str
    feed_id: str
    feed_title: str
    title: str
    summary: str
    canonical_url: str
    published_at: str
    predicted_cluster_id: int
    predicted_cluster_title: str
    match_type: str
    similarity_score: float


@dataclass(frozen=True)
class RealReviewNearMiss:
    pair_id: str
    left_article_id: str
    right_article_id: str
    left_cluster_id: int
    right_cluster_id: int
    title_score: float
    full_text_score: float
    final_score: float
    time_delta_hours: float
    shared_anchors: tuple[str, ...]
    marker_conflicts: tuple[str, ...]
    action_conflicts: tuple[str, ...]
    paraphrase_shared_domains: tuple[str, ...]
    paraphrase_shared_events: tuple[str, ...]
    paraphrase_acceptance_mode: str | None


@dataclass(frozen=True)
class RealReviewManifest:
    schema_version: int
    snapshot_id: str
    generated_at: str
    code_revision: str | None
    selection: dict[str, object]
    clustering_settings: dict[str, int]
    article_count: int
    cluster_count: int
    source_count: int
    language_counts: dict[str, int]
    earliest_article_at: str | None
    latest_article_at: str | None
    articles_sha256: str
    near_misses_sha256: str


@dataclass(frozen=True)
class RealReviewLabel:
    article_id: str
    review_status: ReviewStatus
    expected_story_id: str | None
    notes: str


def _dt(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def isoformat_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _dt(value).isoformat().replace("+00:00", "Z")  # type: ignore[union-attr]


def parse_cli_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def stable_review_article_id(article: Article) -> str:
    payload = "\0".join(
        (
            str(article.source_id),
            str(article.feed_id),
            article.external_id or article.canonical_url,
            isoformat_utc(article.published_at) or "",
        )
    )
    return f"real-{hashlib.sha256(payload.encode()).hexdigest()[:16]}"


def _validate_modes(latest_articles, created_from, created_to, fetch_run_id):
    modes = sum(
        [
            latest_articles is not None,
            created_from is not None,
            fetch_run_id is not None,
        ]
    )
    if modes > 1:
        raise RealReviewError("selection modes are mutually exclusive")
    if created_to is not None and created_from is None:
        raise RealReviewError("created_to requires created_from")


def select_real_review_articles(
    session: Session,
    *,
    latest_articles: int | None,
    created_from: datetime | None,
    created_to: datetime | None,
    fetch_run_id: int | None,
    languages: tuple[str, ...],
    max_articles: int,
) -> tuple[Article, ...]:
    if max_articles > MAX_REVIEW_ARTICLES or max_articles < 1:
        raise RealReviewError("max_articles must be between 1 and 500")
    _validate_modes(latest_articles, created_from, created_to, fetch_run_id)
    if not languages or any(not item.strip() for item in languages):
        raise RealReviewError("languages must not be empty")
    known = set(session.scalars(select(Article.language).distinct()))
    unknown = set(languages) - known
    if unknown:
        raise RealReviewError(
            f"unknown languages: {', '.join(sorted(unknown))}"
        )

    stmt = (
        select(Article)
        .join(ClusterArticle, ClusterArticle.article_id == Article.id)
        .options(joinedload(Article.source), joinedload(Article.feed))
        .where(Article.language.in_(languages))
    )
    limit = min(latest_articles or max_articles, max_articles)
    if fetch_run_id is not None:
        run = session.get(FetchRun, fetch_run_id)
        if run is None or run.finished_at is None:
            raise RealReviewError("fetch run does not exist or is unfinished")
        stmt = stmt.where(Article.created_at >= run.started_at)
        stmt = stmt.where(Article.created_at <= run.finished_at)
    elif created_from is not None:
        stmt = stmt.where(Article.created_at >= created_from)
        if created_to is not None:
            stmt = stmt.where(Article.created_at <= created_to)
    else:
        latest_stmt = stmt.order_by(
            Article.created_at.desc(),
            Article.published_at.desc(),
            Article.id.desc(),
        ).limit(limit)
        rows = tuple(session.scalars(latest_stmt).unique())
        rows = tuple(
            sorted(
                rows, key=lambda item: (_dt(article_event_time(item)), item.id)
            )
        )
        if not rows:
            raise RealReviewError("selection is empty")
        return rows
    rows = tuple(session.scalars(stmt).unique())
    rows = tuple(
        sorted(rows, key=lambda item: (_dt(article_event_time(item)), item.id))
    )
    rows = rows[:max_articles]
    if not rows:
        raise RealReviewError("selection is empty")
    return rows


def _cluster_map(session: Session, articles: tuple[Article, ...]):
    ids = [item.id for item in articles]
    rows = session.execute(
        select(ClusterArticle, StoryCluster)
        .join(StoryCluster, StoryCluster.id == ClusterArticle.cluster_id)
        .where(ClusterArticle.article_id.in_(ids))
    ).all()
    return {
        membership.article_id: (membership, cluster)
        for membership, cluster in rows
    }


def make_review_articles(
    session: Session, articles: tuple[Article, ...]
) -> tuple[RealReviewArticle, ...]:
    seen: dict[str, int] = {}
    clusters = _cluster_map(session, articles)
    result = []
    for article in articles:
        review_id = stable_review_article_id(article)
        if review_id in seen and seen[review_id] != article.id:
            raise RealReviewError(f"review article ID collision: {review_id}")
        seen[review_id] = article.id
        membership, cluster = clusters[article.id]
        result.append(
            RealReviewArticle(
                review_id,
                article.id,
                article.language,
                str(article.source_id),
                article.source.name,
                str(article.feed_id),
                article.feed.title,
                article.title,
                article.summary,
                article.canonical_url,
                isoformat_utc(article_event_time(article)) or "",
                cluster.id,
                cluster.title,
                membership.match_type,
                float(membership.similarity_score),
            )
        )
    return tuple(result)


def build_real_review_near_misses(
    articles: tuple[Article, ...],
    *,
    fuzzy_window_hours: int,
    score_floor: float,
    per_article_limit: int,
) -> tuple[RealReviewNearMiss, ...]:
    review_ids = {
        article.id: stable_review_article_id(article) for article in articles
    }
    pairs = []
    for left in articles:
        left_cluster = _article_cluster_id(left)
        left_time = article_event_time(left)
        for right in articles:
            if left.id >= right.id or left.language != right.language:
                continue
            right_cluster = _article_cluster_id(right)
            if left_cluster == right_cluster:
                continue
            delta = abs(
                (left_time - article_event_time(right)).total_seconds() / 3600
            )
            if delta > fuzzy_window_hours:
                continue
            score = score_article_pair(left, right)
            anchors = shared_content_anchors(left, right)
            markers = compare_article_event_markers(left, right)
            actions = compare_article_actions(left, right)
            comparison = compare_article_paraphrase_evidence(
                left,
                right,
                title_score=score.title_score,
                full_text_score=score.full_text_score,
                final_score=score.final_score,
                time_delta_hours=delta,
            )
            acceptance = evaluate_paraphrase_acceptance(comparison)
            same_url = left.canonical_url == right.canonical_url
            same_hash = left.text_hash == right.text_hash
            if not (
                same_url
                or same_hash
                or score.final_score >= score_floor
                or len(anchors) >= 3
                or acceptance is not None
            ):
                continue
            pair_id = (
                "near-"
                + hashlib.sha256(
                    "\0".join(
                        sorted((review_ids[left.id], review_ids[right.id]))
                    ).encode()
                ).hexdigest()[:16]
            )
            pairs.append(
                (
                    (
                        not same_url,
                        not same_hash,
                        acceptance is None,
                        -score.final_score,
                        -len(anchors),
                        delta,
                        pair_id,
                    ),
                    RealReviewNearMiss(
                        pair_id,
                        review_ids[left.id],
                        review_ids[right.id],
                        left_cluster,
                        right_cluster,
                        score.title_score,
                        score.full_text_score,
                        score.final_score,
                        delta,
                        anchors,
                        tuple(
                            x.value
                            for x in markers.comparison.conflicting_categories
                        ),
                        tuple(
                            f"{c.family.value}:{c.input_state.value}->{c.candidate_state.value}"
                            for c in actions.conflicts
                        ),
                        comparison.shared_domains,
                        comparison.shared_events,
                        acceptance.mode.value if acceptance else None,
                    ),
                )
            )
    counts: Counter[str] = Counter()
    selected = []
    for _, pair in sorted(pairs, key=lambda item: item[0]):
        if counts[pair.left_article_id] >= per_article_limit:
            continue
        if counts[pair.right_article_id] >= per_article_limit:
            continue
        selected.append(pair)
        counts[pair.left_article_id] += 1
        counts[pair.right_article_id] += 1
    return tuple(selected)


def _article_cluster_id(article: Article) -> int:
    memberships = getattr(article, "cluster_memberships", None)
    if memberships:
        return memberships[0].cluster_id
    raise RealReviewError("articles must be loaded with cluster_memberships")


def _as_json(value: object) -> object:
    if isinstance(value, tuple):
        return [_as_json(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _as_json(item) for key, item in value.items()}
    return value


def jsonl_bytes(items: tuple[object, ...]) -> bytes:
    return "".join(
        json.dumps(_as_json(asdict(item)), ensure_ascii=False, sort_keys=True)
        + "\n"
        for item in items
    ).encode()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_snapshot_articles(path: Path) -> tuple[RealReviewArticle, ...]:
    return tuple(
        RealReviewArticle(**json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


def write_snapshot(
    session: Session,
    *,
    output_dir: Path,
    articles: tuple[Article, ...],
    selection: dict[str, object],
    near_miss_score_floor: float,
    near_misses_per_article: int,
    force: bool = False,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RealReviewManifest:
    output_dir.mkdir(parents=True, exist_ok=True)
    existing = [p for p in output_dir.iterdir()]
    if existing and not force:
        raise RealReviewError("output directory exists and is not empty")
    if force:
        for name in SNAPSHOT_FILES | {"benchmark_manifest.json"}:
            (output_dir / name).unlink(missing_ok=True)
    memberships = _cluster_map(session, articles)
    for article in articles:
        article.cluster_memberships = [memberships[article.id][0]]
    review_articles = make_review_articles(session, articles)
    settings = {
        key: get_int_setting(session, key, default)
        for key, default in SETTING_KEYS
    }
    near_misses = build_real_review_near_misses(
        articles,
        fuzzy_window_hours=settings["fuzzy_candidate_window_hours"],
        score_floor=near_miss_score_floor,
        per_article_limit=near_misses_per_article,
    )
    articles_data = jsonl_bytes(review_articles)
    near_data = jsonl_bytes(near_misses)
    (output_dir / "articles.jsonl").write_bytes(articles_data)
    (output_dir / "near_misses.jsonl").write_bytes(near_data)
    _write_labels(output_dir / "labels.tsv", review_articles)
    _write_review_html(
        output_dir / "review.html", review_articles, near_misses
    )
    snapshot_payload = json.dumps(
        {
            "selection": selection,
            "article_ids": sorted(
                a.review_article_id for a in review_articles
            ),
            "articles_sha256": sha256_bytes(articles_data),
            "clustering_settings": settings,
        },
        sort_keys=True,
    ).encode()
    times = [a.published_at for a in review_articles]
    manifest = RealReviewManifest(
        SNAPSHOT_SCHEMA_VERSION,
        "real-" + sha256_bytes(snapshot_payload)[:16],
        isoformat_utc(now()) or "",
        _code_revision(),
        selection,
        settings,
        len(review_articles),
        len({a.predicted_cluster_id for a in review_articles}),
        len({a.source_id for a in review_articles}),
        dict(sorted(Counter(a.language for a in review_articles).items())),
        min(times) if times else None,
        max(times) if times else None,
        sha256_bytes(articles_data),
        sha256_bytes(near_data),
    )
    (output_dir / "manifest.json").write_text(
        json.dumps(
            asdict(manifest), ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
        encoding="utf-8",
    )
    return manifest


def _code_revision() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception:
        return None
    return result.stdout.strip() or None


def _write_labels(path: Path, articles: tuple[RealReviewArticle, ...]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(LABEL_HEADER)
        for article in articles:
            writer.writerow(
                [
                    article.review_article_id,
                    article.published_at,
                    article.language,
                    article.source_name,
                    article.title,
                    article.predicted_cluster_id,
                    ReviewStatus.PENDING.value,
                    "",
                    "",
                ]
            )


def _write_review_html(
    path: Path,
    articles: tuple[RealReviewArticle, ...],
    near_misses: tuple[RealReviewNearMiss, ...],
) -> None:
    rows = []
    for article in articles:
        source_line = (
            "<p>"
            + html.escape(article.source_name)
            + f" · {article.published_at}</p>"
        )
        rows.append(
            f"<article><h2>{html.escape(article.title)}</h2>"
            f"<p>{html.escape(article.summary)}</p>"
            + source_line
            + f"<a href='{html.escape(article.canonical_url)}' "
            "rel='noopener noreferrer'>Open source</a>"
            f"<div class='prediction hidden'>cluster "
            f"{article.predicted_cluster_id}; "
            f"{html.escape(article.match_type)}; "
            f"{article.similarity_score:.1f}</div></article>"
        )
    grouped = defaultdict(list)
    for article in articles:
        grouped[article.predicted_cluster_id].append(article)
    groups = "".join(
        f"<section><h3>Predicted cluster {cluster_id}</h3>"
        + "".join(f"<p>{html.escape(item.title)}</p>" for item in items)
        + "</section>"
        for cluster_id, items in sorted(grouped.items())
    )
    near = "".join(
        f"<li>{html.escape(item.left_article_id)} ↔ "
        f"{html.escape(item.right_article_id)} score "
        f"{item.final_score:.1f}</li>"
        for item in near_misses
    )
    document = f"""<!doctype html><html><head><meta charset='utf-8'>
<style>.hidden{{display:none}}body{{font-family:sans-serif;max-width:980px;
margin:auto}}</style></head><body><h1>Real RSS clustering review</h1>
<label><input id='toggle' type='checkbox'> Show production predictions</label>
<section id='blind'>{"".join(rows)}</section>
<section id='predictions' class='hidden'>{groups}
<h2>Near-miss pairs</h2><ul>{near}</ul></section>
<script>
const t=document.getElementById('toggle');
t.addEventListener('change',()=>{{
document.querySelectorAll('.prediction,#predictions').forEach(
  e=>e.classList.toggle('hidden',!t.checked));
}});
</script></body></html>"""
    path.write_text(document, encoding="utf-8")


def load_and_validate_real_review_labels(
    snapshot_articles: tuple[RealReviewArticle, ...],
    labels_path: Path,
) -> tuple[RealReviewLabel, ...]:
    expected = {a.review_article_id: a for a in snapshot_articles}
    labels = []
    seen = set()
    counts = Counter()
    with labels_path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if tuple(reader.fieldnames or ()) != LABEL_HEADER:
            raise RealReviewError("labels.tsv header mismatch")
        for row in reader:
            article_id = row["article_id"]
            if article_id in seen:
                raise RealReviewError(f"duplicate article_id: {article_id}")
            seen.add(article_id)
            article = expected.get(article_id)
            if article is None:
                raise RealReviewError(f"unknown article_id: {article_id}")
            readonly = [
                article.published_at,
                article.language,
                article.source_name,
                article.title,
                str(article.predicted_cluster_id),
            ]
            if readonly != [row[k] for k in LABEL_HEADER[1:6]]:
                raise RealReviewError(
                    f"read-only columns changed: {article_id}"
                )
            status = ReviewStatus(row["review_status"])
            story_id = row["expected_story_id"].strip()
            if status is ReviewStatus.LABELED and not story_id:
                raise RealReviewError("labeled rows require expected_story_id")
            if status is not ReviewStatus.LABELED and story_id:
                raise RealReviewError(
                    "only labeled rows may set expected_story_id"
                )
            if "\t" in story_id or "\n" in story_id:
                raise RealReviewError("invalid expected_story_id")
            counts[status.value] += 1
            labels.append(
                RealReviewLabel(
                    article_id, status, story_id or None, row["notes"]
                )
            )
    missing = set(expected) - seen
    if missing:
        raise RealReviewError(f"missing article_id: {sorted(missing)[0]}")
    if counts[ReviewStatus.PENDING.value]:
        raise RealReviewError("pending labels block compilation")
    if counts[ReviewStatus.LABELED.value] < 2:
        raise RealReviewError("at least two labeled articles are required")
    print(
        "labels: "
        f"labeled={counts[ReviewStatus.LABELED.value]} "
        f"unsure={counts[ReviewStatus.UNSURE.value]} "
        f"excluded={counts[ReviewStatus.EXCLUDE.value]} "
        f"pending={counts[ReviewStatus.PENDING.value]}"
    )
    return tuple(labels)


def compile_real_benchmark(
    snapshot_dir: Path, output: Path
) -> dict[str, object]:
    manifest_path = snapshot_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    articles_path = snapshot_dir / "articles.jsonl"
    near_path = snapshot_dir / "near_misses.jsonl"
    if sha256_bytes(articles_path.read_bytes()) != manifest["articles_sha256"]:
        raise RealReviewError("articles.jsonl hash mismatch")
    if sha256_bytes(near_path.read_bytes()) != manifest["near_misses_sha256"]:
        raise RealReviewError("near_misses.jsonl hash mismatch")
    articles = load_snapshot_articles(articles_path)
    labels = load_and_validate_real_review_labels(
        articles, snapshot_dir / "labels.tsv"
    )
    by_article = {a.review_article_id: a for a in articles}
    records = []
    for label in labels:
        if label.review_status is not ReviewStatus.LABELED:
            continue
        article = by_article[label.article_id]
        records.append(
            {
                "article_id": article.review_article_id,
                "expected_story_id": label.expected_story_id,
                "scenario": "real_rss_manual",
                "language": article.language,
                "source_id": article.source_id,
                "feed_id": article.feed_id,
                "title": article.title,
                "summary": article.summary,
                "canonical_url": article.canonical_url,
                "published_at": article.published_at,
            }
        )
    data = "".join(
        json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
        for r in records
    ).encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    excluded = sum(
        1 for label in labels if label.review_status is ReviewStatus.EXCLUDE
    )
    unsure = sum(
        1 for label in labels if label.review_status is ReviewStatus.UNSURE
    )
    bench_manifest = {
        "snapshot_id": manifest["snapshot_id"],
        "snapshot_manifest_sha256": sha256_bytes(manifest_path.read_bytes()),
        "labels_sha256": sha256_bytes(
            (snapshot_dir / "labels.tsv").read_bytes()
        ),
        "benchmark_sha256": sha256_bytes(data),
        "compiled_at": isoformat_utc(datetime.now(UTC)),
        "labeled_article_count": len(records),
        "excluded_article_count": excluded,
        "unsure_article_count": unsure,
        "expected_story_count": len({r["expected_story_id"] for r in records}),
        "language_counts": dict(
            sorted(Counter(r["language"] for r in records).items())
        ),
        "source_count": len({r["source_id"] for r in records}),
        "case_scope_required": "global",
        "warning": (
            "This is a private manually labeled real-RSS benchmark. "
            "Do not commit article content without explicit review."
        ),
    }
    (snapshot_dir / "benchmark_manifest.json").write_text(
        json.dumps(
            bench_manifest, ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
        encoding="utf-8",
    )
    return bench_manifest
