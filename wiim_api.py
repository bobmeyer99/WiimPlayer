"""Helpers for talking to a WiiM (LinkPlay) streamer over its local HTTPS API.

Functions only (no classes). State lives on the controller object passed in
as `ctrl`: wiim_nodes, wiim_known, wiim_ip, wiim_started, wiim_stopping,
wiim_preset_names, persist_dir, poly, plus the recovery state set up in
ensure_state().

Note: a WiiM that has been idle can take 15-20 s to answer its first request
(then ~0.1 s). Waits below are sized for that.

Self-recovery (1.0.3): when a WiiM stops answering (its node has missed
LOST_AFTER checks in a row) recover() looks for the same device again, matched
by MAC, first through the platform's network search and then by probing the
local /24 network(s). The existing node is moved to the new address.

Now Playing node (1.1.0): each WiiM gets a second node (wiim_nowplaying)
showing title/artist/album. The eisy screen shows the label of a value, so the
text is put into the label list (see plan_labels / np_editor).
The system refused it when it was created as a child of the WiiM node (1.1.0:
addnode HTTP 400), so since 1.1.1 it is attached to the controller, like the
WiiM node itself.
Since 1.1.2 the label text goes through label_safe() ('&' shown as '&amp;amp;' on the
live screen).
"""
import binascii
import html
import ipaddress
import json
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
import udi_interface
import urllib3

LOGGER = udi_interface.LOGGER
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SERVICE_TYPE = "_linkplay._tcp"
# (service type, protocol) spellings tried in turn for the platform's network search.
# It is not known which one the platform expects; the first one that yields a real
# WiiM is remembered (ctrl.wiim_good_format) and used from then on.
SEARCH_FORMATS = (("_linkplay._tcp", "tcp"), ("linkplay", "tcp"), ("_linkplay", "tcp"))
PRESET_COUNT = 12
EDITOR_PRESET = "wiim_preset"
INPUT_CMD = {0: "wifi", 1: "line-in", 2: "optical", 3: "bluetooth"}

# Now Playing node: (driver id, editor id) for each text line.
NP_FIELDS = (("TITLE", "wiim_np_title"), ("ARTIST", "wiim_np_artist"), ("ALBUM", "wiim_np_album"))
NP_TEXT_MAX = 100

# How long to wait for a sleepy WiiM (seconds).
SLOW_WAIT = 30

# Self-recovery settings.
LOST_AFTER = 3              # missed checks in a row before a WiiM counts as lost (same as the node's)
RECOVERY_COOLDOWN = 300     # seconds between automatic recovery attempts
SCAN_CONNECT_TIMEOUT = 2.0  # seconds to wait for port 443 to accept a connection
SCAN_WORKERS = 40           # addresses probed at the same time
SCAN_MAX_HOSTS = 768        # never probe more than this many addresses in one scan (3 x /24)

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


def clean_text(value):
    """A title/artist/album as plain text: decoded, web-page codes (&amp;) turned back into
    characters, trimmed, 'Unknown' treated as empty, capped."""
    s = html.unescape(decode_hex(value)).strip()
    if s.lower() == "unknown":
        return ""
    return s[:NP_TEXT_MAX]


def label_safe(text):
    """Text as it is put into a label shown on the eisy screen.

    The screen showed a plain '&' as '&amp;amp;' (something between the plugin and the screen
    escapes it twice), so '&' becomes 'and' and '<' / '>' become parentheses. Nothing else changes.
    """
    s = str(text or "")
    s = re.sub(r"\s*&\s*", " and ", s)
    s = s.replace("<", "(").replace(">", ")")
    return re.sub(r"\s+", " ", s).strip()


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
    title = clean_text(status.get("Title"))
    artist = clean_text(status.get("Artist"))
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
        "title": clean_text(status.get("Title")),
        "artist": clean_text(status.get("Artist")),
        "album": clean_text(status.get("Album")),
    }


def plan_labels(texts, slots, names):
    """Decide what the Now Playing node's text lines should show.

    texts: {driver: text} wanted now ('' = nothing). slots: {driver: 0|1|2} currently shown.
    names: {driver: {1: text, 2: text}} the label text currently held in slot 1 and 2.
    A new text goes into the slot that is NOT showing, so the line's value always changes
    along with its label. The text is first made screen-safe (label_safe). Returns
    (new_slots, new_names, edited drivers); only the edited drivers need their label list
    (editor) resent.
    """
    new_slots = dict(slots)
    new_names = {k: dict(v) for k, v in names.items()}
    edited = []
    for drv, _editor in NP_FIELDS:
        text = label_safe(texts.get(drv) or "")
        cur = slots.get(drv)
        if not text:
            new_slots[drv] = 0
            continue
        if cur in (1, 2) and names.get(drv, {}).get(cur) == text:
            continue
        slot = 2 if cur == 1 else 1
        held = new_names.setdefault(drv, {1: "-", 2: "-"})
        held.setdefault(1, "-")
        held.setdefault(2, "-")
        held[slot] = text
        new_slots[drv] = slot
        edited.append(drv)
    return new_slots, new_names, edited


def np_editor(editor_id, held):
    """The editor (label list) for one Now Playing text line: 0 = None, 1 and 2 = the two text slots."""
    held = held or {}
    return {"id": editor_id, "ranges": [{"uom": "25", "subset": "0,1,2", "names": {
        "0": "None", "1": str(held.get(1) or "-"), "2": str(held.get(2) or "-")}}]}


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


def device_mac(info):
    """The device's MAC as 12+ lowercase hex digits (falls back to its uuid), or '' if it gave neither."""
    info = info or {}
    mac = re.sub(r"[^0-9a-f]", "", str(info.get("MAC") or "").lower())
    if len(mac) < 12:
        mac = re.sub(r"[^0-9a-f]", "", str(info.get("uuid") or "").lower())
    return mac


def same_device(mac_a, mac_b):
    """True if two MAC strings (any punctuation/case) name the same device, comparing the last 12 hex digits."""
    a = re.sub(r"[^0-9a-f]", "", str(mac_a or "").lower())[-12:]
    b = re.sub(r"[^0-9a-f]", "", str(mac_b or "").lower())[-12:]
    return len(a) == 12 and a == b


def private_prefix(ip):
    """'192.168.0' for a private home-network IPv4 address, else None (public, loopback, link-local, junk)."""
    try:
        addr = ipaddress.IPv4Address(str(ip).strip())
    except ValueError:
        return None
    if not addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_unspecified:
        return None
    return ".".join(str(addr).split(".")[:3])


def local_ip():
    """This machine's own address on its default network (no packet is actually sent), or None."""
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        if s is not None:
            s.close()


def candidate_hosts(ctrl, own_ip=None):
    """Addresses to probe: the /24 of every known WiiM, then the /24 of this machine. Never this machine itself."""
    seeds = []
    for node in list(getattr(ctrl, "wiim_nodes", {}).values()):
        seeds.append(getattr(node, "wiim_ip", None))
    for d in list(getattr(ctrl, "wiim_known", {}).values()):
        seeds.append((d or {}).get("ip"))
    own = own_ip or local_ip()
    seeds.append(own)
    hosts = []
    prefixes = []
    for ip in seeds:
        prefix = private_prefix(ip)
        if not prefix or prefix in prefixes:
            continue
        prefixes.append(prefix)
        for i in range(1, 255):
            h = "%s.%d" % (prefix, i)
            if h != own:
                hosts.append(h)
    return hosts[:SCAN_MAX_HOSTS]


def next_search_format(ctrl):
    """The (service type, protocol) to use for the next platform search: the known-good one, else rotate."""
    good = getattr(ctrl, "wiim_good_format", None)
    if good:
        return good
    n = getattr(ctrl, "wiim_search_n", 0)
    ctrl.wiim_search_n = n + 1
    return SEARCH_FORMATS[n % len(SEARCH_FORMATS)]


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


def port_open(ip, port=443, timeout=SCAN_CONNECT_TIMEOUT):
    """True if something accepts a TCP connection on this address and port within the timeout."""
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe(ip):
    """(ip, device info) if this address answers as a LinkPlay/WiiM device, else None."""
    if not port_open(ip):
        return None
    info = get_status_ex(ip, timeout=SLOW_WAIT, retries=0)
    return (ip, info) if info else None


def scan_network(ctrl, hosts=None):
    """Probe the local network. Returns [(ip, info)] for every address that answers as a WiiM."""
    if hosts is None:
        hosts = candidate_hosts(ctrl)
    found = []
    if not hosts:
        return found

    def work(ip):
        if getattr(ctrl, "wiim_stopping", False):
            return None
        return _probe(ip)

    with ThreadPoolExecutor(max_workers=SCAN_WORKERS) as pool:
        for res in pool.map(work, hosts):
            if res:
                found.append(res)
    return found


# ---- plugin-level state ----------------------------------------------------
def ensure_state(ctrl):
    if not hasattr(ctrl, "wiim_nodes"):
        ctrl.wiim_nodes = {}
    if not hasattr(ctrl, "wiim_known"):
        ctrl.wiim_known = load_known(ctrl)
    for attr, default in (("wiim_ip", ""), ("wiim_started", False),
                          ("wiim_stopping", False), ("wiim_preset_names", None),
                          ("wiim_good_format", None), ("wiim_last_format", None),
                          ("wiim_search_n", 0), ("wiim_recovering", False),
                          ("wiim_last_recovery", 0.0), ("wiim_lost_text", "")):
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


def add_now_playing(ctrl, node, addr, name):
    """Create the Now Playing node for a WiiM node (a failure here never affects the WiiM node).

    It is attached to the controller (primary = the controller's address), exactly like the WiiM
    node itself. In 1.1.0 it was attached to the WiiM node and the system refused it (HTTP 400).
    """
    try:
        from wiim_nowplaying import NowPlaying
        child_addr = ctrl.poly.getValidAddress("n" + str(addr)[1:])
        child_name = ctrl.poly.getValidName("%s Now Playing" % name)
        child = NowPlaying(ctrl.poly, ctrl.address, child_addr, child_name, node)
        ctrl.poly.addNode(child)
        node.np_node = child
        LOGGER.info("Added Now Playing node %s for %s", child_addr, node.address)
    except Exception:
        LOGGER.exception("Could not add the Now Playing node for %s", addr)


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
            add_now_playing(ctrl, node, addr, name)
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
    mac = device_mac(info)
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
    """Ask the platform to search the network (one spelling per call, rotating until one works)."""
    fn = getattr(ctrl, "search_mdns", None)
    if fn is None:
        return
    ensure_state(ctrl)
    fmt = next_search_format(ctrl)
    ctrl.wiim_last_format = fmt
    LOGGER.info("Asking the system to search the network for %s (%s)", fmt[0], fmt[1])
    try:
        fn(fmt[0], None, fmt[1])
    except Exception:
        LOGGER.exception("Network search failed to start")


def _remember_format(ctrl):
    """A search reply led to a real WiiM: keep using the spelling that was last sent."""
    if not getattr(ctrl, "wiim_good_format", None) and getattr(ctrl, "wiim_last_format", None):
        ctrl.wiim_good_format = ctrl.wiim_last_format
        LOGGER.info("The system's network search works with %s (%s); using that from now on",
                    ctrl.wiim_good_format[0], ctrl.wiim_good_format[1])


def handle_found(ctrl, results):
    """Verify every address in a network-search reply and add the ones that answer as a WiiM."""
    ensure_state(ctrl)
    last = ctrl.wiim_last_format
    LOGGER.info("WiiM network search reply (to the last search, %s): %s",
                "%s/%s" % last if last else "?", str(results)[:600])
    for ip in extract_ipv4(results)[:8]:
        if ctrl.wiim_stopping:
            return
        if any(n.wiim_ip == ip and n.fails == 0 for n in list(ctrl.wiim_nodes.values())):
            _remember_format(ctrl)
            continue
        info = get_status_ex(ip, timeout=SLOW_WAIT, retries=0)
        if info:
            _remember_format(ctrl)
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


# ---- self-recovery ---------------------------------------------------------
def lost_nodes(ctrl):
    """Nodes that have missed LOST_AFTER checks in a row (any, whether or not their MAC is known)."""
    return [n for n in list(ctrl.wiim_nodes.values()) if n.fails >= LOST_AFTER]


def recovery_due(ctrl):
    """True if a WiiM is lost, no recovery is running, and the last attempt was long enough ago."""
    ensure_state(ctrl)
    if ctrl.wiim_stopping or ctrl.wiim_recovering or not lost_nodes(ctrl):
        return False
    return (time.time() - ctrl.wiim_last_recovery) >= RECOVERY_COOLDOWN


def _update_lost_notice(ctrl):
    lost = lost_nodes(ctrl)
    if lost:
        text = ("%s not answering at %s. The plugin is looking for it on your network. If it stays "
                "Offline, check that it is powered on and on the same network, press Discover, or "
                "enter its address in the wiim_ip setting." % (
                    ", ".join(str(n.name) for n in lost), ", ".join(str(n.wiim_ip) for n in lost)))
    else:
        text = ""
    if text != ctrl.wiim_lost_text:
        ctrl.wiim_lost_text = text
        _notice(ctrl, "wiim_lost", text or None)


def recover(ctrl, force=False):
    """Look for lost WiiMs (matched by MAC) and move their nodes to the address they now answer from.

    Asks the platform to search, then probes the local network. With force=True (the Discover
    button, or a first start where nothing was found) it runs even when nothing is lost, ignores
    the cooldown, and adds every WiiM it finds. Returns how many lost WiiMs were found again.
    """
    ensure_state(ctrl)
    lost = lost_nodes(ctrl)
    if not lost and not force:
        return 0
    with _lock:
        if ctrl.wiim_recovering:
            return 0
        if not force and (time.time() - ctrl.wiim_last_recovery) < RECOVERY_COOLDOWN:
            return 0
        ctrl.wiim_recovering = True
        ctrl.wiim_last_recovery = time.time()
    recovered = 0
    try:
        if lost:
            LOGGER.info("Looking for %s (last seen at %s)",
                        ", ".join(str(n.name) for n in lost), ", ".join(str(n.wiim_ip) for n in lost))
        else:
            LOGGER.info("Looking for WiiMs on the network")
        search(ctrl)
        found = scan_network(ctrl)
        LOGGER.info("Network scan: %d address(es) answered as a WiiM: %s", len(found),
                    ", ".join(ip for ip, _ in found) or "none")
        for ip, info in found:
            if ctrl.wiim_stopping:
                break
            mac = device_mac(info)
            match = [n for n in lost if same_device(mac, n.wiim_mac)]
            if not match and not force:
                continue
            try:
                register_device(ctrl, ip, info)
            except Exception:
                LOGGER.exception("Could not register the WiiM found at %s", ip)
                continue
            for n in match:
                recovered += 1
                LOGGER.info("%s found again at %s", n.name, ip)
                try:
                    threading.Thread(target=n.poll, daemon=True).start()
                except Exception:
                    LOGGER.debug("could not start an immediate check of %s", n.name)
        if lost and not recovered:
            LOGGER.warning("Could not find %s on the network this time",
                           ", ".join(str(n.name) for n in lost))
    except Exception:
        LOGGER.exception("Looking for the lost WiiM failed")
    finally:
        ctrl.wiim_recovering = False
    _update_lost_notice(ctrl)
    return recovered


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
        try:
            recover(ctrl, force=True)
        except Exception:
            LOGGER.exception("Network scan for a WiiM failed")
    if not ctrl.wiim_nodes and not ctrl.wiim_stopping:
        _notice(ctrl, "wiim_none", "No WiiM found yet. Make sure it is powered on and on the same network, "
                "then press Discover - or enter its IP address in the wiim_ip setting.")


def discover_now(ctrl):
    ensure_state(ctrl)
    try:
        add_manual(ctrl)
    except Exception:
        LOGGER.exception("Manual WiiM address failed")
    recover(ctrl, force=True)


def poll_all(ctrl):
    ensure_state(ctrl)
    for node in list(ctrl.wiim_nodes.values()):
        try:
            node.poll()
        except Exception:
            LOGGER.exception("Polling %s failed", node.address)
    try:
        _update_lost_notice(ctrl)
        if recovery_due(ctrl):
            threading.Thread(target=recover, args=(ctrl,), daemon=True).start()
    except Exception:
        LOGGER.exception("Recovery check failed")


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
