import sys

from app import cli


def test_cluster_command_runs_clustering_once(monkeypatch, capsys) -> None:
    calls = 0

    def fake_run_cluster() -> int:
        nonlocal calls
        calls += 1
        return 7

    monkeypatch.setattr(cli, "run_cluster", fake_run_cluster)
    monkeypatch.setattr(sys, "argv", ["morti-news-digest", "cluster"])

    cli.main()

    assert calls == 1
    assert capsys.readouterr().out == "Clustered 7 articles.\n"
