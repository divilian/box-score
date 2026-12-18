from datetime import datetime
from unittest.mock import patch
from xml.etree import ElementTree

from app import bout_stats, create_app


def test_pre_fight_record_omits_missing_draws():
    date = datetime(2000, 1, 2).date()
    for counts, expected in [
        ({}, "7–0"),
        ({"draws": 0}, "7–0–0"),
        ({"draws": 1}, "7–0–1"),
        ({"no_contests": 1}, "7–0 (1 NC)"),
    ]:
        participant = {"pre_fight_record": {"wins": 7, "losses": 0, **counts}}
        assert bout_stats(participant, {}, date)["record"] == expected


def test_browse_by_weight_class(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    ali = {"name": "Muhammad Ali", "slug": "muhammad-ali", "weight_classes": ["heavyweight"]}
    other = {
        "name": "Example Boxer",
        "slug": "example",
        "weight_classes": ["middleweight", "light heavyweight", "cruiserweight", "heavyweight"],
    }
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find.return_value = [ali, other]
        db.boxers.find_one.return_value = ali
        client = create_app().test_client()
        page = client.get("/")
        assert page.status_code == 200
        main = ElementTree.fromstring("<main>" + page.text.split("<main>")[1].split("</main>")[0] + "</main>")
        sections = {s.findtext("h2"): s.findall(".//a") for s in main.findall("section")}
        assert list(sections) == ["Heavyweight", "Cruiserweight", "Light heavyweight", "Middleweight"]
        assert [a.text for a in sections["Heavyweight"]] == ["Muhammad Ali", "Example Boxer"]
        assert [a.text for a in sections["Middleweight"]] == ["Example Boxer"]
        profile = client.get(sections["Heavyweight"][0].get("href"))
        assert profile.status_code == 200
        db.boxers.find_one.assert_called_once_with({"slug": "muhammad-ali"})
        assert "<h1>Muhammad Ali</h1>" in profile.text
        assert "<dt>Weight class</dt><dd>Heavyweight</dd>" in profile.text
        assert '<a href="/">Box Score</a>' in profile.text


def test_browse_infers_divisions_from_classified_bouts(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find.return_value = [
            {"name": "Evander Holyfield", "slug": "holyfield", "weight_classes": ["heavyweight"]},
            {"name": "Dwight Muhammad Qawi", "slug": "qawi"},
            {"name": "Other Boxer", "slug": "other"},
        ]
        db.fights.find.return_value = [
            {
                "weight_class": "cruiserweight",
                "participants": [{"boxer_slug": "holyfield"}, {"boxer_slug": "qawi"}],
            },
        ]
        page = create_app().test_client().get("/")
        assert page.status_code == 200
        main = ElementTree.fromstring("<main>" + page.text.split("<main>")[1].split("</main>")[0] + "</main>")
        sections = {s.findtext("h2"): [a.text for a in s.findall(".//a")] for s in main.findall("section")}
        assert sections == {
            "Heavyweight": ["Evander Holyfield"],
            "Cruiserweight": ["Evander Holyfield", "Dwight Muhammad Qawi"],
            "Unlisted weight class": ["Other Boxer"],
        }


def test_profile_lists_career_weight_classes(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    boxer = {
        "name": "Example Boxer", "slug": "example",
        "weight_classes": ["heavyweight", "Light-heavyweight"],
    }
    opponent = {"name": "Other Boxer", "slug": "other"}
    fight = {
        "date": datetime(2000, 1, 2),
        "weight_class": "light heavyweight",
        "participants": [{"boxer_slug": "example"}, {"boxer_slug": "other"}],
        "result": {"outcome": "draw"},
    }
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find_one.return_value = boxer
        db.boxers.find.return_value = [boxer, opponent]
        db.fights.find.return_value.sort.return_value = [fight]
        client = create_app().test_client()
        profile = client.get("/boxers/example")
        assert profile.status_code == 200
        assert "<dt>Weight classes</dt><dd>Light heavyweight, heavyweight</dd>" in profile.text
        db.boxers.find_one.return_value = opponent
        profile = client.get("/boxers/other")
        assert "<dt>Weight class</dt><dd>Light heavyweight</dd>" in profile.text
        db.fights.find.return_value.sort.return_value = []
        profile = client.get("/boxers/other")
        assert "<dt>Weight class" not in profile.text


def test_profile_outlines_the_featured_boxers_championship_reigns(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    boxer = {
        "name": "Example Boxer", "slug": "example",
        "championship_reigns": [
            {"first_fight_key": "bout-2", "last_fight_key": "bout-4"},
            {"first_fight_key": "bout-6", "last_fight_key": "bout-6",
             "sources": [{"title": "WBC Lightweight Title Fights"}]},
            {"first_fight_key": "bout-7", "last_fight_key": "missing-bout"},
            {"first_fight_key": "bout-8", "last_fight_key": "bout-7"},
        ],
    }
    opponent = {"name": "Other Boxer", "slug": "other"}
    fights = [
        {
            "key": f"bout-{day}",
            "date": datetime(2000, 1, day),
            "participants": [{"boxer_slug": "example"}, {"boxer_slug": "other"}],
            "result": {"outcome": "win", "winner_slug": "other" if day in (5, 7) else "example"},
        }
        for day in range(1, 9)
    ]
    fights[1]["titles_at_stake"] = ["WBC World light heavyweight title", "WBC World super middleweight title"]
    fights[2]["result"] = {"outcome": "draw"}
    fights[2]["weight_class"] = "light heavyweight"
    fights[3]["titles_at_stake"] = ["WBC World super middleweight title"]
    fights[4]["titles_at_stake"] = ["World Heavyweight Title"]

    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find_one.side_effect = [boxer, opponent]
        db.boxers.find.return_value = [boxer, opponent]
        db.fights.find.return_value.sort.return_value = fights
        client = create_app().test_client()
        for profile, expected in [
            (boxer, [set(), {"reign", "reign-start"}, {"reign"}, {"reign", "reign-end"},
                     set(), {"reign", "reign-start", "reign-end"}, set(), set()]),
            (opponent, [set()] * len(fights)),
        ]:
            response = client.get(f"/boxers/{profile['slug']}")
            assert response.status_code == 200
            table = ElementTree.fromstring("<table>" + response.text.split("<table>")[1].split("</table>")[0]
                                           + "</table>")
            bouts = table.findall("tbody")
            assert all(len(bout.findall("tr")) == 2 for bout in bouts)
            assert [set(bout.get("class").split()) & {"reign", "reign-start", "reign-end"}
                    for bout in bouts] == expected
            if profile == boxer:
                assert set(bouts[2].get("class").split()) == {"draw", "reign"}
                assert set(bouts[4].get("class").split()) == {"loss", "championship"}
                assert [bout.findtext(".//span[@class='reign-label']") for bout in bouts] == [
                    None, None, "super middleweight", None, None, "lightweight", None, None,
                ]
            else:
                assert not table.findall(".//span[@class='reign-label']")


def test_color_pages_preference(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find_one.side_effect = lambda query: {"name": "Example Boxer", **query}
        app = create_app()
        client = app.test_client()
        preferences_link = '<a class="preferences-link" href="/preferences">Preferences</a>'
        assert preferences_link in client.get("/").text
        assert 'name="color_pages" checked' in client.get("/preferences").text
        dark = client.get("/boxers/muhammad-ali").text
        light = client.get("/boxers/example").text
        assert '<body class="dark">' in dark
        assert preferences_link in dark
        assert "background: hsl(" in light

        saved = client.post("/preferences", data={}, follow_redirects=True)
        assert saved.history[0].status_code == 303
        assert 'name="color_pages">' in saved.text
        for slug in ("muhammad-ali", "example"):
            profile = client.get(f"/boxers/{slug}").text
            assert "background: #faf8f3" in profile
            assert '<body class="dark">' not in profile
        assert '<body class="dark">' in app.test_client().get("/boxers/muhammad-ali").text

        restored = client.post("/preferences", data={"color_pages": "on"}, follow_redirects=True)
        assert 'name="color_pages" checked' in restored.text
        assert client.get("/boxers/muhammad-ali").text == dark
        assert client.get("/boxers/example").text == light
