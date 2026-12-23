from datetime import datetime
from unittest.mock import patch
from xml.etree import ElementTree

import pytest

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


def test_bout_ages_mark_uncertain_birth_dates():
    fight_date = datetime(1961, 2, 7).date()
    for profile, expected_age, expected_marker in [
        ({"birth_date": datetime(1942, 1, 17)}, 19, False),
        ({"birth_date": datetime(1932, 5, 8), "birth_date_disputed": True}, 28, True),
        ({"birth_year": 1924}, 36, True),
        ({}, None, False),
        ({"birth_date_disputed": True}, None, False),
        ({"birth_date": datetime(1942, 1, 17), "birth_year": 1941}, 19, False),
    ]:
        stats = bout_stats({}, profile, fight_date)
        assert stats["age"] == expected_age
        assert stats["age_uncertain"] == expected_marker


@pytest.mark.parametrize(("featured_birth", "opponent_birth", "expected_birth", "expected_ages"), [
    ({"birth_year": 1924}, {"birth_date": datetime(1932, 5, 8), "birth_date_disputed": True},
     ("c. 1924", "*"), [("36", "*"), ("28", "*")]),
    ({}, {"birth_year": 1932}, ("—", None), [("—", None), ("28", "*")]),
    ({"birth_date_disputed": True}, {}, ("—", None), [("—", None), ("—", None)]),
])
def test_profile_marks_estimated_ages(monkeypatch, featured_birth, opponent_birth, expected_birth, expected_ages):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    boxer = {"name": "Example Boxer", "slug": "example", **featured_birth}
    opponent = {"name": "Other Boxer", "slug": "other", **opponent_birth}
    fight = {
        "date": datetime(1961, 2, 7),
        "participants": [{"boxer_slug": "example"}, {"boxer_slug": "other"}],
        "result": {"outcome": "win", "winner_slug": "example"},
    }
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find_one.return_value = boxer
        db.boxers.find.return_value = [opponent]
        db.fights.find.return_value.sort.return_value = [fight]
        page = create_app().test_client().get("/boxers/example")
    assert page.status_code == 200
    main = ElementTree.fromstring("<main>" + page.text.split("<main>")[1].split("</main>")[0] + "</main>")
    born = main.find(".//dd")
    assert (born.text, born.findtext("sup")) == expected_birth
    featured_row, opponent_row = main.findall(".//tbody/tr")
    ages = [featured_row.findall("td")[1], opponent_row.find("td")]
    assert [(td.text, td.findtext("sup")) for td in ages] == expected_ages
    notes = [p.text for p in main.findall("p") if p.get("class") == "age-note"]
    assert notes == (["* Birth date disputed."] if any(marker for _, marker in expected_ages) else [])


@pytest.mark.parametrize(("video_fields", "suffix"), [
    ({}, ""),
    ({"start_seconds": 152}, "&amp;t=152s"),
])
def test_profile_links_to_the_video_excerpt(monkeypatch, video_fields, suffix):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    boxer = {"name": "Example Boxer", "slug": "example"}
    opponent = {"name": "Other Boxer", "slug": "other"}
    fight = {
        "date": datetime(1967, 3, 9),
        "participants": [{"boxer_slug": "example"}, {"boxer_slug": "other"}],
        "result": {"outcome": "win", "winner_slug": "example"},
        "videos": [{"youtube_id": "hjQUhaxJOLg", "verified": True, **video_fields}],
    }
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find_one.return_value = boxer
        db.boxers.find.return_value = [opponent]
        db.fights.find.return_value.sort.return_value = [fight]
        page = create_app().test_client().get("/boxers/example")

    assert page.status_code == 200
    assert f'href="https://www.youtube.com/watch?v=hjQUhaxJOLg{suffix}"' in page.text
    assert "https://i.ytimg.com/vi/hjQUhaxJOLg/" in page.text


def test_profile_fills_missing_featured_records_from_complete_history(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    boxer = {"name": "Example Boxer", "slug": "example", "fight_history_complete": True}
    opponent = {"name": "Other Boxer", "slug": "other", "fight_history_complete": True}
    results = [
        {"outcome": "win", "winner_slug": "example"},
        {"outcome": "win", "winner_slug": "other"},
        {"outcome": "draw"},
        {"outcome": "no_contest"},
        {"outcome": "win", "winner_slug": "example"},
    ]
    fights = [
        {
            "date": datetime(2000, 1, day),
            "participants": [{"boxer_slug": "example"}, {"boxer_slug": "other"}],
            "result": result,
        }
        for day, result in enumerate(results, start=1)
    ]
    fights[2]["participants"][0]["pre_fight_record"] = {"wins": 7, "losses": 2, "draws": 0}

    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find_one.side_effect = [boxer, {**boxer, "fight_history_complete": False}]
        db.boxers.find.return_value = [opponent]
        db.fights.find.return_value.sort.return_value = fights
        client = create_app().test_client()
        for expected in [
            ["0–0", "1–0", "7–2–0", "1–1–1", "1–1–1 (1 NC)"],
            ["—", "—", "7–2–0", "—", "—"],
        ]:
            response = client.get("/boxers/example")
            assert response.status_code == 200
            table = ElementTree.fromstring("<table>" + response.text.split("<table>")[1].split("</table>")[0]
                                           + "</table>")
            bouts = table.findall("tbody")
            assert [bout.findall("tr")[0].findall("td")[2].text for bout in bouts] == expected
            assert [bout.findall("tr")[1].findall("td")[1].text for bout in bouts] == ["—"] * len(fights)


def test_browse_by_weight_class(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    ali = {"name": "Muhammad Ali", "slug": "muhammad-ali", "weight_classes": ["heavyweight"],
           "fight_history_complete": True}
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
        complete, incomplete = sections["Heavyweight"]
        assert complete.findtext("strong") == "Muhammad Ali"
        assert incomplete.text == "Example Boxer"
        assert incomplete.find("strong") is None
        assert [a.text for a in sections["Middleweight"]] == ["Example Boxer"]
        profile = client.get(sections["Heavyweight"][0].get("href"))
        assert profile.status_code == 200
        db.boxers.find_one.assert_called_once_with({"slug": "muhammad-ali"})
        assert "<h1>Muhammad Ali</h1>" in profile.text
        assert "<dt>Weight class</dt><dd>Heavyweight</dd>" in profile.text
        assert '<a href="/">Box Score</a>' in profile.text


def test_browse_bolds_mostly_complete_histories(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find.return_value = [
            {"name": "Near Complete", "slug": "near", "weight_classes": ["heavyweight"],
             "reported_career_record": {"wins": 7, "losses": 1, "draws": 1, "no_contests": 1}},
            {"name": "Partial", "slug": "partial", "weight_classes": ["heavyweight"],
             "reported_career_record": {"wins": 9, "losses": 1}},
            {"name": "Stub", "slug": "stub", "weight_classes": ["heavyweight"]},
            {"name": "Empty", "slug": "empty", "weight_classes": ["heavyweight"],
             "reported_career_record": {"wins": 0, "losses": 0}},
        ]
        db.fights.find.return_value = []
        db.fights.aggregate.return_value = [{"_id": "near", "count": 9}, {"_id": "partial", "count": 8}]
        page = create_app().test_client().get("/")
        assert page.status_code == 200
        main = ElementTree.fromstring("<main>" + page.text.split("<main>")[1].split("</main>")[0] + "</main>")
        links = {a.get("href"): a.findtext("strong") for a in main.findall(".//section//a")}
        assert links == {"/boxers/near": "Near Complete", "/boxers/partial": None,
                         "/boxers/stub": None, "/boxers/empty": None}


def test_browse_infers_divisions_from_classified_bouts(monkeypatch):
    monkeypatch.setenv("BOXSCORE_DB", "boxing_test")
    with patch("app.MongoClient") as factory:
        db = factory.return_value["boxing_test"]
        db.boxers.find.return_value = [
            {"name": "Evander Holyfield", "slug": "holyfield", "weight_classes": ["heavyweight"]},
            {"name": "Dwight Muhammad Qawi", "slug": "qawi"},
            {"name": "Other Boxer", "slug": "other"},
            {"name": "Unclassified Boxer", "slug": "unclassified", "weight_classes": ["unknown"]},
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
