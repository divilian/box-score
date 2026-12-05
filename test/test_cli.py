import json
import sys
from pathlib import Path

import pytest
from pymongo.errors import ConnectionFailure, DuplicateKeyError, WriteError

import import_boxers
import import_fights


@pytest.fixture(params=[(import_boxers, "boxers", "slug"), (import_fights, "fights", "key")],
                ids=["boxers", "fights"])
def cli(request, mongo, tmp_path, monkeypatch):
    module, name, field = request.param
    filename = tmp_path / "input.json"
    monkeypatch.setattr(sys, "argv", [module.__name__, str(filename)])
    return module, getattr(mongo, name), field, filename


@pytest.mark.parametrize("payload", [None, "{", "{}", '[{"x":{"y":1,"y":2}}]',
                                     '[{"_id":{"$oid":"invalid"}}]'])
def test_invalid_file_exits_before_connecting(cli, payload, capsys):
    module, _, _, filename = cli
    if payload is not None:
        filename.write_text(payload)
    assert module.main() == 2
    assert "Cannot read" in capsys.readouterr().err
    module.MongoClient.assert_not_called()


@pytest.mark.parametrize("index", [
    {}, {"unique": False}, {"unique": True, "sparse": True},
    {"unique": True, "partialFilterExpression": {}}, {"unique": True, "key": {"other": 1}},
    {"unique": True, "key": {"slug": 1, "key": 1}},
])
def test_missing_or_unsuitable_index(cli, index, capsys):
    module, collection, field, filename = cli
    filename.write_text("[]")
    collection.list_indexes.return_value = [{"key": {field: 1}, **index}]
    assert module.main() == 2
    assert "missing unique" in capsys.readouterr().err


def test_unacknowledged_writes_and_database_failure(cli, capsys):
    module, collection, _, filename = cli
    filename.write_text("[]")
    collection.write_concern.acknowledged = False
    assert module.main() == 2
    assert "acknowledge writes" in capsys.readouterr().err
    module.MongoClient.side_effect = ConnectionFailure("offline")
    assert module.main() == 2
    assert "ConnectionFailure" in capsys.readouterr().err


def test_seed_file_dry_run(cli, mongo, monkeypatch, capsys):
    module, collection, _, _ = cli
    name = module.__name__.removeprefix("import_")
    seed = Path(__file__).resolve().parents[1] / "data" / "seed"
    profiles = json.loads((seed / "boxers.json").read_text())
    mongo.boxers.find.return_value = [{"slug": profile["slug"]} for profile in profiles]
    filename = seed / f"{name}.json"
    count = len(json.loads(filename.read_text()))
    monkeypatch.setattr(sys, "argv", [module.__name__, str(filename), "--dry-run", "--fill-missing"])
    monkeypatch.setenv("MONGO_URI", "mongodb://unit.invalid")
    assert module.main() == 0
    module.MongoClient.assert_called_once_with("mongodb://unit.invalid", serverSelectionTimeoutMS=5000)
    assert f"Dry run: {count} inserted, 0 updated, 0 unchanged, 0 rejected" in capsys.readouterr().out
    collection.insert_one.assert_not_called()
    collection.replace_one.assert_not_called()


@pytest.mark.parametrize("error", [DuplicateKeyError("duplicate"), WriteError("invalid")])
def test_write_error_is_a_row_rejection(cli, fight, error, capsys):
    from bson import json_util

    module, collection, _, filename = cli
    row = fight if module is import_fights else {"slug": "alpha", "name": "Alpha"}
    filename.write_text(json_util.dumps([row]))
    collection.insert_one.side_effect = error
    assert module.main() == 1
    assert "1 rejected" in capsys.readouterr().out
