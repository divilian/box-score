from datetime import datetime
from unittest.mock import MagicMock

import pytest

import import_boxers
import import_fights
import init_db


@pytest.fixture(autouse=True)
def mongo(monkeypatch):
    """Route every script's MongoClient to the same isolated mock database."""
    monkeypatch.delenv("BOXSCORE_DB", raising=False)
    factory = MagicMock()
    for module in (import_boxers, import_fights, init_db):
        monkeypatch.setattr(module, "MongoClient", factory)
    db = factory.return_value.__enter__.return_value["boxing"]
    db.__getitem__.side_effect = {"boxers": db.boxers, "fights": db.fights}.__getitem__
    for collection, field in [(db.boxers, "slug"), (db.fights, "key")]:
        collection.find_one.return_value = None
        collection.list_indexes.return_value = [{"key": {field: 1}, "unique": True}]
        collection.write_concern.acknowledged = True
        collection.replace_one.return_value.matched_count = 1
    db.boxers.find.return_value = [{"slug": "alpha"}, {"slug": "beta"}]
    db.fights.find.return_value = []
    return db


@pytest.fixture
def fight():
    return {
        "date": datetime(2000, 1, 2),
        "participants": [{"boxer_slug": "beta"}, {"boxer_slug": "alpha"}],
        "result": {"outcome": "win", "winner_slug": "alpha"},
    }
