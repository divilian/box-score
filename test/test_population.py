from subprocess import TimeoutExpired
from unittest.mock import MagicMock, patch

import pytest

from app import create_app
from mongo_service import DEFAULT_URI
from population import PopulationQueue, research_failure_code, run_population


def test_population_request_and_status(monkeypatch, tmp_path):
    queue_path = tmp_path / "jobs.sqlite3"
    monkeypatch.setenv("BOXSCORE_POPULATION_QUEUE", str(queue_path))
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    monkeypatch.setenv("MONGO_URI", DEFAULT_URI)
    incomplete = {"name": "Example Boxer", "slug": "example", "weight_classes": ["heavyweight"]}
    complete = {**incomplete, "slug": "complete", "fight_history_complete": True}
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        profiles = {profile["slug"]: profile for profile in (incomplete, complete)}
        db.boxers.find.side_effect = lambda query, _: [] if query else list(profiles.values())
        db.boxers.find_one.side_effect = lambda query: profiles.get(query["slug"])
        client = create_app().test_client()
        button = ">Research this fighter</button>"
        assert button not in client.get("/").text
        assert button not in client.get("/boxers/complete").text
        page = client.get("/boxers/example")
        assert page.text.count(button) == 1
        with client.session_transaction() as session:
            form = {"token": session["population_token"]}

        url = "/boxers/example/research-activity"
        assert f'action="{url}"' in page.text
        assert client.post(url).status_code == 403
        assert client.post("/boxers/complete/research-activity", data=form).status_code == 409
        assert client.post("/boxers/unknown/research-activity", data=form).status_code == 404
        queued = client.post(url, data=form, follow_redirects=True)
        assert "Research activity · Example Boxer" in queued.text
        assert "Research queued" in queued.text
        assert 'http-equiv="refresh"' in queued.text
        assert "Research queued" in client.get("/boxers/example").text
        assert "Research queued" in client.get("/boxers/example/population").text

        queue = PopulationQueue(queue_path, DEFAULT_URI, "boxing_test")
        assert queue.claim()["slug"] == "example"
        assert client.post(url, data=form).status_code == 303
        assert queue.claim() is None
        assert "Research in progress" in client.get(url).text
        assert "Research in progress" in client.get("/boxers/example").text

        queue.fail_interrupted()
        assert "Retry research" in client.get(url).text
        assert "The worker stopped before this run finished." in client.get("/research-activity").text
        client.post(url, data=form)
        assert queue.claim()["slug"] == "example"
        assert queue.activity()[0]["failure"] is None
        queue.finish("example", "partial")
        partial = client.get(url)
        assert "Some findings still need verification" in partial.text
        assert "Continue research" in partial.text
        assert 'http-equiv="refresh"' not in partial.text
        assert "Research partially complete" in client.get("/boxers/example").text
        client.post(url, data=form)
        assert queue.claim()["slug"] == "example"
        queue.finish("example", "finished")
        finished = client.get(url)
        assert "Research finished" in finished.text
        assert 'href="/boxers/example"' in finished.text
        assert 'http-equiv="refresh"' not in finished.text
        assert button not in client.get("/boxers/example").text


def test_worker_cannot_open_a_queue_for_a_different_database(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    PopulationQueue(path, DEFAULT_URI, "boxing_test")
    with pytest.raises(ValueError, match="different MongoDB target"):
        PopulationQueue(path, DEFAULT_URI, "boxing")


def test_research_activity_shows_stopped_active_and_recent_jobs(monkeypatch, tmp_path):
    queue_path = tmp_path / "jobs.sqlite3"
    monkeypatch.setenv("BOXSCORE_POPULATION_QUEUE", str(queue_path))
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    monkeypatch.setenv("MONGO_URI", DEFAULT_URI)
    queue = PopulationQueue(queue_path, DEFAULT_URI, "boxing_test")
    for slug, status in (("failed", "failed"), ("previous", "failed"), ("partial", "partial"),
                         ("recent", "finished"), ("old", "finished"), ("legacy", "finished")):
        queue.enqueue(slug, f"{slug.title()} Fighter")
        failure = research_failure_code(TimeoutExpired("private command arguments", 3600)) if slug == "failed" else None
        queue.finish(slug, status, failure)
    with queue.connect() as db:
        db.execute("""
            UPDATE population_activity SET finished_at = unixepoch('now', '-8 days')
            WHERE job_id = (SELECT id FROM population_jobs WHERE slug = 'old')
        """)
        db.execute("""
            DELETE FROM population_activity
            WHERE job_id = (SELECT id FROM population_jobs WHERE slug = 'legacy')
        """)
    queue.enqueue("running", "Running Fighter")
    assert queue.claim()["slug"] == "running"
    progress_file = tmp_path / "progress.json"
    queue.track_progress("running", progress_file)
    queue.enqueue("queued", "Queued Fighter")

    with patch("app.MongoClient"):
        client = create_app().test_client()
        assert 'href="/research-activity">Research activity</a>' in client.get("/").text
        page = client.get("/research-activity")
        assert page.headers["Cache-Control"] == "no-store"
        assert 'http-equiv="refresh" content="10"' in page.text
        assert "Preparing research" in page.text
        assert "value=" not in page.text

        progress_file.write_text('{"step": "odds", "checked": 8, "total": 52}')
        page = client.get("/research-activity").text

    assert (page.index("Needs attention") < page.index("Failed Fighter")
            < page.index("Partial Fighter") < page.index("In progress")
            < page.index("Running Fighter") < page.index("Queued Fighter")
            < page.index("Recently finished") < page.index("Recent Fighter"))
    assert 'href="/boxers/failed/research-activity"' in page
    assert "The research run exceeded the one-hour time limit." in page
    assert "No error was recorded for this run." in page
    assert "private command arguments" not in page
    assert "8 of 52 bouts checked" in page
    assert 'value="8" max="52"' in page
    assert 'href="/boxers/recent">Recent Fighter</a>' in page
    assert "Old Fighter" not in page
    assert "Legacy Fighter" not in page


def test_population_runner_requires_verified_history(tmp_path):
    db = MagicMock(name="db")
    db.name = "boxing_test"
    db.boxers.find_one.side_effect = [{}, {}, {}, {"fight_history_complete": True}]
    uri = "mongodb://localhost:27017/"
    progress_file = tmp_path / "progress.json"
    with patch("population.subprocess.run") as run:
        assert not run_population("example", db, uri, tmp_path, "codex", progress_file)
        assert run_population("example", db, uri, tmp_path, "codex", progress_file)
    args, kwargs = run.call_args
    assert args[0][:4] == ["codex", "-a", "never", "exec"]
    assert "--no-subagents" in args[0]
    assert "$populate" in args[0][-1]
    assert str(progress_file) in args[0][-1]
    assert kwargs["env"]["MONGO_URI"] == uri
    assert kwargs["env"]["BOXSCORE_DB"] == "boxing_test"
