import os
import re
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from secrets import compare_digest, token_hex

from dotenv import dotenv_values
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from pymongo import MongoClient
from pymongo.errors import ServerSelectionTimeoutError

from mongo_service import DEFAULT_URI, start_local_mongod
from population import RESEARCH_FAILURE_MESSAGES, PopulationQueue, read_research_progress


WEIGHT_CLASS_LIMITS = {
    "heavyweight": float("inf"),
    "bridgerweight": 224,
    "cruiserweight": 200,
    "lightheavyweight": 175,
    "supermiddleweight": 168,
    "middleweight": 160,
    "superwelterweight": 154, "lightmiddleweight": 154, "juniormiddleweight": 154,
    "welterweight": 147,
    "superlightweight": 140, "lightwelterweight": 140, "juniorwelterweight": 140,
    "lightweight": 135,
    "superfeatherweight": 130, "juniorlightweight": 130,
    "featherweight": 126,
    "superbantamweight": 122, "juniorfeatherweight": 122,
    "bantamweight": 118,
    "superflyweight": 115, "juniorbantamweight": 115,
    "flyweight": 112,
    "lightflyweight": 108, "juniorflyweight": 108,
    "minimumweight": 105, "strawweight": 105, "miniflyweight": 105,
    "atomweight": 102,
}


AGE_COLORS = {
    18: (  7, 90,   9),
    19: ( 56, 91,  24),
    20: ( 92, 82,  21),
    21: (134, 70,  17),
    22: (175, 60,  14),
    23: (206, 51,  13),
    24: (220, 38,  13),
    25: (235, 23,  11),
    26: (248, 12,  12),
    27: (232,  7,  18),
    28: (220, 10,  32),
    29: (207,  9,  39),
    30: (197, 11,  48),
    31: (184,  9,  57),
    32: (176,  9,  69),
    33: (165, 10,  83),
    34: (154,  9,  94),
    35: (142,  9, 114),
    36: (120, 10, 127),
    37: (103, 13, 145),
    38: ( 90, 21, 161),
    39: ( 77, 25, 176),
    40: ( 69, 28, 187),
    41: ( 63, 32, 198),
    42: ( 58, 34, 209),
    43: ( 51, 33, 221),
    44: ( 45, 31, 229),
    45: ( 11,  8, 248),
}


def bout_stats(participant, profile, date):
    age = color = None
    born = profile.get("birth_date")
    if born:
        age = date.year - born.year - ((date.month, date.day) < (born.month, born.day))
    elif profile.get("birth_year"):
        age = date.year - profile["birth_year"] - ((date.month, date.day) < (7, 1))
    if age is not None:
        color = AGE_COLORS.get(age, (0, 255, 0) if age < 18 else (0, 0, 255))
    record = participant.get("pre_fight_record")
    record_text = "—"
    if record:
        record_text = "–".join(str(record.get(field, "—")) for field in ("wins", "losses"))
        draws = record.get("draws")
        if draws is not None:
            record_text += f"–{draws}"
        if record.get("no_contests"):
            record_text += f" ({record['no_contests']} NC)"
    weight = participant.get("weight_lb")
    weight_text = "—"
    if weight is not None:
        weight_text = format(weight.to_decimal(), "f")
        if "." in weight_text:
            weight_text = weight_text.rstrip("0").rstrip(".")
        if weight_text.endswith(".5"):
            weight_text = weight_text[:-2] + "½"
    return dict(age=age, color=color, record=record_text, weight=weight_text,
                age_uncertain=age is not None and (not born or profile.get("birth_date_disputed", False)))


def betting_line(fight, slug):
    odds = fight.get("betting_odds")
    if not odds:
        return "—"
    if odds["favorite"] == odds["underdog"]:
        return "Even"
    if odds["favorite_slug"] == slug:
        return f"Favored {odds['favorite']}-{odds['underdog']}"
    return f"Underdog {odds['underdog']}-{odds['favorite']}"



def bout_video(fight):
    videos = [
        video for video in fight.get("videos", [])
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video.get("youtube_id") or "")
    ]
    if not videos:
        return None
    verified_full_fights = [
        video for video in videos if video.get("verified") and video.get("type") == "full_fight"
    ]
    if verified_full_fights:
        return min(verified_full_fights, key=lambda video: video.get("duration_seconds", float("inf")))
    return next((video for video in videos if video.get("verified")), videos[0])


def surname(profile):
    words = profile["name"].split()
    if len(words) > 1 and words[-1].casefold().rstrip(".") in {"jr", "sr", "ii", "iii", "iv"}:
        words.pop()
    return profile.get("last_name") or words[-1]


def surname_order(profile):
    return surname(profile).casefold(), profile["name"].casefold(), profile["slug"]


def normalize_weight_classes(names):
    return {" ".join(name.casefold().replace("-", " ").split())
            for name in names if name.strip()}


def weight_class_order(name):
    normalized = re.sub(r"[\s-]+", "", name)
    return -WEIGHT_CLASS_LIMITS.get(normalized, 0), name == "unlisted weight class", name


def title_weight_classes(titles):
    classes = normalize_weight_classes(
        name for title in titles
        for name in re.findall(r"\b(?:(?:junior|light|super)[ -]+)?[a-z]+weight\b",
                               title, re.IGNORECASE)
    )
    return {name for name in classes if name.replace(" ", "") in WEIGHT_CLASS_LIMITS}


def championship_reign_label(first, last, reign):
    opening_class = first.get("weight_class")
    if opening_class:
        classes = normalize_weight_classes([opening_class])
        if classes:
            return classes.pop()

    classes = title_weight_classes(first.get("titles_at_stake", []))
    if len(classes) > 1:
        closing_classes = title_weight_classes(last.get("titles_at_stake", []))
        classes = classes & closing_classes or classes
    if len(classes) != 1:
        sourced_classes = title_weight_classes(
            source.get("title", "") for source in reign.get("sources", [])
        )
        classes = classes & sourced_classes if classes else sourced_classes
    return classes.pop() if len(classes) == 1 else "division unknown"


def championship_reign_classes(fights, reigns):
    classes = [set() for _ in fights]
    labels = [[] for _ in fights]
    if not reigns:
        return classes, labels

    positions = {fight.get("key"): index for index, fight in enumerate(fights)}
    for reign in reigns:
        first = positions.get(reign["first_fight_key"])
        last = positions.get(reign["last_fight_key"])
        if first is None or last is None or last < first:
            continue
        for index in range(first, last + 1):
            classes[index].add("reign")
        classes[first].add("reign-start")
        classes[last].add("reign-end")
        labels[(first + last) // 2].append(championship_reign_label(fights[first], fights[last], reign))
    return classes, labels


def reported_bout_total(profile):
    record = profile.get("reported_career_record") or {}
    return sum(record.get(field, 0) for field in ("wins", "losses", "draws", "no_contests"))


def substantial_history(profile, bout_count, reported_total):
    return profile.get("fight_history_complete", False) or (
        bool(reported_total) and bout_count * 10 >= reported_total * 9
    )


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = (
        os.getenv("BOXSCORE_SECRET_KEY")
        or dotenv_values(Path(__file__).with_name(".env")).get("BOXSCORE_SECRET_KEY")
        or token_hex(32)
    )
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    uri = os.getenv("MONGO_URI", DEFAULT_URI)
    client = MongoClient(uri,
                         connect=False, serverSelectionTimeoutMS=5000)
    database = os.getenv("BOXSCORE_DB", "boxing")
    db = client[database]
    queue_path = os.getenv("BOXSCORE_POPULATION_QUEUE")
    population = PopulationQueue(queue_path, uri, database) if queue_path else None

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
            {}, {"name": 1, "slug": 1, "weight_classes": 1, "last_name": 1,
                 "fight_history_complete": 1, "reported_career_record": 1}
        )))
        classified_fights = read_database(lambda: list(db.fights.find(
            {"weight_class": {"$type": "string", "$ne": ""}},
            {"weight_class": 1, "participants.boxer_slug": 1},
        )))
        bout_classes = defaultdict(set)
        for fight in classified_fights:
            for participant in fight["participants"]:
                bout_classes[participant["boxer_slug"]].add(fight["weight_class"])
        reported_totals = {}
        for profile in profiles:
            if not profile.get("fight_history_complete"):
                total = reported_bout_total(profile)
                if total:
                    reported_totals[profile["slug"]] = total
        bout_counts = {}
        if reported_totals:
            candidates = {"participants.boxer_slug": {"$in": list(reported_totals)}}
            bout_counts = read_database(lambda: {
                row["_id"]: row["count"]
                for row in db.fights.aggregate([
                    {"$match": candidates},
                    {"$unwind": "$participants"},
                    {"$match": candidates},
                    {"$group": {"_id": "$participants.boxer_slug", "count": {"$sum": 1}}},
                ])
            })
        groups = {}
        for profile in sorted(profiles, key=surname_order):
            slug = profile["slug"]
            profile["substantial_history"] = substantial_history(
                profile, bout_counts.get(slug, 0), reported_totals.get(slug)
            )
            recorded = bout_classes[slug].union(profile.get("weight_classes", []))
            classes = normalize_weight_classes(recorded)
            for weight_class in classes:
                if weight_class.replace(" ", "") in WEIGHT_CLASS_LIMITS:
                    groups.setdefault(weight_class, []).append(profile)
        return render_template("index.html", groups=sorted(
            groups.items(), key=lambda group: weight_class_order(group[0])
        ), research_enabled=population is not None)

    @app.get("/research-activity")
    def research_activity():
        if population is None:
            abort(404)
        stopped, active, finished = [], [], []
        for row in population.activity():
            job = {field: row[field] for field in ("slug", "name", "status")}
            if job["status"] in ("failed", "partial"):
                if job["status"] == "failed":
                    job["failure_message"] = RESEARCH_FAILURE_MESSAGES.get(
                        row["failure"], "No error was recorded for this run.",
                    )
                stopped.append(job)
            elif job["status"] == "finished":
                finished.append(job)
            else:
                if job["status"] == "running":
                    job["progress"] = read_research_progress(row["progress_path"])
                active.append(job)
        response = app.make_response(render_template(
            "research_activity.html", stopped=stopped, active=active, finished=finished,
        ))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/boxers/<slug>/population", methods=["GET", "POST"])
    @app.route("/boxers/<slug>/research-activity", methods=["GET", "POST"])
    def boxer_population(slug):
        if population is None:
            abort(404)
        job = population.get(slug)
        if request.method == "POST":
            token = session.get("population_token")
            submitted = request.form.get("token", "")
            if not token or not submitted.isascii() or not compare_digest(token, submitted):
                abort(403)
            if job is None:
                profile = read_database(lambda: db.boxers.find_one({"slug": slug}))
                if profile is None:
                    abort(404)
                total = reported_bout_total(profile)
                count = 0
                if total and not profile.get("fight_history_complete"):
                    count = read_database(lambda: db.fights.count_documents({"participants.boxer_slug": slug}))
                if substantial_history(profile, count, total):
                    abort(409, description="This fighter already has substantial fight history.")
                if population.enqueue(slug, profile["name"]):
                    flash(slug, "population_queued")
            elif job["status"] in ("partial", "failed"):
                if population.enqueue(slug, job["name"]):
                    flash(slug, "population_queued")
            return redirect(url_for("boxer_population", slug=slug), code=303)
        if job is None:
            abort(404)
        if "population_token" not in session:
            session["population_token"] = token_hex(32)
        response = app.make_response(render_template("population.html", job=job))
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/preferences", methods=["GET", "POST"])
    def preferences():
        if request.method == "POST":
            session["color_pages"] = "color_pages" in request.form
            return redirect(url_for("preferences"), code=303)
        return render_template("preferences.html")

    @app.get("/boxers/<slug>")
    def boxer_page(slug):
        boxer = read_database(lambda: db.boxers.find_one({"slug": slug}))
        if boxer is None:
            abort(404)

        fights = list(db.fights.find({"participants.boxer_slug": slug}).sort(
            [("date", 1), ("key", 1)]
        ))
        classes = normalize_weight_classes([
            *boxer.get("weight_classes", []),
            *(fight["weight_class"] for fight in fights if fight.get("weight_class")),
        ])
        weight_classes = sorted(classes, key=weight_class_order, reverse=True)
        slugs = {p["boxer_slug"] for fight in fights for p in fight["participants"]
                 if p["boxer_slug"] != slug}
        opponents = {p["slug"]: p for p in db.boxers.find(
            {"slug": {"$in": list(slugs)}},
            {"slug": 1, "name": 1, "birth_date": 1, "birth_year": 1, "birth_date_disputed": 1},
        )}
        reign_classes, reign_labels = championship_reign_classes(fights, boxer.get("championship_reigns"))
        running_record = {"wins": 0, "losses": 0} if boxer.get("fight_history_complete") else None
        outcome_fields = {"Win": "wins", "Loss": "losses", "Draw": "draws", "No contest": "no_contests"}
        rows = []
        for fight, reign, labels in zip(fights, reign_classes, reign_labels):
            participants = {p["boxer_slug"]: p for p in fight["participants"]}
            featured = participants.pop(slug)
            opponent, other = participants.popitem()
            date = fight["date"].date()
            result = fight["result"]
            if result["outcome"] == "win":
                outcome = "Win" if result.get("winner_slug") == slug else "Loss"
            else:
                outcome = {"draw": "Draw", "no_contest": "No contest"}[result["outcome"]]
            if running_record is not None:
                if not featured.get("pre_fight_record"):
                    featured = {**featured, "pre_fight_record": running_record.copy()}
                field = outcome_fields[outcome]
                running_record[field] = running_record.get(field, 0) + 1
            rows.append(dict(date=date, opponent=opponent,
                             featured=bout_stats(featured, boxer, date),
                             other=bout_stats(other, opponents.get(opponent, {}), date),
                             outcome=outcome, method=result.get("method"),
                             odds=betting_line(fight, slug),
                             video=bout_video(fight),
                             reign_classes=reign,
                             reign_labels=labels,
                             championship=any(
                                 re.search(r"\b(?:world|lineal|the ring)\b", title, re.IGNORECASE)
                                 for title in fight.get("titles_at_stake", [])
                             ),
                             scheduled_rounds=fight.get("scheduled_rounds"),
                             stoppage_round=result.get("round")))

        record = boxer.get("reported_career_record") or {}
        record_fields = (
            ("wins", "win", "wins"),
            ("losses", "loss", "losses"),
            ("draws", "draw", "draws"),
            ("no_contests", "no contest", "no contests"),
        )
        record_parts = []
        career_total = None
        if any(record.get(field) not in (None, "") for field, _, _ in record_fields):
            career_total = 0
            for field, singular, plural in record_fields:
                count = record.get(field) or 0
                career_total += count
                if field != "no_contests" or count:
                    record_parts.append(f"{count} {singular if count == 1 else plural}")

        population_status = None
        can_populate = False
        if population is not None:
            job = population.get(slug)
            if job is not None:
                population_status = job["status"]
            elif not substantial_history(boxer, len(fights), career_total):
                can_populate = True
                if "population_token" not in session:
                    session["population_token"] = token_hex(32)

        # A stable hash keeps the tint consistent across visits and app restarts.
        digest = sha256(slug.encode("utf-8")).digest()
        background_hue = int.from_bytes(digest[:4], "big") * 360 / 2**32
        dark_page = bool(digest[4] & 1)
        return render_template("boxer.html", boxer=boxer, surname=surname(boxer),
                               weight_classes=weight_classes,
                               background_hue=background_hue, dark_page=dark_page,
                               rows=rows, opponents=opponents,
                               career_record=", ".join(record_parts), career_total=career_total,
                               can_populate=can_populate, population_status=population_status)

    return app
