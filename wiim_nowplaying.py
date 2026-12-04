"""Now Playing node for the WiiM Player plugin (title, artist and album of what is playing).

The eisy screen shows the label that belongs to a value, not free text sent beside it. So each
text line (TITLE, ARTIST, ALBUM) has an editor with three entries: 0 = None, and 1 and 2 = two
text slots. A new text is written into the slot that is not showing (the editor is resent with
updateJsonProfile), then the line's value is switched to that slot, so the value and its label
always change together. See wiim_api.plan_labels / np_editor.

The Playback line (ST) is sent again on the first ST_RESEND status reads: the very first value is
sent while the system is still saving the new node and is lost (live eisy, 1.1.1), and the
normal 'no change' check would then never send it again.
"""
import threading

import udi_interface

import wiim_api

LOGGER = udi_interface.LOGGER

ST_RESEND = 3   # status reads (5 s apart) on which Playback is sent even if it looks unchanged


class NowPlaying(udi_interface.Node):
    id = "wiim_nowplaying"
    drivers = [
        {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Playback'},
        {'driver': 'TITLE', 'value': 0, 'uom': 25, 'name': 'Title'},
        {'driver': 'ARTIST', 'value': 0, 'uom': 25, 'name': 'Artist'},
        {'driver': 'ALBUM', 'value': 0, 'uom': 25, 'name': 'Album'},
    ]

    def __init__(self, polyglot, primary, address, name, player=None):
        super().__init__(polyglot, primary, address, name)
        self.wiim_player = player
        self._init_state()

    def _init_state(self):
        self._lock = threading.Lock()
        self._busy = False
        self._want = None
        self._last_texts = None
        self._slots = {}      # driver -> 0|1|2 currently shown
        self._names = {}      # driver -> {1: text, 2: text} held in the two slots
        self._thread = None
        self._st_resend = ST_RESEND

    def update(self, state, title, artist, album):
        """Called after every status read of the WiiM. Cheap when nothing changed."""
        force = self._st_resend > 0
        if force:
            self._st_resend -= 1
        self._set('ST', state, force=force)
        texts = {"TITLE": title or "", "ARTIST": artist or "", "ALBUM": album or ""}
        with self._lock:
            if texts == self._last_texts:
                return
            self._last_texts = texts
            self._want = texts
            if self._busy:
                return
            self._busy = True
        self._thread = threading.Thread(target=self._apply, daemon=True)
        self._thread.start()

    def _apply(self):
        while True:
            with self._lock:
                texts = self._want
                self._want = None
                if texts is None:
                    self._busy = False
                    return
            try:
                self._show(texts)
            except Exception:
                LOGGER.exception("Could not update the Now Playing lines of %s", self.name)
                with self._lock:
                    self._last_texts = None     # try again at the next status read

    def _show(self, texts):
        new_slots, new_names, edited = wiim_api.plan_labels(texts, self._slots, self._names)
        if edited:
            editors = [wiim_api.np_editor(ed, new_names[drv]) for drv, ed in wiim_api.NP_FIELDS if drv in edited]
            self.poly.updateJsonProfile({"editors": editors}, {"waitResponse": True})
        self._slots = new_slots
        self._names = new_names
        for drv, _ed in wiim_api.NP_FIELDS:
            slot = new_slots.get(drv, 0)
            label = new_names.get(drv, {}).get(slot) if slot else None
            self._set(drv, slot, force=drv in edited, text=label)
            if drv in edited:
                LOGGER.info("%s %s: %s", self.name, drv.lower(), label)

    def _set(self, driver, value, force=False, text=None):
        try:
            self.setDriver(driver, value, report=True, force=force, text=text)
        except TypeError:
            self.setDriver(driver, value)
