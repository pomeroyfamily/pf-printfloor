"""Details: the address to copy, the controls and the filament up front; the rest in rows that open (Danny, 2026-12-31)."""
import os

import pytest

SIZES = [(1440, 900), (390, 844)]
PLUG = """(id) => { const p = state.printers.find((x) => x.id === id);
  p.power = {device: 'd', name: 'Plug 1', on: true, online: true, checked_at: new Date().toISOString()};
  p.control = {supported: true, panel: true};
  p.autocycle = {enabled: true, time: '06:00', idle_min: 30};
  state.govee = {linked: true, plugs: [{device: 'd', name: 'Plug 1', on: true, online: true, printer_id: id}], suggestions: {}};
  state.powerLog[id] = [{at: new Date().toISOString(), action: 'on', ok: true, note: 'automatic power cycle'}]; openDetails(id); }"""


@pytest.fixture(params=SIZES, ids=["desktop", "phone"])
def det(request, screen):
    s = screen(*request.param, axe=True).open()
    s.id = s.page.evaluate("(state.printers.find((p) => p.status?.state === 'printing' && p.status.filament?.length) || state.printers[0]).id")
    s.page.evaluate(PLUG, s.id)
    s.page.wait_for_selector("#detailsDlg[open]")
    s.page.wait_for_timeout(300)
    yield s
    assert s.errors == []


def shot(s, name):
    if os.environ.get("SHOTS"):
        s.page.screenshot(path=f"{os.environ['SHOTS']}/{name}-{s.page.viewport_size['width']}.png")


def test_what_he_uses_is_in_view_and_the_rest_is_closed(det):
    s, p = det, det.page
    shot(s, "details")
    for sel in ("#detailsIp", "#ctlSec [data-ctl=pause]", "#ctlSec [data-power=off]", '[data-sec="filament"] h3'):
        box = p.locator(sel).bounding_box()
        assert box and box["y"] + box["height"] <= p.viewport_size["height"], sel
    assert p.locator("#detailsBody .fold[open]").count() == 0 and p.locator("#detailsBody .fold:visible").count() >= 8
    assert "Daily at 6:00" in p.inner_text('.fold[data-sec="plug"] summary')
    dlg = p.query_selector("#detailsDlg")
    assert s.check(dlg) == []
    for row in p.locator("#detailsBody .fold:visible > summary").all():
        row.click()
    p.wait_for_timeout(300)
    shot(s, "details-open")
    assert s.check(dlg) == []


def test_the_address_copies(det):
    s, p = det, det.page
    p.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")      # as on a plain-http address
    p.evaluate("document.addEventListener('copy', () => { window.copied = document.getSelection().toString() || document.activeElement.value; })")
    s.press("#detailsIp")
    assert p.inner_text("#detailsIp span") == "Copied"
    assert p.evaluate("window.copied") == p.evaluate("(id) => state.printers.find((x) => x.id === id).host", s.id)


def test_open_rows_stay_open_and_typing_is_left_alone(det):
    s, p = det, det.page
    s.press('.fold[data-sec="edit"] > summary')
    p.fill('#editForm [name=host]', "10.9.8.7")
    # The printer reports something new while typing, and a problem shows up after it
    p.evaluate("renderCtl(state.detailsId)")
    p.locator('.fold[data-sec="edit"] > summary').focus()
    p.evaluate("(id) => { const st = state.printers.find((x) => x.id === id).status; st.state = 'paused'; st.reason = 'Filament ran out'; renderDetails(); }", s.id)
    assert "Filament ran out" in p.inner_text(".det-problem") and p.input_value('#editForm [name=host]') == "10.9.8.7"
    assert p.input_value('#editForm [name=name]') == p.inner_text("#detailsTitle")
    p.evaluate("$('#detailsDlg').close(); openDetails(state.printers[1].id)")
    assert p.locator('.fold[data-sec="edit"][open]').count() == 1
    s.press('.fold[data-sec="edit"] > summary')
    assert p.evaluate("localStorage.getItem('detailsOpen')") == "[]"
