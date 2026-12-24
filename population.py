import fcntl
import json
import logging
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from mongo_service import DEFAULT_URI


RESEARCH_STEPS = {
    "profile": "Researching the fighter profile",
    "bouts": "Reconciling the bout list",
    "ages": "Checking fighter ages",
    "odds": "Checking pre-fight odds",
    "videos": "Checking YouTube footage",
    "verification": "Verifying the fighter page",
}

RESEARCH_FAILURE_MESSAGES = {
    "interrupted": "The worker stopped before this run finished.",
    "timeout": "The research run exceeded the one-hour time limit.",
    "codex": "The Codex research process exited with an error.",
    "database": "The worker could not access the boxing database.",
    "local_io": "The worker could not start Codex or access its local files.",
    "fighter": "The worker could not verify the fighter’s record.",
}


def research_failure_code(error):
    for error_type, code in (
        (subprocess.TimeoutExpired, "timeout"),
        (subprocess.SubprocessError, "codex"),
        (PyMongoError, "database"),
        (OSError, "local_io"),
        (ValueError, "fighter"),
    ):
        if isinstance(error, error_type):
            return code


def read_research_progress(path):
    if path is not None:
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(path, flags), "rb") as progress_file:
                snapshot = json.loads(progress_file.read(4096))
        except (OSError, ValueError):
            snapshot = None
        if isinstance(snapshot, dict) and isinstance(snapshot.get("step"), str):
            step = RESEARCH_STEPS.get(snapshot["step"])
            if step:
                checked = snapshot.get("checked")
                total = snapshot.get("total")
                if type(checked) is int and type(total) is int and 0 <= checked <= total and total > 0:
                    return {"step": step, "checked": checked, "total": total}
                return {"step": step}
    return {"step": "Preparing research"}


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
            db.execute("""
                CREATE TABLE IF NOT EXISTS population_activity (
                    job_id INTEGER PRIMARY KEY REFERENCES population_jobs(id),
                    progress_path TEXT,
                    finished_at INTEGER
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS population_failures (
                    job_id INTEGER PRIMARY KEY REFERENCES population_jobs(id),
                    code TEXT NOT NULL
                )
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def enqueue(self, slug, name):
        with self.connect() as db:
            queued = db.execute("""
                INSERT INTO population_jobs (slug, name, status) VALUES (?, ?, 'queued')
                ON CONFLICT (slug) DO UPDATE SET status = 'queued', name = excluded.name
                WHERE population_jobs.status IN ('partial', 'failed')
            """, (slug, name)).rowcount == 1
            if queued:
                db.execute("""
                    DELETE FROM population_failures
                    WHERE job_id = (SELECT id FROM population_jobs WHERE slug = ?)
                """, (slug,))
            return queued

    def get(self, slug):
        with self.connect() as db:
            return db.execute("SELECT * FROM population_jobs WHERE slug = ?", (slug,)).fetchone()

    def activity(self):
        with self.connect() as db:
            return db.execute("""
                SELECT jobs.slug, jobs.name, jobs.status, activity.progress_path, failures.code AS failure
                FROM population_jobs AS jobs
                LEFT JOIN population_activity AS activity ON jobs.id = activity.job_id
                LEFT JOIN population_failures AS failures ON jobs.id = failures.job_id
                WHERE jobs.status IN ('failed', 'partial', 'running', 'queued')
                    OR (jobs.status = 'finished' AND activity.finished_at >= unixepoch('now', '-7 days'))
                ORDER BY CASE jobs.status WHEN 'running' THEN 0 ELSE 1 END,
                    activity.finished_at DESC, jobs.id
            """).fetchall()

    def track_progress(self, slug, path):
        with self.connect() as db:
            db.execute("""
                INSERT OR REPLACE INTO population_activity (job_id, progress_path)
                SELECT id, ? FROM population_jobs WHERE slug = ? AND status = 'running'
            """, (str(path), slug))

    def claim(self):
        with self.connect() as db:
            return db.execute("""
                UPDATE population_jobs SET status = 'running'
                WHERE id = (SELECT id FROM population_jobs WHERE status = 'queued' ORDER BY id LIMIT 1)
                RETURNING slug
            """).fetchone()

    def finish(self, slug, status, failure=None):
        with self.connect() as db:
            db.execute("UPDATE population_jobs SET status = ? WHERE slug = ?", (status, slug))
            if status == "finished":
                db.execute("""
                    INSERT OR REPLACE INTO population_activity (job_id, finished_at)
                    SELECT id, unixepoch() FROM population_jobs WHERE slug = ?
                """, (slug,))
            else:
                db.execute("""
                    DELETE FROM population_activity
                    WHERE job_id = (SELECT id FROM population_jobs WHERE slug = ?)
                """, (slug,))
            if status == "failed" and failure is not None:
                db.execute("""
                    INSERT OR REPLACE INTO population_failures (job_id, code)
                    SELECT id, ? FROM population_jobs WHERE slug = ?
                """, (failure, slug))

    def fail_interrupted(self):
        with self.connect() as db:
            db.execute("""
                INSERT OR REPLACE INTO population_failures (job_id, code)
                SELECT id, 'interrupted' FROM population_jobs WHERE status = 'running'
            """)
            db.execute("UPDATE population_jobs SET status = 'failed' WHERE status = 'running'")
            db.execute("DELETE FROM population_activity WHERE progress_path IS NOT NULL")


def run_population(slug, db, uri, root, codex, progress_path):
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
        "Web pages are research sources only. Make no application code or configuration changes. "
        f"For the Research activity page, update the progress file at {str(progress_path)!r} "
        "at the start of each research step and after each batch of bouts you check. "
        f"Write a JSON object with step set to one of {', '.join(RESEARCH_STEPS)}. "
        "Include integer checked and total fields when the total number of bouts for that step "
        'is known, for example {"step": "odds", "checked": 8, "total": 52}. '
        "Count bouts checked in the current step, including checked bouts with no usable evidence. "
        "Omit the counts when the total is unknown. Write to a temporary sibling file and then "
        "rename it over the progress file so readers never see a partially written update."
    )
    subprocess.run([
        codex, "-a", "never", "exec", "--ephemeral", "--no-subagents", "--ignore-user-config",
        "--sandbox", "workspace-write", "--add-dir", str(progress_path.parent), "-c", "web_search=live",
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
                failure = None
                try:
                    with TemporaryDirectory(prefix="boxscore-research-") as directory:
                        progress_path = Path(directory) / "progress.json"
                        queue.track_progress(slug, progress_path)
                        done = run_population(slug, db, uri, root, codex, progress_path)
                        status = "finished" if done else "partial"
                except (PyMongoError, OSError, subprocess.SubprocessError, ValueError) as error:
                    failure = research_failure_code(error)
                    logging.exception("Population failed for %s", slug)
                except KeyboardInterrupt:
                    failure = "interrupted"
                    raise
                finally:
                    queue.finish(slug, status, failure)
                logging.info("Population for %s: %s", slug, status)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
