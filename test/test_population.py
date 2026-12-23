from unittest.mock import MagicMock, patch

import pytest

from app import create_app
from mongo_service import DEFAULT_URI
from population import PopulationQueue, run_population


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
        client.post(url, data=form)
        assert queue.claim()["slug"] == "example"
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


def test_population_runner_requires_verified_history(tmp_path):
    db = MagicMock(name="db")
    db.name = "boxing_test"
    db.boxers.find_one.side_effect = [{}, {}, {}, {"fight_history_complete": True}]
    uri = "mongodb://localhost:27017/"
    with patch("population.subprocess.run") as run:
        assert not run_population("example", db, uri, tmp_path, "codex")
        assert run_population("example", db, uri, tmp_path, "codex")
    args, kwargs = run.call_args
    assert args[0][:4] == ["codex", "-a", "never", "exec"]
    assert "--no-subagents" in args[0]
    assert "$populate" in args[0][-1]
    assert kwargs["env"]["MONGO_URI"] == uri
    assert kwargs["env"]["BOXSCORE_DB"] == "boxing_test"
