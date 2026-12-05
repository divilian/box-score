from datetime import datetime

from bson import ObjectId
import pytest

import import_boxers as boxers


PROFILE = {"slug": "alpha", "name": "Alpha"}


def test_insert_and_repeat(mongo):
    collection = mongo.boxers
    assert boxers.import_boxer(collection, PROFILE, False, False)[0] == "inserted"
    collection.find_one.assert_called_once_with({"slug": "alpha"})
    stored, = collection.insert_one.call_args.args
    assert stored.items() >= PROFILE.items()
    assert stored["published"] is stored["fight_history_complete"] is False
    assert isinstance(stored["_id"], ObjectId)
    assert stored["created_at"] == stored["updated_at"]
    assert stored["created_at"].microsecond % 1000 == 0
    collection.find_one.return_value = stored
    assert boxers.import_boxer(collection, PROFILE, False, False)[0] == "unchanged"
    collection.insert_one.assert_called_once()
    collection.replace_one.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("name", " "), ("published", 1), ("nicknames", [3]),
    ("height_inches", True), ("reported_career_record", {"wins": -1}),
    ("portrait", {}), ("birth_date", "2000-01-01"),
    ("death_date", datetime(2000, 1, 1, 12)),
])
def test_invalid_profile(mongo, field, value):
    with pytest.raises(ValueError, match=field):
        boxers.import_boxer(mongo.boxers, {**PROFILE, field: value}, False, False)
    mongo.boxers.insert_one.assert_not_called()


@pytest.mark.parametrize("fill,dry,status", [
    (False, False, "unchanged"), (True, True, "updated"), (True, False, "updated"),
])
def test_fill_missing_preserves_stored_values(mongo, fill, dry, status):
    collection = mongo.boxers
    boxers.import_boxer(collection, {**PROFILE, "portrait": {"url": "photo"}}, False, False)
    stored, = collection.insert_one.call_args.args
    collection.find_one.return_value = stored
    incoming = {**PROFILE, "portrait": {"credit": "Photographer"}}
    actual, detail = boxers.import_boxer(collection, incoming, dry, fill)
    assert actual == status
    assert "portrait.credit" in detail
    if fill and not dry:
        query, updated = collection.replace_one.call_args.args
        assert query == {"_id": stored["_id"], "$expr": {"$eq": ["$$ROOT", {"$literal": stored}]}}
        assert updated == {**stored, "portrait": {"url": "photo", "credit": "Photographer"},
                           "updated_at": updated["updated_at"]}
    else:
        collection.replace_one.assert_not_called()


def test_conflicts_and_concurrent_edit(mongo):
    collection = mongo.boxers
    boxers.import_boxer(collection, PROFILE, False, False)
    collection.find_one.return_value = collection.insert_one.call_args.args[0]
    with pytest.raises(ValueError, match="name conflicts"):
        boxers.import_boxer(collection, {**PROFILE, "name": "Other"}, False, True)
    collection.replace_one.assert_not_called()
    collection.replace_one.return_value.matched_count = 0
    with pytest.raises(ValueError, match="changed during import"):
        boxers.import_boxer(collection, {**PROFILE, "stance": "southpaw"}, False, True)


@pytest.mark.parametrize("invalid", [None, {}, {"slug": " "}, {"slug": 7},
                                     *[{**PROFILE, key: "x"} for key in
                                       ("key", "_id", "created_at", "updated_at")]])
def test_batch_continues_after_bad_row(mongo, invalid, capsys):
    good = {"slug": "beta", "name": "Beta"}
    assert boxers.import_records(mongo.boxers, [invalid, good], False, False) == 1
    assert mongo.boxers.insert_one.call_args.args[0]["slug"] == "beta"
    assert "1 inserted, 0 updated, 0 unchanged, 1 rejected" in capsys.readouterr().out


def test_duplicate_slugs_reject_both(mongo, capsys):
    assert boxers.import_records(mongo.boxers, [PROFILE, PROFILE], False, False) == 1
    assert "2 rejected" in capsys.readouterr().out
    mongo.boxers.insert_one.assert_not_called()
