import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wiim_api  # noqa: E402

MAC = "9cb8b43663d6"
INFO_OK = {"MAC": "9C:B8:B4:36:63:D6", "uuid": "FF98FCDE048C1FBC2562B538FF98FCDE",
           "ssid": "WiiM Pro Plus-63D6"}
INFO_OTHER = {"MAC": "AA:BB:CC:DD:EE:FF", "ssid": "Another speaker"}


class FakeNotices:
    def __init__(self):
        self.items = {}

    def __setitem__(self, key, value):
        self.items[key] = value

    def delete(self, key):
        self.items.pop(key, None)


class FakePoly:
    def __init__(self):
        self.Notices = FakeNotices()


class FakeNode:
    def __init__(self, ip="192.168.0.149", mac=MAC, fails=3, name="WiiM Pro Plus-63D6"):
        self.wiim_ip = ip
        self.wiim_mac = mac
        self.fails = fails
        self.name = name
        self.address = "w" + mac[-12:]
        self.polled = 0

    def poll(self, *a, **k):
        self.polled += 1
        return True


class FakeCtrl:
    def __init__(self, nodes=()):
        self.poly = FakePoly()
        self.address = "ctl"
        self.wiim_nodes = {n.address: n for n in nodes}
        self.wiim_known = {n.address: {"ip": n.wiim_ip, "name": n.name, "mac": n.wiim_mac} for n in nodes}
        self.searches = []

    def search_mdns(self, service_type=None, subtypes=None, protocol=None):
        self.searches.append((service_type, subtypes, protocol))
        return True


def _patch_register(monkeypatch):
    calls = []

    def fake_register(ctrl, ip, info):
        calls.append(ip)
        mac = wiim_api.device_mac(info)
        for n in ctrl.wiim_nodes.values():
            if wiim_api.same_device(mac, n.wiim_mac):
                n.wiim_ip = ip
                n.fails = 0
        return None
    monkeypatch.setattr(wiim_api, "register_device", fake_register)
    return calls


def test_device_mac_and_same_device():
    assert wiim_api.device_mac(INFO_OK) == MAC
    assert wiim_api.device_mac({"uuid": "AB-CD-EF-01-23-45"}) == "abcdef012345"
    assert wiim_api.device_mac({}) == ""
    assert wiim_api.device_mac(None) == ""
    assert wiim_api.same_device("9C:B8:B4:36:63:D6", MAC)
    assert wiim_api.same_device(MAC, "9c-b8-b4-36-63-d6")
    assert not wiim_api.same_device(MAC, "aabbccddeeff")
    assert not wiim_api.same_device("", "")
    assert not wiim_api.same_device(MAC, "")
    assert not wiim_api.same_device("abc", "abc")


def test_private_prefix_only_accepts_home_networks():
    assert wiim_api.private_prefix("192.168.0.154") == "192.168.0"
    assert wiim_api.private_prefix("10.1.2.3") == "10.1.2"
    assert wiim_api.private_prefix("8.8.8.8") is None
    assert wiim_api.private_prefix("127.0.0.1") is None
    assert wiim_api.private_prefix("169.254.1.1") is None
    assert wiim_api.private_prefix("nonsense") is None
    assert wiim_api.private_prefix(None) is None


def test_candidate_hosts_cover_the_known_and_own_subnets():
    ctrl = FakeCtrl([FakeNode(ip="192.168.0.149")])
    hosts = wiim_api.candidate_hosts(ctrl, own_ip="192.168.0.114")
    assert len(hosts) == 253                      # one /24, minus this machine
    assert "192.168.0.154" in hosts and "192.168.0.1" in hosts
    assert "192.168.0.114" not in hosts and "192.168.0.0" not in hosts and "192.168.0.255" not in hosts
    ctrl2 = FakeCtrl([FakeNode(ip="192.168.0.149")])
    hosts2 = wiim_api.candidate_hosts(ctrl2, own_ip="10.0.0.5")
    assert len(hosts2) == 254 + 253
    assert hosts2[0] == "192.168.0.1"             # a known WiiM's network comes first
    assert wiim_api.candidate_hosts(FakeCtrl(), own_ip="8.8.8.8") == []


def test_search_rotates_spellings_then_sticks_to_the_one_that_works():
    ctrl = FakeCtrl()
    wiim_api.ensure_state(ctrl)
    for _ in range(4):
        wiim_api.search(ctrl)
    assert ctrl.searches == [("_linkplay._tcp", None, "tcp"), ("linkplay", None, "tcp"),
                             ("_linkplay", None, "tcp"), ("_linkplay._tcp", None, "tcp")]
    ctrl.wiim_last_format = ("linkplay", "tcp")
    wiim_api._remember_format(ctrl)
    ctrl.searches.clear()
    wiim_api.search(ctrl)
    wiim_api.search(ctrl)
    assert ctrl.searches == [("linkplay", None, "tcp")] * 2


def test_empty_search_reply_does_not_pick_a_format(monkeypatch):
    ctrl = FakeCtrl()
    wiim_api.ensure_state(ctrl)
    wiim_api.search(ctrl)
    wiim_api.handle_found(ctrl, [])
    assert ctrl.wiim_good_format is None


def test_reply_with_a_real_wiim_picks_the_format(monkeypatch):
    ctrl = FakeCtrl()
    wiim_api.ensure_state(ctrl)
    wiim_api.search(ctrl)
    wiim_api.search(ctrl)           # now the second spelling is the last one sent
    monkeypatch.setattr(wiim_api, "get_status_ex", lambda ip, **k: INFO_OK)
    registered = _patch_register(monkeypatch)
    wiim_api.handle_found(ctrl, [{"addresses": ["192.168.0.154"]}])
    assert registered == ["192.168.0.154"]
    assert ctrl.wiim_good_format == ("linkplay", "tcp")


def test_scan_network_returns_only_addresses_that_answer_as_a_wiim(monkeypatch):
    ctrl = FakeCtrl()
    monkeypatch.setattr(wiim_api, "port_open", lambda ip, **k: ip in ("192.168.0.1", "192.168.0.154"))
    monkeypatch.setattr(wiim_api, "get_status_ex",
                        lambda ip, **k: INFO_OK if ip == "192.168.0.154" else None)
    hosts = ["192.168.0.%d" % i for i in range(1, 255)]
    assert wiim_api.scan_network(ctrl, hosts=hosts) == [("192.168.0.154", INFO_OK)]
    assert wiim_api.scan_network(ctrl, hosts=[]) == []


def test_scan_does_nothing_when_the_plugin_is_stopping(monkeypatch):
    ctrl = FakeCtrl()
    ctrl.wiim_stopping = True
    monkeypatch.setattr(wiim_api, "port_open", lambda ip, **k: True)
    monkeypatch.setattr(wiim_api, "get_status_ex", lambda ip, **k: INFO_OK)
    assert wiim_api.scan_network(ctrl, hosts=["192.168.0.5"]) == []


def test_recover_moves_only_the_lost_wiim(monkeypatch):
    node = FakeNode()
    ctrl = FakeCtrl([node])
    wiim_api.ensure_state(ctrl)
    monkeypatch.setattr(wiim_api, "scan_network", lambda c, hosts=None: [
        ("192.168.0.99", INFO_OTHER), ("192.168.0.154", INFO_OK)])
    registered = _patch_register(monkeypatch)
    assert wiim_api.recover(ctrl) == 1
    assert registered == ["192.168.0.154"]          # the other speaker is not touched
    assert node.wiim_ip == "192.168.0.154" and node.fails == 0
    assert ctrl.searches, "the platform search is asked too"
    assert ctrl.wiim_recovering is False
    assert "wiim_lost" not in ctrl.poly.Notices.items
    time.sleep(0.2)
    assert node.polled == 1                          # checked straight away, not on the next poll


def test_recover_reports_when_it_cannot_find_the_wiim(monkeypatch):
    node = FakeNode()
    ctrl = FakeCtrl([node])
    wiim_api.ensure_state(ctrl)
    monkeypatch.setattr(wiim_api, "scan_network", lambda c, hosts=None: [])
    registered = _patch_register(monkeypatch)
    assert wiim_api.recover(ctrl) == 0
    assert registered == []
    banner = ctrl.poly.Notices.items["wiim_lost"]
    assert "WiiM Pro Plus-63D6" in banner and "192.168.0.149" in banner


def test_recover_is_throttled(monkeypatch):
    node = FakeNode()
    ctrl = FakeCtrl([node])
    wiim_api.ensure_state(ctrl)
    scans = []
    monkeypatch.setattr(wiim_api, "scan_network", lambda c, hosts=None: scans.append(1) or [])
    _patch_register(monkeypatch)
    assert wiim_api.recovery_due(ctrl) is True
    wiim_api.recover(ctrl)
    assert wiim_api.recovery_due(ctrl) is False      # just tried
    assert wiim_api.recover(ctrl) == 0
    assert len(scans) == 1
    ctrl.wiim_last_recovery = time.time() - wiim_api.RECOVERY_COOLDOWN - 1
    assert wiim_api.recovery_due(ctrl) is True
    ctrl.wiim_recovering = True
    assert wiim_api.recovery_due(ctrl) is False      # one at a time


def test_recovery_not_due_when_nothing_is_lost_or_when_stopping():
    ctrl = FakeCtrl([FakeNode(fails=0)])
    wiim_api.ensure_state(ctrl)
    assert wiim_api.recovery_due(ctrl) is False
    ctrl.wiim_nodes["x"] = FakeNode(fails=2)
    assert wiim_api.recovery_due(ctrl) is False      # 2 misses is not lost yet
    ctrl.wiim_nodes["x"].fails = 3
    assert wiim_api.recovery_due(ctrl) is True
    ctrl.wiim_stopping = True
    assert wiim_api.recovery_due(ctrl) is False


def test_force_recover_adds_every_wiim_it_finds(monkeypatch):
    ctrl = FakeCtrl()
    wiim_api.ensure_state(ctrl)
    monkeypatch.setattr(wiim_api, "scan_network", lambda c, hosts=None: [
        ("192.168.0.154", INFO_OK), ("192.168.0.99", INFO_OTHER)])
    registered = _patch_register(monkeypatch)
    ctrl.wiim_last_recovery = time.time()            # force ignores the cooldown
    assert wiim_api.recover(ctrl, force=True) == 0   # nothing was 'lost', so none counted as recovered
    assert registered == ["192.168.0.154", "192.168.0.99"]


def test_banner_clears_when_the_wiim_answers_again():
    node = FakeNode()
    ctrl = FakeCtrl([node])
    wiim_api.ensure_state(ctrl)
    wiim_api._update_lost_notice(ctrl)
    assert "wiim_lost" in ctrl.poly.Notices.items
    node.fails = 0
    wiim_api._update_lost_notice(ctrl)
    assert "wiim_lost" not in ctrl.poly.Notices.items


def test_a_node_without_a_known_mac_is_never_matched(monkeypatch):
    node = FakeNode(mac="")
    node.address = "wmanual"
    ctrl = FakeCtrl([node])
    wiim_api.ensure_state(ctrl)
    monkeypatch.setattr(wiim_api, "scan_network", lambda c, hosts=None: [("192.168.0.154", INFO_OK)])
    registered = _patch_register(monkeypatch)
    assert wiim_api.recover(ctrl) == 0
    assert registered == []
