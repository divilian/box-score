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

    @app.get("/boxers/<slug>")
    def boxer_page(slug):
        try:
            boxer = db.boxers.find_one({"slug": slug})
        except ServerSelectionTimeoutError as exc:
            try:
                start_local_mongod(uri, client, exc)
                boxer = db.boxers.find_one({"slug": slug})
            except (RuntimeError, ServerSelectionTimeoutError):
                app.logger.exception("MongoDB unavailable")
                abort(503, description="The boxing database is unavailable.")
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
