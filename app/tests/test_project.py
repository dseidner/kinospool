"""What a project's range and day-start hour do, with three projects over one library.

  2031   the whole year, day starting at midnight (B.PROJ, as every other suite has it)
  late   the whole year, day starting at 4 am
  bday   2031-01-15 to 2032-01-14: partial first and last months, two Januaries, across New Year

Covered: the months and days a range gives, partial months (days, target, clip counts), picks set aside as `outside`
and coming back when the range is widened, the three projects' lists staying apart while one catalog change moves
picks in all of them (all or nothing), a 01:00 clip under a 4 am day start, changing the day start, a date set from
the editor (a project day, stored as the wall clock), and undo.
The tests run in order and build on one another, like the catalog suite. No rendering."""
from __future__ import annotations
import dataclasses, json

from . import base as B
from osad import catalog as K, config as C, edits as E, library as L, project as P, year as Y

LATE = BDAY = None
NIGHT = "rot90_d.mov"      # Jan 8 08:00 by the file; test_04 makes it the 01:00 clip
MORNING = "h_b.mov"        # Jan 6 09:30
J15 = "2031-01-15"


def projects() -> list[P.Project]:
    return P.load_all()


def setUpModule():
    global LATE, BDAY
    B.setup_library("all")
    P.create("late", "Late nights", "2031-01-01", "2031-12-31", show="all")
    LATE, moved = E.update_project("late", {"dayStartsAt": 4})
    assert moved == [] and LATE.day_starts_at == 4
    BDAY = P.create("bday", "Birthday to birthday", J15, "2032-01-14", show="all")


def picks(proj, month: str) -> list[str]:
    return [p["id"] for p in E.load(proj, month)["picks"]]


def files(proj) -> dict[str, bytes]:
    return {f.name: f.read_bytes() for f in sorted(proj.edits_dir.glob("20*.json"))}


def name_days(proj, month: str) -> dict[str, list[str]]:
    return {d["date"]: [c["name"] for c in d["clips"]] for d in L.month_view(proj, month)["days"] if d["clips"]}


class Projects(B.Case):
    def test_01_range_across_new_year(self):
        ms = BDAY.months()
        self.assertEqual((len(ms), ms[0], ms[-1]), (13, "2031-01", "2032-01"))
        self.assertEqual((BDAY.days("2031-01")[0], len(BDAY.days("2031-01"))), (J15, 17))
        self.assertEqual((BDAY.days("2032-01")[-1], len(BDAY.days("2032-01"))), ("2032-01-14", 14))
        self.assertEqual((len(BDAY.days("2031-02")), BDAY.days("2030-12"), BDAY.days("2032-02")), (28, [], []))
        tabs = BDAY.tab_names()                      # two Januaries: both say their year; the other tabs do not
        self.assertEqual((tabs["2031-01"], tabs["2032-01"], tabs["2031-02"], tabs["2031-12"]), ("Jan 2031", "Jan 2032", "Feb", "Dec"))
        self.assertEqual(set(B.PROJ.tab_names().values()), {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"})
        for day, want in (("2031-01-14", False), (J15, True), ("2031-12-31", True), ("2032-01-01", True), ("2032-01-14", True), ("2032-01-15", False)):
            self.assertEqual(BDAY.in_range(day), want, day)
        ov = L.months_overview(BDAY)
        self.assertEqual([m["month"] for m in ov], ms)
        self.assertEqual(ov[0], {"month": "2031-01", "label": "Jan", "tab": "Jan 2031", "files": 2, "target": 17})    # of January's 12 clips, the 20th and the 31st
        self.assertEqual(ov[-1], {"month": "2032-01", "label": "Jan", "tab": "Jan 2032", "files": 0, "target": 14})
        self.assertEqual([(m["files"], m["target"]) for m in ov[1:3]], [(1, 28), (1, 31)])
        self.assertEqual([(m["files"], m["target"], m["tab"]) for m in L.months_overview(B.PROJ)[:3]], [(12, 31, "Jan"), (1, 28, "Feb"), (1, 31, "Mar")])
        # the year document knows the project's months, not the calendar year's twelve
        doc = Y.normalise(BDAY, {"skip": ["2032-01", "2030-12", "2031-02", "2032-02"], "longClips": [{"id": "lc_a", "after": "2032-01"}, {"id": "lc_b", "after": "2030-12"}]})
        self.assertEqual((doc["skip"], [c["after"] for c in doc["longClips"]]), (["2031-02", "2032-01"], ["2032-01", "end"]))
        with self.assertRaisesRegex(ValueError, "at most 36 calendar months"):
            dataclasses.replace(BDAY, end=BDAY.end.replace(year=2034))

    def test_02_partial_month_shows_only_its_days_in_range(self):
        v = L.month_view(BDAY, "2031-01")
        self.assertEqual((v["days"][0]["date"], v["days"][0]["weekday"], len(v["days"]), v["target"], v["tab"], v["label"]), (J15, "Wed", 17, 17, "Jan 2031", "Jan"))
        self.assertEqual((v["total"], v["shown"]), (2, 2))
        self.assertEqual(name_days(BDAY, "2031-01"), {"2031-01-20": ["20310120_101500_ANA_1920x1080_V.MOV"], "2031-01-31": ["utc_i.mp4"]})   # the old importer's name says the 20th
        self.assertEqual(len(L.month_view(BDAY, "2032-01")["days"]), 14)
        self.assertEqual(L.month_view(BDAY, "2030-12")["days"], [], "a month outside the range has no days")
        self.assertEqual((len(L.month_view(B.PROJ, B.JAN)["days"]), L.month_view(B.PROJ, B.JAN)["total"]), (31, 12))
        # the target is the month's days in the range times the project's picks per day; 0 = the project has none.
        # The days themselves (what the ring and the day strip count) do not change with it.
        for ppd, jan, jan32, feb in ((0, 0, 0, 0), (1, 17, 14, 28), (3, 51, 42, 84)):
            p = dataclasses.replace(BDAY, picks_per_day=ppd)
            over = {m["month"]: m["target"] for m in L.months_overview(p)}
            self.assertEqual((L.month_view(p, "2031-01")["target"], over["2031-01"], over["2032-01"], over["2031-02"]), (jan, jan, jan32, feb), ppd)
            self.assertEqual((len(L.month_view(p, "2031-01")["days"]), len(over)), (17, 13))

    def test_03_picks_outside_the_range_are_set_aside_and_come_back(self):
        global BDAY
        doc = {"picks": [B.pick(MORNING, 3, pid="early"), B.pick("utc_i.mp4", 0, pid="in")], "hidden": ["v_a.mov"]}
        E.save(BDAY, "2031-01", doc)
        E.save(BDAY, "2031-03", {"picks": [B.pick("filetime_k.mp4", 0, pid="mar")]})
        ok, aside = L.split_picks(BDAY, "2031-01", E.load(BDAY, "2031-01")["picks"])
        self.assertEqual(([p["id"] for p in ok], aside), (["in"], [{"id": "early", "source": MORNING, "why": "outside"}]))
        self.assertEqual(L.pick_problem(BDAY, MORNING, "2031-02"), "moved", "another month is still 'moved', in range or not")
        before = files(BDAY)
        # narrowed so that March is no longer a month of the project: its list stays on disk, untouched
        BDAY, moved = E.update_project("bday", {"start": "2031-01-10", "end": "2031-02-20"})
        self.assertEqual((moved, BDAY.months(), files(BDAY)), ([], ["2031-01", "2031-02"], before))
        self.assertEqual(L.split_picks(BDAY, "2031-01", E.load(BDAY, "2031-01")["picks"])[1], [{"id": "early", "source": MORNING, "why": "outside"}])
        # widened to the whole of January: the pick is a normal pick again; nothing was rewritten to get there
        BDAY, moved = E.update_project("bday", {"start": "2031-01-01", "end": "2032-01-14"})
        ok, aside = L.split_picks(BDAY, "2031-01", E.load(BDAY, "2031-01")["picks"])
        self.assertEqual((moved, [p["id"] for p in ok], aside, files(BDAY)), ([], ["early", "in"], [], before))
        self.assertEqual((picks(BDAY, "2031-03"), E.load(BDAY, "2031-01")["hidden"]), (["mar"], ["v_a.mov"]))
        BDAY, _ = E.update_project("bday", {"start": J15})
        self.assertEqual(files(BDAY), before)

    def test_04_a_one_am_clip_under_a_four_am_day_start(self):
        """The camera's clock is corrected by 17 hours: 08:00 on Jan 8 becomes 01:00 on Jan 9. That is a wall-clock
        value like any other, so under a 4 am day start the clip still belongs to Jan 8 (the shift applies to
        overridden dates too)."""
        r = E.apply_overrides(projects, [NIGHT], shift=17 * 60)
        self.assertEqual(r["clips"], [{"id": NIGHT, "overrides": {"date": "2031-01-09", "time": "01:00:00"}, "date": "2031-01-09", "time": "01:00:00"}])
        e = K.get(NIGHT)
        self.assertEqual((B.PROJ.day_of(e), LATE.day_of(e), BDAY.day_of(e)), ("2031-01-09", "2031-01-08", "2031-01-09"))
        self.assertIn(NIGHT, name_days(B.PROJ, B.JAN)["2031-01-09"])
        self.assertEqual(name_days(LATE, B.JAN)["2031-01-08"], [NIGHT])
        c = next(c for d in L.month_view(LATE, B.JAN)["days"] for c in d["clips"] if c["name"] == NIGHT)
        self.assertEqual((c["date"], c["wallDate"], c["time"]), ("2031-01-08", "2031-01-09", "01:00:00"), "the card shows the real time under the project day's column")
        # filming order is the wall clock in every project: 01:00 on the 9th comes before 08:00 on the 9th
        self.assertEqual(name_days(B.PROJ, B.JAN)["2031-01-09"], [NIGHT, "rot180_e.mov"])
        # the boundary: 03:59:59 is still the day before, 04:00:00 is not; a midnight project never shifts
        for t, late in (("03:59:59", "2031-01-08"), ("04:00:00", "2031-01-09"), ("00:00:00", "2031-01-08"), ("23:59:59", "2031-01-09")):
            self.assertEqual((LATE.day_at("2031-01-09", t), B.PROJ.day_at("2031-01-09", t)), (late, "2031-01-09"), t)
            self.assertEqual(LATE.wall_date(late, t), "2031-01-09", f"wall_date is the inverse of day_at ({t})")
        self.assertEqual((LATE.day_at("2031-01-01", "02:00:00"), LATE.day_at("2032-01-01", "02:00:00")), ("2030-12-31", "2031-12-31"))

    def test_05_two_projects_are_isolated_and_a_catalog_change_moves_picks_in_both(self):
        """The same clip is picked in two projects. Saving one project's list never touches the other's; moving the
        clip to the first hour of February moves its picks in the midnight project and leaves them in January in the
        4 am one, where it is still Jan 31."""
        E.save(B.PROJ, B.JAN, {"picks": [B.pick(NIGHT, 2, pid="a1"), B.pick(MORNING, 0, pid="a2")], "hidden": [NIGHT]})
        E.save(LATE, B.JAN, {"picks": [B.pick(NIGHT, 5, pid="l1")]})
        self.assertEqual((picks(B.PROJ, B.JAN), picks(LATE, B.JAN)), (["a2", "a1"], ["l1"]))
        self.assertEqual(sorted(f.name for f in LATE.edits_dir.glob("20*.json")), ["2031-01.json"])
        late_before, bday_before = files(LATE), files(BDAY)
        r = E.apply_overrides(projects, [NIGHT], {"date": "2031-02-01"})       # 01:00 on Feb 1 by the clock
        self.assertEqual(r["moved"], [{"project": B.PID, "id": NIGHT, "from": B.JAN, "to": B.FEB, "picks": 1, "hidden": True},
                                      {"project": "bday", "id": NIGHT, "from": B.JAN, "to": B.FEB, "picks": 0, "hidden": False}])
        self.assertEqual((picks(B.PROJ, B.JAN), picks(B.PROJ, B.FEB), E.load(B.PROJ, B.FEB)["hidden"]), (["a2"], ["a1"], [NIGHT]))
        self.assertEqual((files(LATE), files(BDAY)), (late_before, bday_before), "in the 4 am project it is still Jan 31: nothing moved, nothing written")
        self.assertEqual(name_days(LATE, B.JAN)["2031-01-31"], ["utc_i.mp4", NIGHT])
        # two hours later it is 05:00 on Feb 1: past the day start, so now it moves in the 4 am project as well
        r2 = E.apply_overrides(projects, [NIGHT], shift=240)
        self.assertEqual(r2["moved"], [{"project": "late", "id": NIGHT, "from": B.JAN, "to": B.FEB, "picks": 1, "hidden": False}])
        self.assertEqual((picks(LATE, B.JAN), picks(LATE, B.FEB), picks(B.PROJ, B.FEB)), ([], ["l1"], ["a1"]))
        E.apply_overrides(projects, restore=r2["previous"])
        self.assertEqual((picks(LATE, B.JAN), picks(LATE, B.FEB)), (["l1"], []))
        # all or nothing: if the second project's list cannot be written, the first one's and the catalog are put back
        state = (files(B.PROJ), files(LATE), K.path().read_bytes(), dict(K.get(NIGHT)["overrides"]))
        real = E._save

        def failing(proj, month, doc, path):
            if proj.id == "late":
                raise OSError("disk full")
            return real(proj, month, doc, path)
        E._save = failing
        try:
            with self.assertRaisesRegex(OSError, "disk full"):
                E.apply_overrides(projects, [NIGHT], {"date": "2031-03-01", "time": "12:00:00"})
        finally:
            E._save = real
        self.assertEqual((files(B.PROJ), files(LATE), K.path().read_bytes(), dict(K.get(NIGHT)["overrides"])), state)

    def test_06_undo_puts_every_project_back(self):
        """Undo of the move in test_05 is one request with the overrides as they were before it."""
        r = E.apply_overrides(projects, restore={NIGHT: {"date": "2031-01-09", "time": "01:00:00"}})
        self.assertEqual(r["moved"], [{"project": B.PID, "id": NIGHT, "from": B.FEB, "to": B.JAN, "picks": 1, "hidden": True},
                                      {"project": "bday", "id": NIGHT, "from": B.FEB, "to": B.JAN, "picks": 0, "hidden": False}])
        self.assertEqual((picks(B.PROJ, B.JAN), picks(B.PROJ, B.FEB), E.load(B.PROJ, B.JAN)["hidden"], E.load(B.PROJ, B.FEB)["hidden"]),
                         (["a2", "a1"], [], [NIGHT], []))
        self.assertEqual((picks(LATE, B.JAN), picks(LATE, B.FEB)), (["l1"], []))
        self.assertEqual(LATE.day_of(K.get(NIGHT)), "2031-01-08")

    def test_07_a_date_set_from_the_editor_is_the_project_day(self):
        """The editor sends the day the clip is to count for; the catalog only ever stores the wall clock."""
        a = lambda proj, ids, patch, **kw: E.apply_overrides(projects, ids, patch, proj=proj, **kw)
        r = a(LATE, [NIGHT, MORNING], {"day": "2031-01-14"})      # 01:00 and 09:30: one is the 15th by the clock, one the 14th
        self.assertEqual(r["clips"], [{"id": NIGHT, "overrides": {"date": "2031-01-15", "time": "01:00:00"}, "date": "2031-01-15", "time": "01:00:00", "day": "2031-01-14"},
                                      {"id": MORNING, "overrides": {"date": "2031-01-14"}, "date": "2031-01-14", "time": "09:30:00", "day": "2031-01-14"}])
        self.assertEqual(name_days(LATE, B.JAN)["2031-01-14"], ["v_a.mov", MORNING, NIGHT])
        self.assertEqual(json.loads(K.path().read_text())["clips"][NIGHT]["overrides"], {"date": "2031-01-15", "time": "01:00:00"})
        self.assertEqual(B.PROJ.day_of(K.get(NIGHT)), "2031-01-15", "the midnight project sees the wall clock")
        # the same request from the midnight project means the 14th by the clock, which the 4 am project calls the 13th
        r2 = a(B.PROJ, [NIGHT], {"day": "2031-01-14"})
        self.assertEqual((r2["clips"][0]["date"], r2["clips"][0]["day"], LATE.day_of(K.get(NIGHT))), ("2031-01-14", "2031-01-14", "2031-01-13"))
        # day and time in one change: the date follows from the new time
        for t, wall in (("03:59:59", "2031-01-21"), ("04:00:00", "2031-01-20"), ("23:00:00", "2031-01-20")):
            c = a(LATE, [NIGHT], {"day": "2031-01-20", "time": t})["clips"][0]
            self.assertEqual((c["date"], c["time"], c["day"]), (wall, t, "2031-01-20"), t)
        # a day that is the file's own date and time again leaves no override behind
        c = a(LATE, [MORNING], {"day": "2031-01-06"})["clips"][0]
        self.assertEqual((c["overrides"], c["day"]), ({}, "2031-01-06"))
        # the last day of January for a 01:00 clip is February 1 by the clock: it stays in the 4 am project's January
        # and moves to February in the two projects whose day starts at midnight
        r3 = a(LATE, [NIGHT], {"day": "2031-01-31", "time": "01:00:00"})
        self.assertEqual((r3["clips"][0]["date"], [(m["project"], m["to"]) for m in r3["moved"]]), ("2031-02-01", [(B.PID, B.FEB), ("bday", B.FEB)]))
        self.assertEqual((picks(LATE, B.JAN), picks(B.PROJ, B.FEB)), (["l1"], ["a1"]))
        # undo
        E.apply_overrides(projects, restore=r3["previous"])
        self.assertEqual((picks(B.PROJ, B.JAN), picks(B.PROJ, B.FEB), picks(LATE, B.JAN)), (["a2", "a1"], [], ["l1"]))
        E.apply_overrides(projects, restore={NIGHT: {"date": "2031-01-09", "time": "01:00:00"}})
        for kw, msg in ((dict(proj=None, ids=[NIGHT], patch={"day": "2031-01-14"}), "day needs a project"),
                        (dict(proj=LATE, ids=[NIGHT], patch={"day": "2031-01-14", "date": "2031-01-14"}), "give day or date, not both"),
                        (dict(proj=LATE, ids=[NIGHT], patch={"day": "2031-02-30"}), "day must be YYYY-MM-DD"),
                        (dict(proj=LATE, ids=[NIGHT], patch={"day": 20310114}), "day must be YYYY-MM-DD")):
            with self.assertRaisesRegex(ValueError, msg):
                E.apply_overrides(projects, kw["ids"], kw["patch"], proj=kw["proj"])
        self.assertEqual(K.get(NIGHT)["overrides"], {"date": "2031-01-09", "time": "01:00:00"}, "a rejected request changes nothing")

    def test_08_changing_the_day_start_moves_that_projects_picks_only(self):
        """utc_i.mp4 is 22:30 on Jan 31; with NIGHT at 01:00 on Feb 1, the 4 am project has both on Jan 31. Setting
        its day start to midnight makes NIGHT a February clip there, and its pick follows. No other project and
        nothing in the catalog changes."""
        global LATE
        E.apply_overrides(projects, [NIGHT], {"date": "2031-02-01"})
        self.assertEqual((picks(LATE, B.JAN), picks(B.PROJ, B.FEB)), (["l1"], ["a1"]))
        other, cat = (files(B.PROJ), files(BDAY)), K.path().read_bytes()
        LATE, moved = E.update_project("late", {"dayStartsAt": 0})
        self.assertEqual(moved, [{"project": "late", "id": NIGHT, "from": B.JAN, "to": B.FEB, "picks": 1, "hidden": False}])
        self.assertEqual((picks(LATE, B.JAN), picks(LATE, B.FEB), LATE.day_starts_at, P.load("late").day_starts_at), ([], ["l1"], 0, 0))
        self.assertEqual(((files(B.PROJ), files(BDAY)), K.path().read_bytes()), (other, cat))
        # if the lists cannot be written, project.json is put back: the hour and the picks never disagree
        raw, lists = LATE.file.read_bytes(), files(LATE)
        real = E._save

        def failing(*a):
            raise OSError("disk full")
        E._save = failing
        try:
            with self.assertRaisesRegex(OSError, "disk full"):
                E.update_project("late", {"dayStartsAt": 4, "name": "Never"})
        finally:
            E._save = real
        self.assertEqual((LATE.file.read_bytes(), files(LATE), P.load("late").name), (raw, lists, "Late nights"))
        LATE, moved = E.update_project("late", {"dayStartsAt": 4})
        self.assertEqual(([(m["from"], m["to"], m["picks"]) for m in moved], picks(LATE, B.JAN), picks(LATE, B.FEB)), ([(B.FEB, B.JAN, 1)], ["l1"], []))
        self.assertEqual(E.update_project("late", {"dayStartsAt": 4})[1], [], "no change: nothing moves")
        # a stale browser copy of the 4 am project's February must not bring back a pick that lives in January there
        E.save(LATE, B.FEB, {"picks": [B.pick(NIGHT, 5, pid="l1"), B.pick("feb_j.mov", 0, pid="l2")]})
        self.assertEqual((picks(LATE, B.FEB), picks(LATE, B.JAN)), (["l2"], ["l1"]))

    def test_09_a_scan_reads_the_project_list_when_it_saves(self):
        """A project made after the others is part of the next catalog change (the list is a function, read with the
        lock held). A project with a broken file stops such a change before anything is written, and a failure while
        it runs puts the catalog back in memory as well as on disk."""
        P.create("trip", "Trip", "2031-01-01", "2031-02-28", show="all")
        trip = P.load("trip")
        E.save(trip, B.FEB, {"picks": [B.pick(NIGHT, 0, pid="t1")]})
        r = E.apply_overrides(projects, restore={NIGHT: {"date": "2031-01-09", "time": "01:00:00"}})
        self.assertEqual([(m["project"], m["from"], m["to"], m["picks"]) for m in r["moved"]],
                         [(B.PID, B.FEB, B.JAN, 1), ("bday", B.FEB, B.JAN, 0), ("trip", B.FEB, B.JAN, 1)])
        self.assertEqual((picks(trip, B.JAN), picks(trip, B.FEB)), (["t1"], []))
        self.assertEqual(K.scan(projects)["new"], 0)
        state = (K.path().read_bytes(), json.dumps(K.entries(True), sort_keys=True), files(B.PROJ), files(trip))
        (trip.dir / "project.json.aside").write_bytes(trip.file.read_bytes())
        trip.file.write_text("{broken")
        try:
            with self.assertRaisesRegex(ValueError, "trip"):
                E.apply_overrides(projects, [NIGHT], {"date": "2031-02-01"})
            with self.assertRaisesRegex(ValueError, "trip"):
                K.scan(projects)
        finally:
            (trip.dir / "project.json.aside").replace(trip.file)
        real = E._save

        def failing(*a):
            raise OSError("disk full")
        E._save = failing
        try:
            with self.assertRaisesRegex(OSError, "disk full"):
                K._moving(projects, lambda: K.get(NIGHT)["overrides"].update(date="2031-02-01"))
        finally:
            E._save = real
        self.assertEqual((K.path().read_bytes(), json.dumps(K.entries(True), sort_keys=True), files(B.PROJ), files(trip)), state)

    def test_10_dates_at_the_ends_of_the_calendar_are_refused_not_crashes(self):
        with self.assertRaisesRegex(ValueError, "day is out of range"):
            E.apply_overrides(projects, [NIGHT], {"day": "9999-12-31", "time": "01:00:00"}, proj=LATE)
        with self.assertRaisesRegex(ValueError, "shift moves the date out of range"):
            E.apply_overrides(projects, [NIGHT], {"date": "9999-12-31"}, shift=24 * 60)
        self.assertEqual(E.apply_overrides(projects, [NIGHT], {"day": "9999-12-31", "time": "05:00:00"}, proj=LATE)["clips"][0]["date"], "9999-12-31")
        E.apply_overrides(projects, [NIGHT], {"date": "0001-01-01", "time": "01:00:00"})
        self.assertEqual((LATE.day_of(K.get(NIGHT)), LATE.month_of(K.get(NIGHT))), ("0001-01-01", "0001-01"), "no day before the first: it stays")
        E.update_project("late", {"dayStartsAt": 5})
        E.update_project("late", {"dayStartsAt": 4})
        E.apply_overrides(projects, restore={NIGHT: {"date": "2031-01-09", "time": "01:00:00"}})
        self.assertEqual(K.get(NIGHT)["overrides"], {"date": "2031-01-09", "time": "01:00:00"})

    def test_11_a_duplicate_is_whole_separate_and_part_of_the_next_catalog_change(self):
        """Duplicating copies project.json (under a new id and name), the edit lists, long clips, year document,
        suggestion opt-in and music; not the renders, not the history. The copy is then a project like any other:
        saving into it leaves the source alone, and a catalog change moves picks in both. A copy that fails leaves
        nothing behind."""
        import shutil
        self.assertEqual([P.slug(n) for n in ("Italy trip 2027!", "  Été à Paris ", "---", "", "x" * 60, "a" * 39 + " b")],
                         ["italy-trip-2027", "t-paris", "project", "project", "x" * 40, "a" * 39])
        E.save(LATE, B.FEB, {"picks": [B.pick(MORNING, 3, pid="l2")]})            # set aside there (a January clip), copied all the same
        (LATE.edits_dir / "long-clips.json").write_text('{"clips": []}')
        (LATE.edits_dir / "year.json").write_text('{"skip": ["2031-03"]}')
        (LATE.optin_file).write_text('["2031-01"]')
        (LATE.music_dir / "song.mp3").write_bytes(b"not really")
        (LATE.renders_dir / "2031-01.mp4").write_bytes(b"a render")
        self.assertTrue(any(LATE.history_dir.iterdir()), "the source has history")
        src_tree = {str(f.relative_to(LATE.dir)): f.read_bytes() for f in sorted(LATE.dir.rglob("*")) if f.is_file()}
        ids = lambda: sorted(d.name for d in C.PROJECTS_DIR.iterdir())
        before = ids()
        try:
            for bad, err, msg in ((("nope", None, "x"), KeyError, ""), (("late", "bday", "x"), ValueError, "already a project 'bday'"),
                                  (("late", "Bad", "x"), ValueError, "bad project id"), (("late", None, " "), ValueError, "name must be text")):
                with self.assertRaisesRegex(err, msg):
                    E.duplicate_project(*bad)
            real = P._write_json

            def failing(*a):
                raise OSError("disk full")
            P._write_json = failing
            try:
                with self.assertRaisesRegex(OSError, "disk full"):
                    E.duplicate_project("late", None, "Late nights copy")
            finally:
                P._write_json = real
            self.assertEqual(ids(), before, "nothing is left of a copy that failed, hidden or not")

            cp = E.duplicate_project("late", None, "Late nights copy")
            self.assertEqual((cp.id, cp.name, cp, [p.id for p in projects()]),
                             ("late-nights-copy", "Late nights copy", P.load("late-nights-copy"), [B.PID, "bday", "late", "late-nights-copy", "trip"]))
            self.assertEqual(json.loads(cp.file.read_text()), {**json.loads(LATE.file.read_text()), "id": cp.id, "name": cp.name})
            self.assertEqual((cp.day_starts_at, cp.start, cp.end, cp.show), (4, LATE.start, LATE.end, "all"))
            tree = {str(f.relative_to(cp.dir)): f.read_bytes() for f in sorted(cp.dir.rglob("*")) if f.is_file()}
            want = {k: v for k, v in src_tree.items() if not k.startswith(("renders/", "edits/.history/")) and k != "project.json"}
            self.assertEqual({k: v for k, v in tree.items() if k != "project.json"}, want)
            # (the lists of months outside the range, left by test_10, wait in the copy as they do in the source)
            self.assertEqual(sorted(want), ["edits/0001-01.json", "edits/2031-01.json", "edits/2031-02.json", "edits/9999-12.json", "edits/long-clips.json",
                                            "edits/suggest-optin.json", "edits/year.json", "music/song.mp3"])
            self.assertTrue(cp.history_dir.is_dir() and cp.clips_dir.is_dir())
            self.assertEqual((picks(cp, B.JAN), picks(cp, B.FEB)), (picks(LATE, B.JAN), picks(LATE, B.FEB)))
            self.assertEqual(E.duplicate_project("late", None, "Late nights copy").id, "late-nights-copy-2")
            # separate: a save in the copy leaves the source's bytes alone, and the other way round
            late_before, cp_before = files(LATE), files(cp)
            E.save(cp, B.JAN, {"picks": [B.pick(NIGHT, 9, pid="c9")]})
            self.assertEqual((files(LATE), picks(cp, B.JAN)), (late_before, ["c9"]))
            E.save(LATE, B.MAR, {"picks": []})
            self.assertNotIn("2031-03.json", files(cp))
            # and a project like any other: 05:00 on Feb 1 is past both day starts, so the clip's picks move in both
            E.save(cp, B.JAN, json.loads(cp_before["2031-01.json"]))
            r = E.apply_overrides(projects, [NIGHT], {"date": "2031-02-01", "time": "05:00:00"})
            self.assertEqual([(m["project"], m["from"], m["to"], m["picks"]) for m in r["moved"] if m["project"].startswith("late")],
                             [("late", B.JAN, B.FEB, 1), ("late-nights-copy", B.JAN, B.FEB, 1), ("late-nights-copy-2", B.JAN, B.FEB, 1)])
            self.assertEqual((picks(cp, B.JAN), picks(LATE, B.JAN)), ([], []))
            E.apply_overrides(projects, restore=r["previous"])
            self.assertEqual((picks(cp, B.JAN), picks(LATE, B.JAN)), (["l1"], ["l1"]))
        finally:
            for pid in set(ids()) - set(before):
                shutil.rmtree(C.PROJECTS_DIR / pid, ignore_errors=True)

    def test_12_restart_during_month_move(self):
        """Stop a writer after each replacement, including just before commit. Recover without a history snapshot."""
        import signal, subprocess, sys
        proj = P.create("interrupted", "Interrupted", "2031-01-01", "2031-02-28")
        E.save(proj, B.JAN, {"picks": []})
        E.save(proj, B.JAN, {"picks": [B.pick(MORNING, 4, pid="latest")], "hidden": [MORNING]})
        original = files(proj), K.path().read_bytes()
        crash = """
from tests import base as B
from osad import edits as E, project as P
import os, signal, sys
replace = os.replace
def interrupt(a, b):
    replace(a, b)
    if b.name == sys.argv[1]:
        os.kill(os.getpid(), signal.SIGKILL)
os.replace = interrupt
E.apply_overrides([P.load("interrupted")], ["h_b.mov"], {"date": "2031-02-01"})
"""
        for target in ("2031-01.json", "2031-02.json", "catalog.json"):
            child = subprocess.run([sys.executable, "-c", crash, target], timeout=15, cwd=C.APP_DIR)
            self.assertEqual(child.returncode, -signal.SIGKILL)
            self.assertEqual(picks(proj, B.JAN), [], "interruption must happen after the original was replaced")
            from osad import transaction
            transaction.recover()
            self.assertEqual(files(proj), original[0], target)
            self.assertEqual(K.path().read_bytes(), original[1], target)
        E.apply_overrides([proj], [MORNING], {"date": "2031-02-01"})
        transaction.recover()
        self.assertEqual(picks(proj, B.FEB), ["latest"])


class Safeguards(B.Case):
    def server(self):
        from .test_server import start_server, stop_server, call
        proc, base, log = start_server(C.DATA / "restart.log", {"OSAD_TRY_CLIPS": str(B.SOURCE)})
        self.addCleanup(stop_server, proc, log)
        return lambda method, path, body=None: call(method, path, body, base=base)[:2]

    def split(self, pid):
        from osad import longclips
        proj = P.create(pid, pid, "2031-01-01", "2031-02-28")
        longclips.save(proj, {"clips": [{"source": MORNING, "id": "whole", "frames": 60}]})
        Y.save(proj, {"longClips": [{"id": "whole", "after": "end"}]})
        pair = {"revision": E.file_revision(proj.year_file),
                "longClips": [{"id": name, "after": "end"} for name in ("whole", "second")],
                "pairedLong": {"revision": E.file_revision(proj.long_clips_file),
                               "clips": [{"source": MORNING, "id": "whole", "frames": 30},
                                         {"source": MORNING, "id": "second", "inFrame": 30, "frames": 30}]}}
        return proj, pair, (proj.long_clips_file.read_bytes(), proj.year_file.read_bytes())

    def test_split_second_write_fails(self):
        import os
        from unittest.mock import patch
        from osad import server
        proj, pair, original = self.split("failed")
        replace = os.replace

        def fail_year(src, dst):
            if dst == proj.year_file:
                self.assertNotEqual(proj.long_clips_file.read_bytes(), original[0])
                raise OSError("second write failed")
            replace(src, dst)

        with patch.object(os, "replace", fail_year), self.assertRaisesRegex(OSError, "second write failed"):
            server._paired_response(proj, pair, False)
        self.assertEqual((proj.long_clips_file.read_bytes(), proj.year_file.read_bytes()), original)

    def test_split_restart_after_first_write(self):
        import signal, subprocess, sys
        proj, pair, original = self.split("killed")
        crash = """
from tests import base as B
from osad import project, server
import json, os, signal, sys
proj = project.load("killed")
replace = os.replace
def interrupt(src, dst):
    replace(src, dst)
    if dst == proj.long_clips_file:
        os.kill(os.getpid(), signal.SIGKILL)
os.replace = interrupt
server._paired_response(proj, json.loads(sys.argv[1]), False)
"""
        child = subprocess.run([sys.executable, "-c", crash, json.dumps(pair)], timeout=15, cwd=C.APP_DIR)
        self.assertEqual(child.returncode, -signal.SIGKILL)
        self.assertNotEqual(proj.long_clips_file.read_bytes(), original[0])
        self.assertEqual(proj.year_file.read_bytes(), original[1])
        api = self.server()
        self.assertEqual((proj.long_clips_file.read_bytes(), proj.year_file.read_bytes()), original)
        self.assertEqual([c["frames"] for c in api("GET", "/api/p/killed/longclips")[1]["clips"]], [60])
        self.assertEqual([c["id"] for c in api("GET", "/api/p/killed/year")[1]["longClips"]], ["whole"])

    def test_busy_previews(self):
        import asyncio, threading
        from unittest.mock import patch
        from .test_server import wait_for
        from osad import server
        # The sole request is Settings > Storage. Hold one real worker at a time.
        preview = C.PROXY_DIR / "other.mov.123.mp4"
        for queue, module, work in ((server.proxyq, server.M, "make_proxy"), (server.suggestq, server.SG, "analyse")):
            with self.subTest(worker=work), patch.object(server, "_requests", 1):
                entered, release = threading.Event(), threading.Event()

                def hold(clip, entered=entered, release=release):
                    entered.set()
                    release.wait(10)

                preview.write_bytes(b"preview")
                with patch.object(module, work, hold):
                    queue.submit_month(B.PID, B.JAN, [MORNING])
                    try:
                        self.assertTrue(entered.wait(5))
                        response = asyncio.run(server._maintain(server._clear, "previews"))
                        self.assertEqual(response.status_code, 409)
                        self.assertEqual(preview.read_bytes(), b"preview")
                    finally:
                        release.set()
                        wait_for(lambda queue=queue: not queue.status(B.PID, B.JAN)["active"], work)
                self.assertEqual(asyncio.run(server._maintain(server._clear, "previews")).status_code, 200)
                self.assertFalse(preview.exists())

    def test_deleted_id_after_restart(self):
        from .test_server import stop_server, start_server, call
        body = {"name": "Holiday", "start": "2031-01-01", "end": "2031-02-28"}
        P.create("holiday", **body)
        proc, base, log = start_server(C.DATA / "delete.log", {"OSAD_TRY_CLIPS": str(B.SOURCE)})
        try:
            url = "/api/p/holiday/trash"
            confirm = call("GET", url, base=base)[1]
            self.assertEqual(call("POST", url, confirm, base=base)[0], 200)
            self.assertTrue((C.DATA / ".test-trash" / "holiday" / "project.json").is_file())
        finally:
            stop_server(proc, log)
        api = self.server()
        with self.subTest(id="explicit"):
            self.assertEqual(api("POST", "/api/projects", dict(body, id="holiday"))[0], 400)
        with self.subTest(id="automatic"):
            self.assertEqual(api("POST", "/api/projects", body)[1]["id"], "holiday-2")
        self.assertEqual(api("PUT", "/api/p/holiday/edits/2031-01", {"picks": [B.pick(MORNING, 0)]})[0], 404)
        self.assertFalse((C.PROJECTS_DIR / "holiday").exists())

    def test_restore_after_month_move(self):
        from osad import versions
        proj = P.create("history", "History", "2031-01-01", "2031-02-28")
        E.save(proj, B.JAN, {"picks": [B.pick("rot270_c.mov", 0, pid="moves"), B.pick("v_a.mov", 2, pid="stays")]})
        moved = E.apply_overrides([proj], ["rot270_c.mov"], {"date": "2031-02-02"})
        self.addCleanup(E.apply_overrides, [proj], restore=moved["previous"])
        E.save(proj, B.JAN, {"picks": []})
        listing = versions.history(proj, B.JAN)
        restored = versions.history(proj, B.JAN, {"revision": listing["revision"], "id": listing["versions"][-1]["id"]})
        # The tab displays the restore response before the normal save can filter it again.
        self.assertEqual([p["id"] for p in restored["doc"]["picks"]], ["stays"])
        self.assertEqual(restored["setAside"], {})
        E.save(proj, B.JAN, restored["doc"])
        self.assertEqual((picks(proj, B.JAN), picks(proj, B.FEB)), (["stays"], ["moves"]))
