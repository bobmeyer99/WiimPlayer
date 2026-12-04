import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wiim_api  # noqa: E402


def test_decode_hex():
    assert wiim_api.decode_hex("556E6B6E6F776E") == "Unknown"
    assert wiim_api.decode_hex("") == ""
    assert wiim_api.decode_hex(None) == ""
    assert wiim_api.decode_hex("Hello there") == "Hello there"
    url = "https://ice1.somafm.com/groovesalad-128-mp3"
    assert wiim_api.decode_hex(url.encode().hex()) == url


def test_state_and_input_mapping():
    assert wiim_api.state_index("play") == 1
    assert wiim_api.state_index("pause") == 2
    assert wiim_api.state_index("load") == 3
    assert wiim_api.state_index("stop") == 0
    assert wiim_api.state_index("none") == 0
    assert wiim_api.input_index("43") == 2
    assert wiim_api.input_index("40") == 1
    assert wiim_api.input_index("41") == 3
    assert wiim_api.input_index("10") == 0
    assert wiim_api.input_index("-1") == 0
    assert wiim_api.input_index("99") == 4


def test_parse_status_idle_real_sample():
    raw = {"type": "0", "ch": "0", "mode": "-1", "loop": "4", "eq": "0", "vendor": "",
           "status": "none", "curpos": "0", "offset_pts": "0", "totlen": "0",
           "Title": "556E6B6E6F776E", "Artist": "556E6B6E6F776E", "Album": "556E6B6E6F776E",
           "alarmflag": "0", "plicount": "0", "plicurr": "0", "vol": "31", "mute": "0"}
    st = wiim_api.parse_status(raw)
    assert st == {"state": 0, "volume": 31, "mute": 0, "input": 0, "track": "",
                  "title": "", "artist": "", "album": ""}


def test_parse_status_playing_with_artist():
    raw = {"mode": "43", "status": "play", "vol": "250", "mute": "1",
           "Title": "Song".encode().hex(), "Artist": "Band".encode().hex()}
    st = wiim_api.parse_status(raw)
    assert st["state"] == 1 and st["input"] == 2 and st["mute"] == 1
    assert st["volume"] == 100
    assert st["track"] == "Band - Song"


def test_parse_status_returns_title_artist_album_separately():
    raw = {"status": "play", "vol": "20", "mute": "0", "mode": "10",
           "Title": "Song".encode().hex(), "Artist": "Band".encode().hex(),
           "Album": "The Record".encode().hex()}
    st = wiim_api.parse_status(raw)
    assert (st["title"], st["artist"], st["album"]) == ("Song", "Band", "The Record")
    only_title = wiim_api.parse_status({"status": "play", "Title": "Radio One", "Artist": "556E6B6E6F776E"})
    assert (only_title["title"], only_title["artist"], only_title["album"]) == ("Radio One", "", "")
    assert only_title["track"] == "Radio One"


def test_clean_text_caps_and_ignores_unknown():
    assert wiim_api.clean_text(None) == ""
    assert wiim_api.clean_text("  ") == ""
    assert wiim_api.clean_text("unknown") == ""
    assert len(wiim_api.clean_text("x" * 500)) == wiim_api.NP_TEXT_MAX


def test_clean_text_turns_web_page_codes_back_into_characters():
    # Seen on the live WiiM: the title arrived as "Ex`s &amp; Oh`s".
    assert wiim_api.clean_text("Ex`s &amp; Oh`s") == "Ex`s & Oh`s"
    assert wiim_api.clean_text("Ex`s &amp; Oh`s".encode().hex()) == "Ex`s & Oh`s"
    assert wiim_api.clean_text("Rock &quot;n&quot; Roll &#39;99") == "Rock \"n\" Roll '99"
    assert wiim_api.clean_text("Plain text") == "Plain text"
    st = wiim_api.parse_status({"status": "play", "Title": "Ex`s &amp; Oh`s", "Artist": "Elle King"})
    assert st["title"] == "Ex`s & Oh`s" and st["track"] == "Elle King - Ex`s & Oh`s"


def test_parse_presets():
    data = {"preset_num": 12, "preset_list": [
        {"number": 1, "name": "WRNR Online"}, {"number": 2, "name": ""},
        {"number": 13, "name": "too high"}, {"number": "x", "name": "bad"}]}
    assert wiim_api.parse_presets(data) == {1: "WRNR Online", 2: "Preset 2"}
    assert wiim_api.parse_presets(None) == {}
    assert wiim_api.parse_presets({"preset_list": "nope"}) == {}


def test_extract_ipv4_finds_addresses_in_any_shape():
    results = [{"service_type": "_linkplay._tcp", "addresses": ["192.168.0.149"],
                "txt": {"upnp": "1.0.0", "MAC": "9C:B8:B4:36:63:D6"}}]
    assert wiim_api.extract_ipv4(results) == ["192.168.0.149"]
    assert wiim_api.extract_ipv4({"ip": "10.0.0.5", "other": "10.0.0.5"}) == ["10.0.0.5"]
    assert wiim_api.extract_ipv4("host 127.0.0.1 and 169.254.1.1 and 300.1.1.1") == []
    assert wiim_api.extract_ipv4(None) == []


def test_api_returns_none_when_unreachable(monkeypatch):
    def boom(*a, **k):
        raise wiim_api.requests.ConnectionError("nope")
    monkeypatch.setattr(wiim_api.requests, "get", boom)
    monkeypatch.setattr(wiim_api.time, "sleep", lambda s: None)
    assert wiim_api.api("192.0.2.1", "getStatusEx", timeout=1, retries=1) is None
    assert wiim_api.get_status_ex("192.0.2.1") is None


def test_default_waits_cover_a_sleepy_wiim():
    # The WiiM can take 15-20 s to answer after idle; every default must wait longer than that.
    assert wiim_api.SLOW_WAIT >= 25
    for fn in (wiim_api.api, wiim_api.api_json, wiim_api.get_status_ex):
        assert inspect.signature(fn).parameters["timeout"].default >= 25


def test_api_passes_the_long_wait_to_requests(monkeypatch):
    seen = {}

    class R:
        status_code = 200
        text = "OK"

    def fake_get(url, timeout=None, verify=None):
        seen["timeout"] = timeout
        return R()
    monkeypatch.setattr(wiim_api.requests, "get", fake_get)
    assert wiim_api.api("192.0.2.1", "getPlayerStatus") == "OK"
    assert seen["timeout"] == wiim_api.SLOW_WAIT
