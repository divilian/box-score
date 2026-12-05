import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote_plus

import pytest
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, ServerSelectionTimeoutError


ROOT = Path(__file__).resolve().parents[1]
DB_NAME = "boxing_test"


@pytest.fixture(scope="session")
def server(request):
    if request.config.getoption("--no-mongo"):
        pytest.skip("MongoDB integration disabled")
    executable = shutil.which("mongod")
    if not executable:
        pytest.fail("Install mongod or run pytest --no-mongo")
    with tempfile.TemporaryDirectory(prefix="boxscore-", dir="/tmp") as directory:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        # Connect only through this private socket, even if another process wins the port.
        socket_path = str(Path(directory) / f"mongodb-{port}.sock")
        uri = "mongodb://" + quote_plus(socket_path) + "/"
        log = Path(directory) / "mongod.log"
        with log.open("w") as output:
            process = subprocess.Popen(
                [executable, "--dbpath", directory, "--bind_ip", "127.0.0.1", "--port", str(port),
                 "--unixSocketPrefix", directory],
                stdout=output, stderr=subprocess.STDOUT,
            )
        try:
            with MongoClient(uri, serverSelectionTimeoutMS=500) as client:
                deadline = time.monotonic() + 30
                while process.poll() is None and time.monotonic() < deadline:
                    try:
                        client.admin.command("ping")
                        break
                    except ServerSelectionTimeoutError:
                        continue
                else:
                    pytest.fail("Temporary mongod failed to start:\n" + log.read_text()[-6000:])
                yield client, uri
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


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
