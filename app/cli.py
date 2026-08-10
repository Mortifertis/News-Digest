import argparse
import json
import time
from itertools import combinations
from pathlib import Path

from rapidfuzz import fuzz
from sqlalchemy import select

from app.db.models import FeedSubscription, FetchRun
from app.db.session import SessionLocal
from app.evaluation.quality_gate import (
    QualityGateProfileName,
    check_clustering_quality,
    get_quality_profile,
)
from app.evaluation.real_data_review import (
    DEFAULT_LATEST_ARTICLES,
    DEFAULT_MAX_ARTICLES,
    SNAPSHOT_FILES,
    RealReviewError,
    compile_real_benchmark,
    parse_cli_datetime,
    select_real_review_articles,
    write_snapshot,
)
from app.evaluation.runner import (
    EvaluationCaseScope,
    format_report,
    format_threshold_sweep,
    run_evaluation,
    run_threshold_sweep,
)
from app.services.cluster_service import cluster_articles
from app.services.demo_loader import load_demo_articles, reset_article_data
from app.services.normalizer import normalize_article_fields
from app.services.rss_fetcher import (
    FeedFetchStats,
    fetch_enabled_feeds,
    test_feed_by_id,
)
from app.services.seed_sources import seed, seed_all_candidates
from app.services.settings_service import (
    get_bool_setting,
    get_int_setting,
    set_setting,
)
from app.services.source_candidates import (
    cleanup_placeholder_sources,
    discover_feed_urls,
    probe_feed_urls,
    report_placeholder_sources,
    save_discovered_feed_url,
    seed_verified_feeds,
)
from app.services.stats_service import collect_stats

ALLOWED_INTERVALS = {0, 60, 180, 360, 720, 1440}


def parse_threshold_sweep(value: str) -> list[int]:
    if not value:
        raise argparse.ArgumentTypeError("--threshold-sweep cannot be empty")
    parts = value.split(",")
    if any(not part or part != part.strip() for part in parts):
        raise argparse.ArgumentTypeError(
            "--threshold-sweep cannot contain empty or whitespace values"
        )
    try:
        thresholds = [int(part) for part in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "--threshold-sweep must contain integers"
        ) from exc
    invalid = [item for item in thresholds if not 60 <= item <= 95]
    if invalid:
        raise argparse.ArgumentTypeError(
            "--threshold-sweep values must be between 60 and 95"
        )
    return list(dict.fromkeys(thresholds))


def write_json(path: Path, value: object, *, json_lines: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if json_lines:
        content = "".join(
            json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
            for item in value
        )
    else:
        content = (
            json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
            + "\n"
        )
    path.write_text(content, encoding="utf-8")


def print_fetch_result(result: FeedFetchStats) -> None:
    print("-" * 72)
    print(f"Source: {result.source_name}")
    print(f"Feed: {result.feed_title}")
    print(f"URL: {result.feed_url}")
    print(f"HTTP status: {result.http_status or 'n/a'}")
    print(f"Parsed entries: {result.entries_count}")
    print(f"New articles saved: {result.new_articles_count}")
    print(f"Skipped existing articles: {result.skipped_articles_count}")
    print(f"Status: {result.status}")
    if result.error:
        print(f"Error: {result.error}")


def print_run_summary(run: FetchRun) -> None:
    print(f"Fetch run #{run.id} finished: {run.status}")
    print(f"Enabled feeds: {run.total_feeds}")
    print(f"Successful: {run.successful_feeds}")
    print(f"Failed: {run.failed_feeds}")
    print(f"New articles: {run.total_new_articles}")
    print(f"Skipped existing: {run.total_skipped_articles}")
    print(f"Total entries parsed: {run.total_entries}")
    if run.status == "no_enabled_feeds":
        print("\nNo enabled feeds. Enable feeds on /sources or with:")
        print('python -m app.cli enable-feed "<feed title>"')
    failed = [item for item in run.feed_results if item.status == "failed"]
    if failed:
        print("\nFailed feeds:")
        for item in failed:
            print(f"- {item.feed_title}: {item.error}")


def print_stats(stats: dict) -> None:
    print(f"Total sources: {stats['total_sources']}")
    print(f"Total feeds: {stats['total_feeds']}")
    print(f"Enabled feeds: {stats['enabled_feeds']}")
    print(f"Successful feeds: {stats['successful_feeds']}")
    print(f"Failed feeds: {stats['failed_feeds']}")
    print(f"Total articles: {stats['total_articles']}")
    print(f"Total clusters: {stats['total_clusters']}")


def _feed_by_title(session, title: str) -> FeedSubscription:
    feed = session.scalar(
        select(FeedSubscription).where(FeedSubscription.title == title)
    )
    if feed is None:
        raise SystemExit(f"Feed not found: {title}")
    return feed


def run_fetch(mode: str = "cli") -> int:
    with SessionLocal() as session:
        run = fetch_enabled_feeds(session, mode=mode)
        print_run_summary(run)
        return run.total_new_articles


def run_cluster() -> int:
    with SessionLocal() as session:
        return cluster_articles(session)


def run_stats() -> None:
    with SessionLocal() as session:
        print_stats(collect_stats(session))


def auto_cluster_after_fetch_enabled() -> bool:
    with SessionLocal() as session:
        return get_bool_setting(
            session, "auto_cluster_after_fetch", True
        )


def run_refetch() -> None:
    auto_cluster = auto_cluster_after_fetch_enabled()
    new_articles = run_fetch()
    if not auto_cluster or new_articles == 0:
        print(f"Clustered {run_cluster()} articles.")
    run_stats()


def run_demo_scores() -> None:
    fixture_path = Path("fixtures/demo_articles.json")
    articles = json.loads(fixture_path.read_text())
    by_language: dict[str, list[tuple[str, str]]] = {}
    for item in articles:
        fields = normalize_article_fields(
            item["title"], item["summary"], item["url"]
        )
        text = (
            f"{fields['normalized_title']} {fields['normalized_summary']}"
        ).strip()
        by_language.setdefault(item["language"], []).append(
            (item["external_id"], text)
        )
    for language, language_articles in sorted(by_language.items()):
        print(f"Language: {language}")
        for left, right in combinations(language_articles, 2):
            score = fuzz.token_set_ratio(left[1], right[1])
            print(f"  {left[0]} <> {right[0]}: {score:.1f}")


def set_fetch_interval(value: int) -> None:
    if value not in ALLOWED_INTERVALS:
        raise SystemExit(
            "Invalid interval. Allowed: 0, 60, 180, 360, 720, 1440"
        )
    with SessionLocal() as session:
        set_setting(session, "fetch_interval_minutes", str(value))
        session.commit()
    print(f"fetch_interval_minutes set to {value}")


def get_fetch_interval() -> int:
    with SessionLocal() as session:
        return get_int_setting(session, "fetch_interval_minutes", 0)


def run_scheduler() -> None:
    interval = get_fetch_interval()
    if interval == 0:
        print("Scheduler disabled: manual only")
        return
    print(f"Scheduler enabled: every {interval} minutes")
    try:
        while True:
            try:
                run_fetch(mode="scheduled")
                count = run_cluster()
                print(f"Clustered {count} articles.")
            except Exception as exc:
                print(f"Scheduler iteration failed: {exc}")
            time.sleep(interval * 60)
    except KeyboardInterrupt:
        print("Scheduler stopped.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="morti-news-digest")
    parser.add_argument("command")
    parser.add_argument("value", nargs="?")
    parser.add_argument("--feed-id", type=int)
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--dataset",
        type=Path,
        help="Path to a clustering benchmark in JSON Lines format.",
    )
    parser.add_argument(
        "--threshold-sweep",
        type=parse_threshold_sweep,
        help="Comma-separated fuzzy thresholds to evaluate independently.",
    )
    parser.add_argument(
        "--case-scope",
        choices=[scope.value for scope in EvaluationCaseScope],
        default=EvaluationCaseScope.AUTO.value,
        help="Evaluate all records globally or isolate each case_id.",
    )
    parser.add_argument("--trace-output", type=Path)
    parser.add_argument("--json-output", type=Path)
    parser.add_argument(
        "--quality-profile",
        choices=[profile.value for profile in QualityGateProfileName],
    )
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--latest-articles", type=int)
    parser.add_argument("--created-from")
    parser.add_argument("--created-to")
    parser.add_argument("--fetch-run-id", type=int)
    parser.add_argument("--languages", default="en,fr,ru")
    parser.add_argument(
        "--max-articles", type=int, default=DEFAULT_MAX_ARTICLES
    )
    parser.add_argument("--near-misses-per-article", type=int, default=3)
    parser.add_argument("--near-miss-score-floor", type=float, default=40.0)
    parser.add_argument("--snapshot-dir", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--no-reset",
        action="store_true",
        help="Do not reset article/cluster data before load-demo.",
    )
    args = parser.parse_args()
    if args.command == "fetch":
        run_fetch()
    elif args.command == "cluster":
        count = run_cluster()
        print(f"Clustered {count} articles.")
    elif args.command == "stats":
        run_stats()
    elif args.command in {"reset-data", "clear-articles"}:
        with SessionLocal() as session:
            reset_article_data(session)
        print("Deleted articles, story_clusters, and cluster_articles.")
    elif args.command == "refetch":
        run_refetch()
    elif args.command == "load-demo":
        with SessionLocal() as session:
            count = load_demo_articles(session, reset=not args.no_reset)
        print(f"Loaded {count} demo articles.")
        run_stats()
    elif args.command == "demo-scores":
        run_demo_scores()
    elif args.command == "check-clustering-quality":
        if args.dataset is None:
            parser.error("check-clustering-quality requires --dataset")
        if args.quality_profile is None:
            parser.error("check-clustering-quality requires --quality-profile")
        result = run_evaluation(args.dataset, case_scope=args.case_scope)
        print(format_report(result))
        report = dict(result)
        report.pop("decision_traces", None)
        profile = get_quality_profile(args.quality_profile)
        gate = check_clustering_quality(report, profile)
        if gate.passed:
            print(f"Quality gate passed: {gate.profile}")
        else:
            print(f"Quality gate failed: {gate.profile}")
            for violation in gate.violations:
                print(
                    f"- {violation.metric_path}: expected "
                    f"{violation.comparator} {violation.expected}, "
                    f"actual {violation.actual}"
                )
        if args.json_output is not None:
            write_json(
                args.json_output,
                {
                    "dataset": str(args.dataset),
                    "quality_gate": gate.to_dict(),
                    "report": report,
                },
            )
            print(f"JSON report written to {args.json_output}")
        if not gate.passed:
            raise SystemExit(1)
    elif args.command == "evaluate-clustering":
        if args.dataset is None:
            parser.error("evaluate-clustering requires --dataset")
        if args.threshold_sweep:
            if args.trace_output is not None:
                parser.error(
                    "--trace-output cannot be used with --threshold-sweep"
                )
            sweep = run_threshold_sweep(
                args.dataset,
                args.threshold_sweep,
                case_scope=args.case_scope,
            )
            print(format_threshold_sweep(sweep))
            if args.json_output is not None:
                compact = []
                excluded = {
                    "decision_traces",
                    "error_clusters",
                    "split_stories",
                }
                for result in sweep:
                    compact.append(
                        {
                            key: value
                            for key, value in result.items()
                            if key not in excluded
                        }
                    )
                write_json(
                    args.json_output,
                    {
                        "dataset": str(args.dataset),
                        "threshold_sweep": compact,
                    },
                )
                print(f"JSON report written to {args.json_output}")
        else:
            result = run_evaluation(args.dataset, case_scope=args.case_scope)
            print(format_report(result))
            traces = result.pop("decision_traces", [])
            if args.trace_output is not None:
                write_json(args.trace_output, traces, json_lines=True)
                print(
                    f"Decision traces: {len(traces)} written to "
                    f"{args.trace_output}"
                )
            if args.json_output is not None:
                report = {"dataset": str(args.dataset)}
                report.update(result)
                report.pop("error_clusters", None)
                write_json(args.json_output, report)
                print(f"JSON report written to {args.json_output}")

    elif args.command == "export-real-clustering-review":
        if args.output_dir is None:
            parser.error("export-real-clustering-review requires --output-dir")
        languages = tuple(
            item.strip() for item in args.languages.split(",") if item.strip()
        )
        latest = args.latest_articles
        if (
            latest is None
            and args.created_from is None
            and args.fetch_run_id is None
        ):
            latest = DEFAULT_LATEST_ARTICLES
        selection = {
            "latest_articles": latest,
            "created_from": args.created_from,
            "created_to": args.created_to,
            "fetch_run_id": args.fetch_run_id,
            "languages": list(languages),
            "max_articles": args.max_articles,
            "near_misses_per_article": args.near_misses_per_article,
            "near_miss_score_floor": args.near_miss_score_floor,
        }
        try:
            with SessionLocal() as session:
                articles = select_real_review_articles(
                    session,
                    latest_articles=latest,
                    created_from=parse_cli_datetime(args.created_from),
                    created_to=parse_cli_datetime(args.created_to),
                    fetch_run_id=args.fetch_run_id,
                    languages=languages,
                    max_articles=args.max_articles,
                )
                manifest = write_snapshot(
                    session,
                    output_dir=args.output_dir,
                    articles=articles,
                    selection=selection,
                    near_miss_score_floor=args.near_miss_score_floor,
                    near_misses_per_article=args.near_misses_per_article,
                    force=args.force,
                )
        except RealReviewError as exc:
            raise SystemExit(str(exc)) from exc
        print("Real clustering review snapshot written:")
        for name in sorted(SNAPSHOT_FILES):
            print((args.output_dir / name).resolve())
        print(
            f"articles={manifest.article_count} "
            f"clusters={manifest.cluster_count} "
            f"sources={manifest.source_count} "
            f"languages={manifest.language_counts}"
        )
    elif args.command == "compile-real-clustering-benchmark":
        if args.snapshot_dir is None:
            parser.error(
                "compile-real-clustering-benchmark requires --snapshot-dir"
            )
        if args.output is None:
            parser.error("compile-real-clustering-benchmark requires --output")
        try:
            manifest = compile_real_benchmark(args.snapshot_dir, args.output)
        except RealReviewError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Benchmark written to {args.output.resolve()}")
        print((args.snapshot_dir / "benchmark_manifest.json").resolve())
        print(
            f"labeled={manifest['labeled_article_count']} "
            f"stories={manifest['expected_story_count']}"
        )
    elif args.command == "seed-all-candidates":
        with SessionLocal() as session:
            count = seed_all_candidates(session)
        print(f"Seeded all candidate feeds ({count} new).")
    elif args.command == "seed-verified-feeds":
        with SessionLocal() as session:
            results = seed_verified_feeds(session)
        failed = [result for result in results if not result.is_success]
        print(f"checked: {len(results)}")
        print(f"seeded: {len(results) - len(failed)}")
        print(f"failed: {len(failed)}")
        if failed:
            print("failed list:")
            for result in failed:
                print(f"- {result.candidate.feed_title}: {result.error}")
    elif args.command == "report-placeholder-sources":
        with SessionLocal() as session:
            summary = report_placeholder_sources(session)
        print("feeds with empty feed_url:")
        for title in summary["empty_feed_titles"]:
            print(f"- {title}")
        print("sources with example.com homepage:")
        for name in summary["example_source_names"]:
            print(f"- {name}")
        print("feed titles with rss_url_status api_or_licensed_only:")
        for title in summary["api_or_licensed_only_titles"]:
            print(f"- {title}")
        print(
            "total non-operational feeds: "
            f"{summary['total_non_operational_feeds']}"
        )
    elif args.command == "cleanup-placeholder-sources":
        with SessionLocal() as session:
            summary = cleanup_placeholder_sources(session, force=args.force)
        print(f"feeds_deleted: {summary['feeds_deleted']}")
        print(f"sources_deleted: {summary['sources_deleted']}")
        print(
            "skipped_due_to_existing_articles: "
            f"{summary['skipped_due_to_existing_articles']}"
        )
    elif args.command == "seed-accessible-sources":
        with SessionLocal() as session:
            count = seed(session)
        print(f"Seeded accessible source defaults ({count} new).")
    elif args.command == "discover-feed-url":
        urls = discover_feed_urls(args.value or "")
        for url in urls:
            print(url)
        if args.feed_id and urls:
            with SessionLocal() as session:
                save_discovered_feed_url(session, args.feed_id, urls[0])
            print(f"Saved first discovered URL to feed {args.feed_id}.")
    elif args.command == "probe-feed-urls":
        with SessionLocal() as session:
            summary = probe_feed_urls(session)
        print(f"checked: {summary['checked']}")
        print(f"success: {summary['success']}")
        print(f"failed: {summary['failed']}")
        print(f"needs URL: {summary['needs_url']}")
        print(f"api/licensed only: {summary['api_or_licensed_only']}")
    elif args.command == "enable-feed":
        with SessionLocal() as session:
            feed = _feed_by_title(session, args.value or "")
            feed.is_enabled = True
            session.commit()
        print(f"Enabled feed: {args.value}")
    elif args.command == "disable-feed":
        with SessionLocal() as session:
            feed = _feed_by_title(session, args.value or "")
            feed.is_enabled = False
            session.commit()
        print(f"Disabled feed: {args.value}")
    elif args.command == "test-feed":
        with SessionLocal() as session:
            feed = _feed_by_title(session, args.value or "")
            print_fetch_result(test_feed_by_id(session, feed.id))
    elif args.command == "set-fetch-interval":
        set_fetch_interval(int(args.value or ""))
    elif args.command == "scheduler":
        run_scheduler()
    else:
        raise SystemExit(f"Unknown command: {args.command}")


if __name__ == "__main__":
    main()
