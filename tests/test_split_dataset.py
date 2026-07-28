import json
from pathlib import Path

import pytest

from app.evaluation.split_dataset import (
    REQUIRED_LANGUAGES,
    REQUIRED_SCENARIOS,
    generate_splits,
    read_dataset,
    split_records,
    validate_dataset,
)

DATASET = Path("benchmarks/clustering_adversarial.jsonl")


def test_split_is_deterministic_and_matches_generated_files(
    tmp_path: Path,
) -> None:
    first_dev = tmp_path / "first-dev.jsonl"
    first_holdout = tmp_path / "first-holdout.jsonl"
    second_dev = tmp_path / "second-dev.jsonl"
    second_holdout = tmp_path / "second-holdout.jsonl"

    generate_splits(DATASET, first_dev, first_holdout)
    generate_splits(DATASET, second_dev, second_holdout)

    assert first_dev.read_bytes() == second_dev.read_bytes()
    assert first_holdout.read_bytes() == second_holdout.read_bytes()
    assert first_dev.read_bytes() == Path(
        "benchmarks/clustering_adversarial_dev.jsonl"
    ).read_bytes()
    assert first_holdout.read_bytes() == Path(
        "benchmarks/clustering_adversarial_holdout.jsonl"
    ).read_bytes()


def test_split_preserves_cases_and_complete_source_coverage() -> None:
    source = read_dataset(DATASET)
    dev, holdout = split_records(source)
    dev_cases = {record["case_id"] for record in dev}
    holdout_cases = {record["case_id"] for record in holdout}

    assert dev_cases.isdisjoint(holdout_cases)
    assert len(dev) + len(holdout) == len(source)
    assert {record["article_id"] for record in dev + holdout} == {
        record["article_id"] for record in source
    }
    for case_id in dev_cases:
        assert all(
            record in dev
            for record in source
            if record["case_id"] == case_id
        )
    for case_id in holdout_cases:
        assert all(
            record in holdout
            for record in source
            if record["case_id"] == case_id
        )


def test_each_split_has_scenario_and_language_coverage() -> None:
    dev, holdout = split_records(read_dataset(DATASET))

    for records in (dev, holdout):
        assert {record["scenario"] for record in records} >= (
            REQUIRED_SCENARIOS
        )
        assert {record["language"] for record in records} >= (
            REQUIRED_LANGUAGES
        )


def test_missing_case_id_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "missing-case.jsonl"
    path.write_text(
        json.dumps(
            {
                "article_id": "article-1",
                "expected_story_id": "story-1",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="missing or invalid case_id"):
        read_dataset(path)


@pytest.mark.parametrize("field", ["language", "scenario"])
def test_case_id_cannot_mix_languages_or_scenarios(field: str) -> None:
    records = read_dataset(DATASET)
    records[2]["case_id"] = records[0]["case_id"]
    records[2][field] = f"different-{field}"

    with pytest.raises(ValueError, match="mixes language or scenario"):
        validate_dataset(records)
