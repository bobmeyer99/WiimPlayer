"""Helpers for talking to a WiiM (LinkPlay) streamer over its local HTTPS API.

Functions only (no classes). State lives on the controller object passed in
as `ctrl`: wiim_nodes, wiim_known, wiim_ip, wiim_started, wiim_stopping,
wiim_preset_names, persist_dir, poly.

Note: a WiiM that has been idle can take 15-20 s to answer its first request
(then ~0.1 s). Waits below are sized for that.
"""
import binascii
import json
import os
import re
import threading
import time

import requests
import udi_interface
import urllib3

LOGGER = udi_interface.LOGGER
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SERVICE_TYPE = "_linkplay._tcp"
PRESET_COUNT = 12
EDITOR_PRESET = "wiim_preset"
INPUT_CMD = {0: "wifi", 1: "line-in", 2: "optical", 3: "bluetooth"}

# How long to wait for a sleepy WiiM (seconds).
SLOW_WAIT = 30

_lock = threading.RLock()


# ---- pure helpers ----------------------------------------------------------
def _to_int(value, default=0):
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def decode_hex(value):
    """The WiiM sends titles/artists hex-encoded. Decode them; pass anything else through."""
    if value is None:
        return ""
    s = str(value).strip()
    if s and len(s) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", s):
        try:
            return binascii.unhexlify(s).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return s
    return s


def state_index(status):
    s = str(status or "").strip().lower()
    if s == "play":
        return 1
    if s == "pause":
        return 2
    if s in ("load", "loading"):
        return 3
    return 0


def input_index(mode):
    """Map the device's numeric mode to the input list (0 streaming, 1 line-in, 2 optical, 3 bluetooth, 4 other)."""
    m = _to_int(mode, -1)
    if m == 40:
        return 1
    if m == 43:
        return 2
    if m == 41:
        return 3
    if -1 <= m < 40:
        return 0
    return 4


def track_text(status):
    title = decode_hex(status.get("Title")).strip()
    artist = decode_hex(status.get("Artist")).strip()
    if title.lower() == "unknown":
        title = ""
    if artist.lower() == "unknown":
        artist = ""
    if title and artist:
        text = "%s - %s" % (artist, title)
    else:
        text = title or artist
    return text[:100]


def parse_status(status):
    """Turn a getPlayerStatus dict into plain values for the node's properties."""
    status = status or {}
    volume = max(0, min(100, _to_int(status.get("vol"), 0)))
    return {
        "state": state_index(status.get("status")),
        "volume": volume,
        "mute": 1 if str(status.get("mute")).strip() == "1" else 0,
        "input": input_index(status.get("mode")),
        "track": track_text(status),
    }


def parse_presets(data):
    """getPresetInfo -> {number: name} for numbers 1..12."""
    names = {}
    try:
        for item in (data or {}).get("preset_list") or []:
            n = _to_int(item.get("number"), 0)
            if 1 <= n <= PRESET_COUNT:
                name = str(item.get("name") or "").strip() or ("Preset %d" % n)
                names[n] = name[:48]
    except (AttributeError, TypeError):
        return {}
    return names


def extract_ipv4(results):
    """Every plausible IPv4 address found anywhere in a network-search result, in order, no repeats.

    The shape of the platform's search results is not confirmed, so this reads them
    as plain text. Each candidate is verified against the device afterwards.
    """
    try:
        text = json.dumps(results, default=str)
    except (TypeError, ValueError):
        text = str(results)
    found = []
    for m in re.finditer(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])", text):
        ip = m.group(1)
        parts = [int(p) for p in ip.split(".")]
        if any(p > 255 for p in parts):
            continue
        if parts[0] in (0, 127) or (parts[0] == 169 and parts[1] == 254):
            continue
        if ip not in found:
            found.append(ip)
    return found


# ---- talking to the device -------------------------------------------------
def api(ip, cmd, timeout=SLOW_WAIT, retries=1):
    """GET https://<ip>/httpapi.asp?command=<cmd>. Returns the response text or None."""
    url = "https://%s/httpapi.asp?command=%s" % (ip, cmd)
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, timeout=timeout, verify=False)
            if r.status_code == 200:
                return r.text
            LOGGER.debug("WiiM %s answered HTTP %s", ip, r.status_code)
        except requests.RequestException as e:
            LOGGER.debug("WiiM %s request failed: %s", ip, e)
        if attempt < retries:
            time.sleep(0.5)
    return None


def api_json(ip, cmd, timeout=SLOW_WAIT, retries=1):
    text = api(ip, cmd, timeout=timeout, retries=retries)
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def get_status_ex(ip, timeout=SLOW_WAIT, retries=1):
    """Device info, or None if this address does not answer like a LinkPlay/WiiM device."""
    info = api_json(ip, "getStatusEx", timeout=timeout, retries=retries)
    if info and (info.get("uuid") or info.get("MAC")):
        return info
    return None


# ---- plugin-level state ----------------------------------------------------
def ensure_state(ctrl):
    if not hasattr(ctrl, "wiim_nodes"):
        ctrl.wiim_nodes = {}
    if not hasattr(ctrl, "wiim_known"):
        ctrl.wiim_known = load_known(ctrl)
    for attr, default in (("wiim_ip", ""), ("wiim_started", False),
                          ("wiim_stopping", False), ("wiim_preset_names", None)):
        if not hasattr(ctrl, attr):
            setattr(ctrl, attr, default)


def _notice(ctrl, key, text):
    try:
        if text:
            ctrl.poly.Notices[key] = text
        else:
            ctrl.poly.Notices.delete(key)
    except Exception as e:  # deleting a missing notice is harmless
        LOGGER.debug("notice %s: %s", key, e)


def _known_path(ctrl):
    return os.path.join(getattr(ctrl, "persist_dir", None) or ".", "wiim_devices.json")


def load_known(ctrl):
    try:
        with open(_known_path(ctrl)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        LOGGER.exception("Could not read saved WiiM list")
        return {}


def save_known(ctrl):
    path = _known_path(ctrl)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(ctrl.wiim_known, f)
        os.replace(tmp, path)
    except Exception:
        LOGGER.exception("Could not save WiiM list")


def add_player(ctrl, raw_addr, ip, name, mac):
    """Create the node for a WiiM, or update its address if it is already known."""
    from wiim_player import WiimPlayer
    ensure_state(ctrl)
    created = False
    with _lock:
        addr = ctrl.poly.getValidAddress(raw_addr)
        node = ctrl.wiim_nodes.get(addr)
        if node is None:
            node = WiimPlayer(ctrl.poly, ctrl.address, addr, ctrl.poly.getValidName(name), ip, mac, ctrl)
            ctrl.poly.addNode(node)
            ctrl.wiim_nodes[addr] = node
            created = True
            LOGGER.info("Added WiiM node %s (%s) at %s", addr, name, ip)
        elif node.wiim_ip != ip:
            LOGGER.info("WiiM %s moved from %s to %s", addr, node.wiim_ip, ip)
            node.wiim_ip = ip
            node.fails = 0
        entry = {"ip": ip, "name": name, "mac": mac}
        if ctrl.wiim_known.get(addr) != entry:
            ctrl.wiim_known[addr] = entry
            save_known(ctrl)
    _notice(ctrl, "wiim_none", None)
    if created:
        threading.Thread(target=node.first_refresh, daemon=True).start()
    return node


def register_device(ctrl, ip, info):
    mac = re.sub(r"[^0-9a-f]", "", str(info.get("MAC") or "").lower())
    if len(mac) < 12:
        mac = re.sub(r"[^0-9a-f]", "", str(info.get("uuid") or "").lower())
    if not mac:
        LOGGER.warning("Device at %s gave no MAC or uuid; skipping it", ip)
        return None
    name = str(info.get("DeviceName") or info.get("ssid") or "WiiM")
    return add_player(ctrl, "w" + mac[-12:], ip, name, mac)


def restore_known(ctrl):
    """Re-create nodes for WiiMs found on an earlier run (no network access needed)."""
    ensure_state(ctrl)
    for addr, d in list(ctrl.wiim_known.items()):
        try:
            add_player(ctrl, addr, d.get("ip"), d.get("name") or "WiiM", d.get("mac") or "")
        except Exception:
            LOGGER.exception("Could not restore WiiM %s", addr)


def search(ctrl):
    fn = getattr(ctrl, "search_mdns", None)
    if fn is None:
        return
    try:
        fn(SERVICE_TYPE, None, "tcp")
    except Exception:
        LOGGER.exception("Network search failed to start")


def handle_found(ctrl, results):
    """Verify every address in a network-search reply and add the ones that answer as a WiiM."""
    ensure_state(ctrl)
    LOGGER.info("WiiM network search reply: %s", str(results)[:600])
    for ip in extract_ipv4(results)[:8]:
        if ctrl.wiim_stopping:
            return
        if any(n.wiim_ip == ip and n.fails == 0 for n in list(ctrl.wiim_nodes.values())):
            continue
        info = get_status_ex(ip, timeout=SLOW_WAIT, retries=0)
        if info:
            register_device(ctrl, ip, info)
        else:
            LOGGER.info("Address %s from the network search did not answer as a WiiM", ip)


def add_manual(ctrl):
    ensure_state(ctrl)
    ip = str(getattr(ctrl, "wiim_ip", "") or "").strip()
    if not ip:
        _notice(ctrl, "wiim_manual", None)
        return
    if not re.fullmatch(r"[A-Za-z0-9.\-]+", ip):
        _notice(ctrl, "wiim_manual", "The wiim_ip setting does not look like an IP address: %s" % ip[:40])
        return
    info = get_status_ex(ip, timeout=SLOW_WAIT, retries=1)
    if not info:
        _notice(ctrl, "wiim_manual", "Could not reach a WiiM at %s. Check the address, or clear the "
                "setting to use automatic search." % ip)
        return
    _notice(ctrl, "wiim_manual", None)
    register_device(ctrl, ip, info)


def startup_discovery(ctrl):
    """Manual address first, then a few network searches (a sleeping WiiM can miss the first)."""
    ensure_state(ctrl)
    try:
        add_manual(ctrl)
    except Exception:
        LOGGER.exception("Manual WiiM address failed")
    waited = 0
    for delay in (0, 15, 45):
        time.sleep(max(0, delay - waited))
        waited = delay
        if ctrl.wiim_stopping:
            return
        if delay and ctrl.wiim_nodes and all(n.fails == 0 for n in list(ctrl.wiim_nodes.values())):
            break
        search(ctrl)
    time.sleep(30)
    if not ctrl.wiim_nodes and not ctrl.wiim_stopping:
        _notice(ctrl, "wiim_none", "No WiiM found yet. Make sure it is powered on and on the same network, "
                "then press Discover - or enter its IP address in the wiim_ip setting.")


def discover_now(ctrl):
    ensure_state(ctrl)
    try:
        add_manual(ctrl)
    except Exception:
        LOGGER.exception("Manual WiiM address failed")
    search(ctrl)


def poll_all(ctrl):
    ensure_state(ctrl)
    for node in list(ctrl.wiim_nodes.values()):
        try:
            node.poll()
        except Exception:
            LOGGER.exception("Polling %s failed", node.address)


def long_tasks(ctrl):
    ensure_state(ctrl)
    nodes = list(ctrl.wiim_nodes.values())
    for node in nodes:
        try:
            if node.fails == 0:
                node.refresh_presets()
        except Exception:
            LOGGER.exception("Preset refresh for %s failed", node.address)
    if ctrl.wiim_started and (not nodes or any(n.fails >= 3 for n in nodes)):
        search(ctrl)


def update_preset_editor(ctrl, names):
    """Put the device's real preset names into the Play Preset list (only when they changed)."""
    ensure_state(ctrl)
    if not names or names == ctrl.wiim_preset_names:
        return
    ctrl.wiim_preset_names = dict(names)
    shown = {str(n): names.get(n, "Preset %d" % n) for n in range(1, PRESET_COUNT + 1)}
    profile = {"editors": [{"id": EDITOR_PRESET, "ranges": [{
        "uom": "25", "subset": ",".join(str(n) for n in range(1, PRESET_COUNT + 1)),
        "names": shown}]}]}

    def _send():
        try:
            ctrl.poly.updateJsonProfile(profile, {"waitResponse": True})
            LOGGER.info("Preset names updated")
        except Exception:
            LOGGER.exception("Could not update the preset names")
            ctrl.wiim_preset_names = None

    threading.Thread(target=_send, daemon=True).start()
