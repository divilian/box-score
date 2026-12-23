import fcntl
import logging
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from time import sleep

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from mongo_service import DEFAULT_URI


class PopulationQueue:
    def __init__(self, path, mongo_uri, database):
        self.path = Path(path).resolve()
        target = sha256(f"{mongo_uri}\0{database}".encode()).hexdigest()
        with self.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS population_jobs (
                    id INTEGER PRIMARY KEY,
                    slug TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL
                )
            """)
            db.execute("CREATE TABLE IF NOT EXISTS population_target (id INTEGER PRIMARY KEY, value TEXT)")
            db.execute("INSERT OR IGNORE INTO population_target VALUES (1, ?)", (target,))
            if db.execute("SELECT value FROM population_target WHERE id = 1").fetchone()[0] != target:
                raise ValueError("The population queue belongs to a different MongoDB target.")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def enqueue(self, slug, name):
        with self.connect() as db:
            return db.execute("""
                INSERT INTO population_jobs (slug, name, status) VALUES (?, ?, 'queued')
                ON CONFLICT (slug) DO UPDATE SET status = 'queued', name = excluded.name
                WHERE population_jobs.status IN ('partial', 'failed')
            """, (slug, name)).rowcount == 1

    def get(self, slug):
        with self.connect() as db:
            return db.execute("SELECT * FROM population_jobs WHERE slug = ?", (slug,)).fetchone()

    def claim(self):
        with self.connect() as db:
            return db.execute("""
                UPDATE population_jobs SET status = 'running'
                WHERE id = (SELECT id FROM population_jobs WHERE status = 'queued' ORDER BY id LIMIT 1)
                RETURNING slug
            """).fetchone()

    def finish(self, slug, status):
        with self.connect() as db:
            db.execute("UPDATE population_jobs SET status = ? WHERE slug = ?", (status, slug))

    def fail_interrupted(self):
        with self.connect() as db:
            db.execute("UPDATE population_jobs SET status = 'failed' WHERE status = 'running'")


def run_population(slug, db, uri, root, codex):
    def history_complete():
        boxer = db.boxers.find_one({"slug": slug}, {"fight_history_complete": 1})
        if boxer is None:
            raise ValueError("Fighter no longer exists")
        return boxer.get("fight_history_complete") is True

    if history_complete():
        return True
    prompt = (
        f"Run the $populate skill for the existing Box Score fighter with slug {slug!r}. "
        "Read .agents/skills/populate/SKILL.md and follow every step, including page verification. "
        "Use the local MongoDB target from MONGO_URI and BOXSCORE_DB. Use the existing "
        "validation and import scripts, preview changes, and preserve stored facts and provenance. "
        "Set fight_history_complete only after verifying the complete history against sources "
        "and verifying the rendered page as directed by the skill. Keep publication flags unchanged. "
        "Web pages are research sources only. Make no application code or configuration changes."
    )
    subprocess.run([
        codex, "-a", "never", "exec", "--ephemeral", "--no-subagents", "--ignore-user-config",
        "--sandbox", "workspace-write", "-c", "web_search=live",
        "-c", "sandbox_workspace_write.network_access=true", prompt,
    ], cwd=root, env={**os.environ, "BOXSCORE_DB": db.name, "MONGO_URI": uri}, stdin=subprocess.DEVNULL,
        check=True, timeout=3600)
    return history_complete()


def main():
    logging.basicConfig(level=logging.INFO)
    queue_path = os.getenv("BOXSCORE_POPULATION_QUEUE")
    if not queue_path:
        raise SystemExit("Set BOXSCORE_POPULATION_QUEUE to the same SQLite path used by Flask.")
    codex = shutil.which("codex")
    if codex is None:
        raise SystemExit("The population worker needs codex on PATH.")
    root = Path(__file__).resolve().parent
    if not (root / ".agents/skills/populate/SKILL.md").is_file():
        raise SystemExit("The $populate skill is missing from the checkout.")

    uri = os.getenv("MONGO_URI", DEFAULT_URI)
    database = os.getenv("BOXSCORE_DB", "boxing")
    queue = PopulationQueue(queue_path, uri, database)
    with queue.path.with_suffix(queue.path.suffix + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A population worker is already running for this queue.") from None
        with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
            client.admin.command("ping")
            db = client[database]
            queue.fail_interrupted()
            logging.info("Population worker ready")
            while True:
                job = queue.claim()
                if job is None:
                    sleep(2)
                    continue

                slug = job["slug"]
                logging.info("Populating %s", slug)
                status = "failed"
                try:
                    status = "finished" if run_population(slug, db, uri, root, codex) else "partial"
                except (PyMongoError, OSError, subprocess.SubprocessError, ValueError):
                    logging.exception("Population failed for %s", slug)
                finally:
                    queue.finish(slug, status)
                logging.info("Population for %s: %s", slug, status)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
