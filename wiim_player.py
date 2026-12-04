"""WiiM player node for the WiiM Player plugin."""
import threading
import time

import udi_interface

import wiim_api

LOGGER = udi_interface.LOGGER

MISSES_BEFORE_OFFLINE = 3
POLL_WAIT = 12   # regular 5-second checks: the WiiM is normally awake then


class WiimPlayer(udi_interface.Node):
    id = "wiim_player"
    drivers = [
        {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Playback'},
        {'driver': 'SVOL', 'value': 0, 'uom': 51, 'name': 'Volume'},
        {'driver': 'MUTE', 'value': 0, 'uom': 25, 'name': 'Mute'},
        {'driver': 'INPUT', 'value': 0, 'uom': 25, 'name': 'Input'},
        {'driver': 'TRACK', 'value': 0, 'uom': 25, 'name': 'Now Playing'},
        {'driver': 'ONLINE', 'value': 0, 'uom': 25, 'name': 'Connection'},
    ]

    def __init__(self, polyglot, primary, address, name, ip, mac, ctrl):
        super().__init__(polyglot, primary, address, name)
        self.wiim_ip = ip
        self.wiim_mac = mac
        self.wiim_ctrl = ctrl
        self.fails = 0
        self._wlock = threading.RLock()
        self._last_track = None
        self._online = None
        self.np_node = None   # the Now Playing node, set by wiim_api.add_now_playing

    # ---- reading the device -----------------------------------------------
    def _set_online(self, value):
        if self._online != value:
            self._online = value
            if value:
                LOGGER.info("%s is online", self.name)
            else:
                LOGGER.warning("%s stopped answering at %s", self.name, self.wiim_ip)
        self.setDriver('ONLINE', value)

    def _set_track(self, text):
        changed = text != self._last_track
        self._last_track = text
        value = 1 if text else 0
        try:
            self.setDriver('TRACK', value, report=True, force=changed, text=text or None)
        except TypeError:
            self.setDriver('TRACK', value)
        if changed and text:
            LOGGER.info("%s now playing: %s", self.name, text)

    def _update_now_playing(self, st):
        child = self.np_node
        if child is None:
            return
        try:
            child.update(st["state"], st["title"], st["artist"], st["album"])
        except Exception:
            LOGGER.exception("Updating the Now Playing node failed")

    def poll(self, timeout=POLL_WAIT):
        """Read the device once. Returns True if it answered (or if another read/command is already running)."""
        # Skip, rather than queue up, when a command or refresh is already talking to the WiiM.
        # (The lock is re-entrant, so a command that calls poll() itself is never skipped.)
        if not self._wlock.acquire(blocking=False):
            return True
        try:
            raw = wiim_api.api_json(self.wiim_ip, "getPlayerStatus", timeout=timeout, retries=0)
            if raw is None:
                self.fails += 1
                if self.fails >= MISSES_BEFORE_OFFLINE:
                    self._set_online(0)
                return False
            self.fails = 0
            self._set_online(1)
            st = wiim_api.parse_status(raw)
            self.setDriver('ST', st["state"])
            self.setDriver('SVOL', st["volume"], uom=51)
            self.setDriver('MUTE', st["mute"])
            self.setDriver('INPUT', st["input"])
            self._set_track(st["track"])
            self._update_now_playing(st)
            return True
        finally:
            self._wlock.release()

    def refresh_presets(self):
        data = wiim_api.api_json(self.wiim_ip, "getPresetInfo", timeout=wiim_api.SLOW_WAIT, retries=1)
        names = wiim_api.parse_presets(data)
        if names:
            wiim_api.update_preset_editor(self.wiim_ctrl, names)

    def first_refresh(self):
        try:
            for _ in range(3):
                if self.poll(timeout=wiim_api.SLOW_WAIT):
                    break
                time.sleep(3)
            self.refresh_presets()
        except Exception:
            LOGGER.exception("First refresh of %s failed", self.address)

    # ---- sending commands --------------------------------------------------
    def _do(self, cmd, label):
        with self._wlock:
            out = wiim_api.api(self.wiim_ip, cmd, timeout=wiim_api.SLOW_WAIT, retries=1)
            if out is None:
                LOGGER.error("%s: no answer from the WiiM at %s for %s", self.name, self.wiim_ip, label)
                return False
            if out.strip() != "OK":
                LOGGER.warning("%s: %s answered %r", self.name, label, out.strip()[:80])
            else:
                LOGGER.info("%s: %s ok", self.name, label)
            time.sleep(0.8)
            self.poll()
            return True

    @staticmethod
    def _int(command):
        try:
            return int(float((command or {}).get('value')))
        except (TypeError, ValueError):
            LOGGER.error("Command had no usable value: %s", command)
            return None

    def cmd_play(self, command=None):
        self._do("setPlayerCmd:resume", "play")

    def cmd_pause(self, command=None):
        self._do("setPlayerCmd:pause", "pause")

    def cmd_stop(self, command=None):
        self._do("setPlayerCmd:stop", "stop")

    def cmd_next(self, command=None):
        self._do("setPlayerCmd:next", "next")

    def cmd_prev(self, command=None):
        self._do("setPlayerCmd:prev", "previous")

    def cmd_volume(self, command=None):
        v = self._int(command)
        if v is None:
            return
        v = max(0, min(100, v))
        self._do("setPlayerCmd:vol:%d" % v, "volume %d" % v)

    def cmd_mute(self, command=None):
        v = self._int(command)
        if v is None:
            return
        flag = 1 if v else 0
        self._do("setPlayerCmd:mute:%d" % flag, "mute %d" % flag)

    def cmd_input(self, command=None):
        v = self._int(command)
        mode = wiim_api.INPUT_CMD.get(v)
        if mode is None:
            LOGGER.error("Unknown input choice %s", v)
            return
        self._do("setPlayerCmd:switchmode:%s" % mode, "input %s" % mode)

    def cmd_preset(self, command=None):
        v = self._int(command)
        if v is None or not 1 <= v <= wiim_api.PRESET_COUNT:
            LOGGER.error("Preset must be 1 to %d, got %s", wiim_api.PRESET_COUNT, v)
            return
        self._do("MCUKeyShortClick:%d" % v, "preset %d" % v)

    def cmd_play_url(self, command=None):
        url = str((command or {}).get('value') or "").strip()
        if not (url.lower().startswith("http://") or url.lower().startswith("https://")):
            LOGGER.error("Play Stream URL needs an address starting with http:// or https://")
            return
        self._do("setPlayerCmd:play:%s" % url, "play stream")

    def cmd_query(self, command=None):
        self.poll()
        self.refresh_presets()

    commands = {
        "PLAY": cmd_play,
        "PAUSE": cmd_pause,
        "STOP": cmd_stop,
        "NEXT": cmd_next,
        "PREV": cmd_prev,
        "SVOL": cmd_volume,
        "MUTE": cmd_mute,
        "INPUT": cmd_input,
        "PRESET": cmd_preset,
        "PLAY_URL": cmd_play_url,
        "QUERY": cmd_query,
    }
