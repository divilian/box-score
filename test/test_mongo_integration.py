import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


import pytest
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, ServerSelectionTimeoutError


from mongo_service import DEFAULT_URI, start_local_mongod


ROOT = Path(__file__).resolve().parents[1]
DB_NAME = f"boxing_test_{uuid4().hex}"


@pytest.fixture(scope="session")
def server(request):
    if request.config.getoption("--no-mongo"):
        pytest.skip("MongoDB integration disabled")
    uri = DEFAULT_URI
    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        try:
            client.admin.command("ping")
        except ServerSelectionTimeoutError as exc:
            start_local_mongod(uri, client, exc)
        yield client, uri


@pytest.fixture
def database(server):
    client, _ = server
    try:
        yield client[DB_NAME]
    finally:
        client.drop_database(DB_NAME)


@pytest.fixture
def run_script(server):
    _, uri = server
    env = {**os.environ, "MONGO_URI": uri, "BOXSCORE_DB": DB_NAME}

    def run(name, *args):
        result = subprocess.run([sys.executable, ROOT / "bin" / name, *args],
                                capture_output=True, text=True, env=env, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    return run


def test_initialize_twice_preserves_boxer_and_unique_index(database, run_script, tmp_path):
    run_script("init_db.py")
    source = tmp_path / "boxer.json"
    source.write_text(json.dumps([{"name": "Test Boxer", "slug": "test-boxer"}]))
    run_script("import_boxers.py", source)
    boxer = database.boxers.find_one({"slug": "test-boxer"})
    assert boxer is not None
    run_script("init_db.py")
    assert database.boxers.find_one({"slug": "test-boxer"}) == boxer
    del boxer["_id"]
    with pytest.raises(DuplicateKeyError):
        database.boxers.insert_one(boxer)


def test_reimport_seed_files(database, run_script):
    run_script("init_db.py")
    for name in ("boxers", "fights"):
        seed = ROOT / "data" / "seed" / f"{name}.json"
        count = len(json.loads(seed.read_text()))
        assert f"{count} inserted" in run_script(f"import_{name}.py", seed)
        assert f"{count} unchanged" in run_script(f"import_{name}.py", seed)
        assert database[name].count_documents({}) == count


def test_fill_missing_field(database, run_script, tmp_path):
    run_script("init_db.py")
    source = tmp_path / "boxer.json"
    profile = {"slug": "test-boxer", "name": "Test Boxer"}
    source.write_text(json.dumps([profile]))
    run_script("import_boxers.py", source)
    original = database.boxers.find_one({"slug": "test-boxer"})
    assert original is not None
    source.write_text(json.dumps([{**profile, "stance": "southpaw"}]))
    assert "1 updated" in run_script("import_boxers.py", source, "--fill-missing")
    updated = database.boxers.find_one({"_id": original["_id"]})
    assert updated == {**original, "stance": "southpaw", "updated_at": updated["updated_at"]}
