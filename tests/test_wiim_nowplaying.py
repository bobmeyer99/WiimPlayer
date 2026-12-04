import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wiim_api  # noqa: E402
import wiim_nowplaying  # noqa: E402


def T(title="", artist="", album=""):
    return {"TITLE": title, "ARTIST": artist, "ALBUM": album}


# ---- the pure label planning ------------------------------------------------
def test_first_song_fills_slot_one_and_leaves_empty_lines_at_none():
    slots, names, edited = wiim_api.plan_labels(T("Song", "Band", ""), {}, {})
    assert slots == {"TITLE": 1, "ARTIST": 1, "ALBUM": 0}
    assert names["TITLE"][1] == "Song" and names["ARTIST"][1] == "Band"
    assert sorted(edited) == ["ARTIST", "TITLE"]


def test_same_song_changes_nothing():
    slots, names, _ = wiim_api.plan_labels(T("Song", "Band"), {}, {})
    slots2, names2, edited = wiim_api.plan_labels(T("Song", "Band"), slots, names)
    assert edited == [] and slots2 == slots and names2 == names


def test_new_song_goes_into_the_other_slot_so_the_value_changes():
    slots, names, _ = wiim_api.plan_labels(T("One", "Band"), {}, {})
    slots, names, edited = wiim_api.plan_labels(T("Two", "Band"), slots, names)
    assert edited == ["TITLE"]                     # the artist did not change
    assert slots["TITLE"] == 2 and names["TITLE"][2] == "Two" and names["TITLE"][1] == "One"
    assert slots["ARTIST"] == 1
    slots, names, edited = wiim_api.plan_labels(T("Three", "Band"), slots, names)
    assert slots["TITLE"] == 1 and names["TITLE"][1] == "Three"


def test_nothing_playing_shows_none_without_resending_labels():
    slots, names, _ = wiim_api.plan_labels(T("Song", "Band", "Rec"), {}, {})
    slots, names, edited = wiim_api.plan_labels(T(), slots, names)
    assert slots == {"TITLE": 0, "ARTIST": 0, "ALBUM": 0} and edited == []
    # the same song coming back is shown again (the label is resent)
    slots, names, edited = wiim_api.plan_labels(T("Song", "Band", "Rec"), slots, names)
    assert sorted(edited) == ["ALBUM", "ARTIST", "TITLE"] and slots["TITLE"] == 1


def test_np_editor_shape_matches_the_profile():
    ed = wiim_api.np_editor("wiim_np_title", {1: "Song", 2: "Other"})
    assert ed == {"id": "wiim_np_title", "ranges": [{"uom": "25", "subset": "0,1,2", "names": {
        "0": "None", "1": "Song", "2": "Other"}}]}
    blank = wiim_api.np_editor("wiim_np_album", None)
    assert blank["ranges"][0]["names"] == {"0": "None", "1": "-", "2": "-"}
    assert {drv: ed for drv, ed in wiim_api.NP_FIELDS} == {
        "TITLE": "wiim_np_title", "ARTIST": "wiim_np_artist", "ALBUM": "wiim_np_album"}


# ---- characters the screen mangles (live test of 1.1.1: '&' showed as '&amp;amp;') ----
def test_label_safe_replaces_ampersand_and_angle_brackets():
    assert wiim_api.label_safe("JUSTICE, TAME IMPALA, SZA & KG & LW") == "JUSTICE, TAME IMPALA, SZA and KG and LW"
    assert wiim_api.label_safe("Ex`s & Oh`s") == "Ex`s and Oh`s"
    assert wiim_api.label_safe("Rock&Roll") == "Rock and Roll"
    assert wiim_api.label_safe("<b>x</b>") == "(b)x(/b)"
    assert wiim_api.label_safe("Plain text, 100% (ok)") == "Plain text, 100% (ok)"
    assert wiim_api.label_safe(None) == "" and wiim_api.label_safe("   ") == ""


def test_ampersand_never_reaches_the_label_text():
    slots, names, edited = wiim_api.plan_labels(T("Song", "A & B & C"), {}, {})
    assert names["ARTIST"][1] == "A and B and C"
    assert "&" not in wiim_api.np_editor("wiim_np_artist", names["ARTIST"])["ranges"][0]["names"]["1"]
    # the same artist again is recognised as unchanged (no needless label resend)
    slots2, names2, edited2 = wiim_api.plan_labels(T("Song", "A & B & C"), slots, names)
    assert edited2 == []


# ---- how the node is attached (live test of 1.1.0: the system refused it as a child of the WiiM node) ----
def test_now_playing_node_is_attached_to_the_controller_not_the_wiim_node(monkeypatch):
    made = []

    class FakeNP:
        def __init__(self, poly, primary, address, name, player=None):
            made.append((primary, address, name))

    monkeypatch.setattr(wiim_nowplaying, "NowPlaying", FakeNP)

    class P:
        added = []

        def getValidAddress(self, a):
            return a

        def getValidName(self, n):
            return n

        def addNode(self, n):
            self.added.append(n)

    class C:
        poly = P()
        address = "ctl"

    class N:
        address = "w9cb8b43663d6"
        np_node = None

    node = N()
    wiim_api.add_now_playing(C(), node, "w9cb8b43663d6", "WiiM Pro Plus-63D6")
    # primary is the controller's address ("ctl"), the same one the WiiM node itself uses
    assert made == [("ctl", "n9cb8b43663d6", "WiiM Pro Plus-63D6 Now Playing")]
    assert node.np_node is not None and len(C.poly.added) == 1


def test_a_failure_adding_the_now_playing_node_never_breaks_the_wiim_node(monkeypatch):
    class Boom:
        def __init__(self, *a, **k):
            raise RuntimeError("refused")
    monkeypatch.setattr(wiim_nowplaying, "NowPlaying", Boom)

    class P:
        def getValidAddress(self, a):
            return a

        def getValidName(self, n):
            return n

    class C:
        poly = P()
        address = "ctl"

    class N:
        address = "wabc"
        np_node = None

    node = N()
    wiim_api.add_now_playing(C(), node, "wabc", "WiiM")   # must not raise
    assert node.np_node is None


# ---- the node itself, with a fake system -------------------------------------
class FakePoly:
    def __init__(self, fail=0):
        self.sent = []
        self.fail = fail

    def updateJsonProfile(self, profile, opts=None):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("profile update failed")
        self.sent.append(profile)


def make_node(poly):
    node = object.__new__(wiim_nowplaying.NowPlaying)
    node._init_state()
    node.poly = poly
    node.name = "Test Now Playing"
    node.drivers_set = []

    def fake_set(driver, value, report=True, force=False, uom=None, text=None):
        node.drivers_set.append((driver, value, force, text))
    node.setDriver = fake_set
    return node


def finish(node):
    if node._thread is not None:
        node._thread.join(timeout=5)


def test_node_sends_labels_then_switches_the_values():
    poly = FakePoly()
    node = make_node(poly)
    node.update(1, "Song", "Band", "")
    finish(node)
    assert len(poly.sent) == 1                      # one resend covers both changed lines
    ids = sorted(e["id"] for e in poly.sent[0]["editors"])
    assert ids == ["wiim_np_artist", "wiim_np_title"]
    got = {(d, v, text) for d, v, force, text in node.drivers_set if d != "ST"}
    assert ("TITLE", 1, "Song") in got and ("ARTIST", 1, "Band") in got and ("ALBUM", 0, None) in got
    assert ("ST", 1, True, None) in node.drivers_set   # the first Playback value is forced (see below)


def test_node_shows_a_song_with_an_ampersand_as_and():
    poly = FakePoly()
    node = make_node(poly)
    node.update(1, "Flower in a Hurricane", "JUSTICE, TAME IMPALA, SZA & KG & LW", "")
    finish(node)
    artist = poly.sent[0]["editors"]
    names = [e for e in artist if e["id"] == "wiim_np_artist"][0]["ranges"][0]["names"]
    assert names["1"] == "JUSTICE, TAME IMPALA, SZA and KG and LW"
    shown = [t for d, v, f, t in node.drivers_set if d == "ARTIST"]
    assert shown == ["JUSTICE, TAME IMPALA, SZA and KG and LW"]
    assert not any("&" in (t or "") for d, v, f, t in node.drivers_set)


def test_playback_is_sent_again_on_the_first_few_reads_then_only_when_it_changes():
    # Live test of 1.1.1: the first Playback value was lost while the system was still saving the
    # new node, and the normal 'no change' check then never sent it again (screen: Stopped).
    node = make_node(FakePoly())
    for _ in range(wiim_nowplaying.ST_RESEND + 2):
        node.update(1, "", "", "")
        finish(node)
    forced = [f for d, v, f, t in node.drivers_set if d == "ST"]
    assert forced == [True] * wiim_nowplaying.ST_RESEND + [False] * 2
    assert all(v == 1 for d, v, f, t in node.drivers_set if d == "ST")


def test_node_does_nothing_when_the_song_has_not_changed():
    poly = FakePoly()
    node = make_node(poly)
    node.update(1, "Song", "Band", "Rec")
    finish(node)
    node.update(1, "Song", "Band", "Rec")
    finish(node)
    assert len(poly.sent) == 1


def test_node_alternates_slots_on_the_next_song():
    poly = FakePoly()
    node = make_node(poly)
    node.update(1, "One", "Band", "")
    finish(node)
    node.update(1, "Two", "Band", "")
    finish(node)
    assert len(poly.sent) == 2
    assert [e["id"] for e in poly.sent[1]["editors"]] == ["wiim_np_title"]
    assert [v for d, v, f, t in node.drivers_set if d == "TITLE"] == [1, 2]


def test_node_retries_after_a_failed_label_update():
    poly = FakePoly(fail=1)
    node = make_node(poly)
    node.update(1, "Song", "Band", "")
    finish(node)
    assert poly.sent == [] and not [x for x in node.drivers_set if x[0] == "TITLE"]
    node.update(1, "Song", "Band", "")             # next status read, same song: tried again
    finish(node)
    assert len(poly.sent) == 1
    assert ("TITLE", 1, True, "Song") in node.drivers_set


def test_node_clears_to_none_when_playback_stops():
    poly = FakePoly()
    node = make_node(poly)
    node.update(1, "Song", "Band", "Rec")
    finish(node)
    node.update(0, "", "", "")
    finish(node)
    assert len(poly.sent) == 1                      # no label resend needed to show None
    last = {d: v for d, v, f, t in node.drivers_set}
    assert last["TITLE"] == 0 and last["ARTIST"] == 0 and last["ALBUM"] == 0 and last["ST"] == 0
