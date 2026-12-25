"""The control panel: AMS slots in a box of their own, and nothing typed gets lost without a question (Danny, 2026-12-24)."""
import json

import pytest

from .conftest import Screen

SIZES = [(1440, 900), (390, 844)]


@pytest.fixture(params=SIZES, ids=["desktop", "phone"])
def panel(request, browser, pf_url):
    s = Screen(browser, pf_url, *request.param)
    info = {"family": "bambu", "light": "on", "speed": 2, "speeds": {"1": "Silent", "2": "Standard"}, "state": "idle", "dev_mode": "on",
            "heaters": [{"key": "nozzle", "label": "Nozzle", "target": 0}, {"key": "bed", "label": "Bed", "target": 0}],
            "fans": [{"key": "part", "label": "Part cooling", "percent": 0}], "upload": None, "start": True, "upload_types": [".3mf"],
            "materials": ["PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC", "PVA", "PLA-CF", "PETG-CF"],
            "slots": [{"ams_id": 0, "tray_id": k, "tray": k, "label": f"A{k + 1}", "material": m, "color": c, "present": True}
                      for k, (m, c) in enumerate([("PETG", "#161616"), ("PETG", "#F4EE2A"), ("PLA SILK", "#FFFFFF"), (None, None)])]}
    sent, fail = [], []

    def answer(route):
        if route.request.method == "GET":
            return route.fulfill(json=info)
        sent.append(json.loads(route.request.post_data))
        if fail:
            return route.fulfill(status=409, json={"detail": fail[0]})
        route.fulfill(json={"ok": True, "message": "Done."})
    s.page.route("**/api/printers/*/panel", answer)
    s.open()
    s.info, s.sent, s.fail = info, sent, fail
    s.page.evaluate("openPanel(state.printers[0].id)")
    s.page.wait_for_selector(".pnl-slot")
    yield s
    assert [e for e in s.errors if "409" not in e] == []
    s.close()


def test_a_slot_opens_a_box_and_one_save_sends_type_and_color(panel):
    s, p = panel, panel.page
    assert s.check(p.query_selector("#panelDlg")) == []
    s.press(".pnl-slot >> nth=1")
    assert p.inner_text("#slotTitle") == "Slot A2" and p.is_disabled("#slotSave") and s.check(p.query_selector("#slotDlg")) == []
    s.press('#slotKinds [data-m="PLA"]')
    s.press('#slotColors [aria-label="Red"]')
    assert "Not saved yet" in p.inner_text("#slotNow") and p.is_enabled("#slotSave") and s.sent == []
    s.press("#slotSave")
    p.wait_for_selector("#slotDlg", state="hidden")
    assert s.sent == [{"action": "slot", "ams_id": 0, "tray_id": 1, "material": "PLA", "color": "#C12E1F"}]
    p.wait_for_timeout(1800)                                # the printer still reports the old one: what was saved stays
    assert "PLA" in p.inner_text(".pnl-slot >> nth=1") and "A2 saved: PLA, Red." in p.inner_text("#panelBody")
    s.press("#panelDlg [data-close]")                       # nothing left to ask about
    assert not p.is_visible("#panelDlg")


def test_leaving_the_box_with_changes_asks_first(panel):
    s, p = panel, panel.page
    s.press(".pnl-slot >> nth=0")
    s.press("#slotDlg .modal-foot [data-close]")            # no change, no question
    assert not p.is_visible("#slotDlg")
    ways = [lambda: s.press("#slotDlg .modal-foot [data-close]"), lambda: s.press("#slotDlg .modal-head [data-close]"),
            lambda: p.keyboard.press("Escape"), lambda: p.keyboard.press("Escape"), lambda: p.mouse.click(4, 4)]
    s.press(".pnl-slot >> nth=0")
    s.press('#slotKinds [data-m="ASA"]')
    for way in ways:
        way()
        p.wait_for_selector(".pf-ask")
        assert "ASA, Black" in p.inner_text(".pf-ask")
        s.press(".pf-ask .btn >> nth=0")                    # Keep editing
        assert p.is_visible("#slotDlg") and p.get_attribute('#slotKinds [data-m="ASA"]', "aria-pressed") == "true"
    s.press("#slotDlg .modal-foot [data-close]")
    s.press(".pf-ask [data-yes]")
    assert not p.is_visible("#slotDlg") and s.sent == [] and "PETG" in p.inner_text(".pnl-slot >> nth=0")


def test_a_refused_save_stays_open_and_says_so(panel):
    s, p = panel, panel.page
    s.fail.append("Developer Mode is off")
    s.press(".pnl-slot >> nth=3")
    s.press('#slotKinds [data-m="PLA"]')
    assert p.is_disabled("#slotSave")                       # an empty slot needs both
    s.press('#slotColors [aria-label="White"]')
    s.press("#slotSave")
    p.wait_for_selector("#slotMsg:not(:empty)")
    assert p.inner_text("#slotMsg") == "Not saved: Developer Mode is off" and p.is_enabled("#slotSave")


def test_a_type_that_is_not_on_the_list_is_not_changed_to_another(panel):
    s, p = panel, panel.page
    s.press(".pnl-slot >> nth=2")
    assert "PLA SILK" in p.inner_text("#slotNow") and p.locator('#slotKinds [aria-pressed="true"]').count() == 0


def test_a_number_not_sent_shows_it_stays_and_is_asked_about(panel):
    s, p = panel, panel.page
    p.fill('[data-heater="bed"]', "60")
    row = p.locator(".pnl-set", has=p.locator('[data-heater="bed"]'))
    assert row.locator(".pnl-unsent").is_visible() and "primary" in row.locator(".btn").get_attribute("class")
    p.fill('[data-fan="part"]', "40")
    s.press('[data-fan="part"] ~ .btn')                     # sending one refreshes the panel; the other stays
    p.wait_for_timeout(1900)
    assert p.input_value('[data-heater="bed"]') == "60" and row.locator(".pnl-unsent").is_visible()
    s.press("#panelDlg [data-close]")
    p.wait_for_selector(".pf-ask")
    assert "Bed 60 °C" in p.inner_text(".pf-ask") and "Part" not in p.inner_text(".pf-ask")
    s.press(".pf-ask .btn >> nth=0")
    assert p.is_visible("#panelDlg")
    p.press('[data-heater="bed"]', "Enter")
    row.locator(".pnl-unsent").wait_for(state="hidden")
    assert {"action": "temp", "heater": "bed", "target": 60} in s.sent
    s.press("#panelDlg [data-close]")
    assert not p.is_visible("#panelDlg")
