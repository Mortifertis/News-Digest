from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

REQUIRED_LANGUAGES = {"en", "fr", "ru"}
REQUIRED_SCENARIOS = {
    "recurring_report",
    "reused_live_url",
    "same_entity_different_event",
    "same_event_paraphrase",
    "short_text",
    "time_boundary",
    "transitive_chain",
}
DEFAULT_SEED = 20260728


def read_dataset(path: Path) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    with path.open(encoding="utf-8") as dataset:
        for line_number, line in enumerate(dataset, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            for field in ("article_id", "expected_story_id", "case_id"):
                if not isinstance(record.get(field), str):
                    raise ValueError(
                        f"line {line_number}: missing or invalid {field}"
                    )
            if not record["case_id"].strip():
                raise ValueError(f"line {line_number}: empty case_id")
            records.append(record)
    if not records:
        raise ValueError("dataset must contain at least one article")
    return records


def validate_dataset(records: list[dict[str, object]]) -> None:
    article_ids: set[str] = set()
    case_dimensions: dict[str, tuple[object, object]] = {}
    story_cases: dict[str, str] = {}
    story_dimensions: dict[str, tuple[object, object]] = {}
    cases_by_dimension: dict[tuple[object, object], set[str]] = defaultdict(
        set
    )
    for record in records:
        article_id = str(record["article_id"])
        if article_id in article_ids:
            raise ValueError(f"duplicate article_id: {article_id}")
        article_ids.add(article_id)

        case_id = str(record["case_id"])
        language = record.get("language")
        scenario = record.get("scenario")
        dimension = (language, scenario)
        previous = case_dimensions.setdefault(case_id, dimension)
        if previous != dimension:
            raise ValueError(
                f"case_id {case_id!r} mixes language or scenario"
            )
        if language not in REQUIRED_LANGUAGES:
            raise ValueError(f"unknown language: {language!r}")
        if scenario not in REQUIRED_SCENARIOS:
            raise ValueError(f"unknown scenario: {scenario!r}")

        story_id = str(record["expected_story_id"])
        previous_case = story_cases.setdefault(story_id, case_id)
        if previous_case != case_id:
            raise ValueError(
                f"expected_story_id {story_id!r} occurs in multiple cases"
            )
        previous_story = story_dimensions.setdefault(story_id, dimension)
        if previous_story != dimension:
            raise ValueError(
                f"expected_story_id {story_id!r} mixes language or scenario"
            )
        cases_by_dimension[dimension].add(case_id)

    expected_dimensions = {
        (language, scenario)
        for language in REQUIRED_LANGUAGES
        for scenario in REQUIRED_SCENARIOS
    }
    missing = expected_dimensions - cases_by_dimension.keys()
    if missing:
        raise ValueError(f"missing language/scenario combinations: {missing}")
    sparse = {
        dimension: len(case_ids)
        for dimension, case_ids in cases_by_dimension.items()
        if dimension in expected_dimensions and len(case_ids) < 2
    }
    if sparse:
        raise ValueError(
            "each language/scenario combination needs at least two cases: "
            f"{sparse}"
        )


def _case_partitions(
    records: list[dict[str, object]], seed: int
) -> dict[str, str]:
    cases_by_dimension: dict[tuple[object, object], set[str]] = defaultdict(
        set
    )
    for record in records:
        dimension = (record["language"], record["scenario"])
        cases_by_dimension[dimension].add(str(record["case_id"]))

    partitions: dict[str, str] = {}
    for dimension in sorted(cases_by_dimension):
        language, scenario = dimension
        material = f"{seed}:{language}:{scenario}".encode()
        dimension_seed = int.from_bytes(
            hashlib.sha256(material).digest()[:8], "big"
        )
        case_ids = sorted(cases_by_dimension[dimension])
        random.Random(dimension_seed).shuffle(case_ids)
        for index, case_id in enumerate(case_ids):
            partitions[case_id] = "dev" if index % 2 == 0 else "holdout"
    return partitions


def split_records(
    records: list[dict[str, object]], seed: int = DEFAULT_SEED
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    validate_dataset(records)
    partitions = _case_partitions(records, seed)
    dev = [
        record
        for record in records
        if partitions[str(record["case_id"])] == "dev"
    ]
    holdout = [
        record
        for record in records
        if partitions[str(record["case_id"])] == "holdout"
    ]
    validate_split(records, dev, holdout)
    return dev, holdout


def _record_counter(
    records: list[dict[str, object]],
) -> Counter[str]:
    return Counter(
        json.dumps(record, ensure_ascii=False, sort_keys=True)
        for record in records
    )


def validate_split(
    source: list[dict[str, object]],
    dev: list[dict[str, object]],
    holdout: list[dict[str, object]],
) -> None:
    dev_cases = {str(record["case_id"]) for record in dev}
    holdout_cases = {str(record["case_id"]) for record in holdout}
    overlap = dev_cases & holdout_cases
    if overlap:
        raise ValueError(f"case_ids occur in both splits: {sorted(overlap)}")
    if _record_counter(source) != _record_counter(dev + holdout):
        raise ValueError("dev and holdout do not reproduce the source corpus")

    source_positions = {
        json.dumps(record, ensure_ascii=False, sort_keys=True): index
        for index, record in enumerate(source)
    }
    for name, records in (("dev", dev), ("holdout", holdout)):
        positions = [
            source_positions[
                json.dumps(record, ensure_ascii=False, sort_keys=True)
            ]
            for record in records
        ]
        if positions != sorted(positions):
            raise ValueError(f"{name} does not preserve source row order")

    for name, records in (("dev", dev), ("holdout", holdout)):
        dimensions = {
            (record["language"], record["scenario"]) for record in records
        }
        required = {
            (language, scenario)
            for language in REQUIRED_LANGUAGES
            for scenario in REQUIRED_SCENARIOS
        }
        missing = required - dimensions
        if missing:
            raise ValueError(
                f"{name} does not contain every language/scenario pair: "
                f"{sorted(missing)}"
            )

    story_parts: dict[str, set[str]] = defaultdict(set)
    for part, records in (("dev", dev), ("holdout", holdout)):
        for record in records:
            story_parts[str(record["expected_story_id"])].add(part)
    if any(len(parts) != 1 for parts in story_parts.values()):
        raise ValueError("an expected story crosses the split boundary")


def write_dataset(path: Path, records: list[dict[str, object]]) -> None:
    content = "".join(
        json.dumps(record, ensure_ascii=False) + "\n" for record in records
    )
    path.write_text(content, encoding="utf-8")


def generate_splits(
    source_path: Path,
    dev_path: Path,
    holdout_path: Path,
    seed: int = DEFAULT_SEED,
) -> None:
    records = read_dataset(source_path)
    validate_dataset(records)
    dev, holdout = split_records(records, seed)
    write_dataset(dev_path, dev)
    write_dataset(holdout_path, holdout)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Split the adversarial clustering corpus by case_id."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("benchmarks/clustering_adversarial.jsonl"),
    )
    parser.add_argument(
        "--dev",
        type=Path,
        default=Path("benchmarks/clustering_adversarial_dev.jsonl"),
    )
    parser.add_argument(
        "--holdout",
        type=Path,
        default=Path("benchmarks/clustering_adversarial_holdout.jsonl"),
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    generate_splits(args.source, args.dev, args.holdout, args.seed)


if __name__ == "__main__":
    main()
