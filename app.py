import os

from flask import Flask, abort, render_template
from pymongo import MongoClient
from pymongo.errors import ServerSelectionTimeoutError

from mongo_service import DEFAULT_URI, start_local_mongod


def create_app():
    app = Flask(__name__)
    uri = os.getenv("MONGO_URI", DEFAULT_URI)
    client = MongoClient(uri,
                         connect=False, serverSelectionTimeoutMS=5000)
    db = client[os.getenv("BOXSCORE_DB", "boxing")]

    def read_database(query):
        try:
            return query()
        except ServerSelectionTimeoutError as exc:
            try:
                start_local_mongod(uri, client, exc)
                return query()
            except (RuntimeError, ServerSelectionTimeoutError):
                app.logger.exception("MongoDB unavailable")
                abort(503, description="The boxing database is unavailable.")

    @app.get("/")
    def index():
        profiles = read_database(lambda: list(db.boxers.find(
            {}, {"name": 1, "slug": 1, "weight_classes": 1}
        )))
        groups = {}
        for profile in sorted(profiles, key=lambda p: (p["name"].casefold(), p["slug"])):
            classes = {c.strip().casefold() for c in profile.get("weight_classes", []) if c.strip()}
            for weight_class in classes or {"unlisted weight class"}:
                groups.setdefault(weight_class, []).append(profile)
        return render_template("index.html", groups=groups)

    @app.get("/boxers/<slug>")
    def boxer_page(slug):
        boxer = read_database(lambda: db.boxers.find_one({"slug": slug}))
        if boxer is None:
            abort(404)

        fights = db.fights.find({"participants.boxer_slug": slug}).sort(
            [("date", 1), ("key", 1)]
        )
        rows = []
        for fight in fights:
            opponent = next(p["boxer_slug"] for p in fight["participants"]
                            if p["boxer_slug"] != slug)
            result = fight["result"]
            if result["outcome"] == "win":
                outcome = "Win" if result.get("winner_slug") == slug else "Loss"
            else:
                outcome = {"draw": "Draw", "no_contest": "No contest"}[result["outcome"]]
            rows.append(dict(date=fight["date"].date(), opponent=opponent,
                             outcome=outcome, method=result.get("method")))

        slugs = {row["opponent"] for row in rows}
        opponents = {p["slug"]: p["name"] for p in db.boxers.find(
            {"slug": {"$in": list(slugs)}}, {"slug": 1, "name": 1}
        )}
        return render_template("boxer.html", boxer=boxer, rows=rows, opponents=opponents)

    return app
