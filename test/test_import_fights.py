from datetime import datetime

import pytest

import import_fights as fights


BASE = "2000-01-02-alpha-beta"


def batch(mongo, records, *, dry=False, fill=False):
    return fights.import_records(mongo.fights, mongo.boxers, records, dry, fill)


@pytest.mark.parametrize("changes,reason", [
    ({"_id": "x"}, "managed"), ({"date": datetime(2000, 1, 1, 12)}, "midnight"),
    ({"participants": []}, "exactly two"),
    ({"participants": [{"boxer_slug": "a"}] * 2}, "distinct"),
    ({"result": {"outcome": "win"}}, "winner_slug"),
    ({"result": {"outcome": "win", "winner_slug": "other"}}, "winner_slug"),
    ({"result": {"outcome": "draw", "winner_slug": "alpha"}}, "omitted"),
    ({"result": {"outcome": "no_contest", "winner_slug": "beta"}}, "omitted"),
    ({"result": {"outcome": "unknown"}}, "outcome"),
    ({"videos": [{"youtube_id": "id", "type": "wrong"}]}, "type"),
    ({"scheduled_rounds": -1}, "scheduled_rounds"),
])
def test_invalid_fight(mongo, fight, changes, reason, capsys):
    assert batch(mongo, [{**fight, **changes}, fight]) == 1
    assert reason in capsys.readouterr().out
    mongo.fights.insert_one.assert_called_once()


@pytest.mark.parametrize("outcome", ["draw", "no_contest"])
def test_winnerless_outcomes(fight, outcome):
    document, slugs, key = fights.prepare_fight({**fight, "result": {"outcome": outcome}})
    assert slugs == ("alpha", "beta")
    assert key == document["key"] == BASE


def test_missing_boxer(mongo, fight, capsys):
    mongo.boxers.find.return_value = [{"slug": "alpha"}]
    assert batch(mongo, [fight]) == 1
    mongo.boxers.find.assert_called_once_with({"slug": {"$in": ["alpha", "beta"]}}, {"slug": 1})
    assert "unknown boxer slug(s): beta" in capsys.readouterr().out
    mongo.fights.insert_one.assert_not_called()


@pytest.mark.parametrize("suffix,valid", [
    ("-2", True), ("-10", True), ("-1", False), ("-02", False), ("-2x", False),
])
def test_explicit_repeat_bout_key(mongo, fight, suffix, valid):
    assert batch(mongo, [{**fight, "key": BASE + suffix}]) == (0 if valid else 1)
    assert mongo.fights.insert_one.call_count == int(valid)


@pytest.mark.parametrize("explicit,other,ok", [
    (False, BASE + "-2", False), (True, BASE + "-2", True), (True, "legacy", False),
])
def test_existing_same_day_bout(mongo, fight, explicit, other, ok):
    mongo.fights.find.return_value = [{"key": other}]
    if explicit:
        fight["key"] = BASE
    assert batch(mongo, [fight]) == (0 if ok else 1)
    mongo.fights.find.assert_called_once_with({
        "key": {"$ne": BASE}, "date": fight["date"],
        "participants.boxer_slug": {"$all": ["alpha", "beta"]},
    }, {"key": 1})
    assert mongo.fights.insert_one.call_count == int(ok)


def test_duplicate_and_ambiguous_batch_keys(mongo, fight, capsys):
    assert batch(mongo, [fight, fight]) == 1
    mongo.fights.insert_one.assert_not_called()
    assert "2 rejected" in capsys.readouterr().out
    assert batch(mongo, [fight, {**fight, "key": BASE + "-2"}]) == 1
    assert "require explicit keys" in capsys.readouterr().out
    assert mongo.fights.insert_one.call_args.args[0]["key"] == BASE + "-2"


def test_reimport_and_fill_by_participant_slug(mongo, fight):
    assert batch(mongo, [fight]) == 0
    stored, = mongo.fights.insert_one.call_args.args
    mongo.fights.find_one.return_value = stored
    fight["participants"] = list(reversed(fight["participants"]))
    assert batch(mongo, [fight], fill=True) == 0
    fight["participants"][0] = {"boxer_slug": "alpha", "name_at_fight": "A"}
    assert batch(mongo, [fight]) == 0
    assert batch(mongo, [fight], dry=True, fill=True) == 0
    mongo.fights.replace_one.assert_not_called()
    assert batch(mongo, [fight], fill=True) == 0
    query, updated = mongo.fights.replace_one.call_args.args
    assert query == {"_id": stored["_id"], "$expr": {"$eq": ["$$ROOT", {"$literal": stored}]}}
    assert updated["participants"] == [{"boxer_slug": "beta"}, fight["participants"][0]]
    assert updated["created_at"] == stored["created_at"]
    mongo.fights.replace_one.return_value.matched_count = 0
    assert batch(mongo, [fight], fill=True) == 1


def test_conflicting_result(mongo, fight, capsys):
    assert batch(mongo, [fight]) == 0
    mongo.fights.find_one.return_value = mongo.fights.insert_one.call_args.args[0]
    assert batch(mongo, [{**fight, "result": {"outcome": "draw"}}], fill=True) == 1
    assert "result.outcome conflicts" in capsys.readouterr().out
    mongo.fights.replace_one.assert_not_called()
