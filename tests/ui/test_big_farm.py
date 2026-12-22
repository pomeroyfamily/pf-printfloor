"""A big farm: 60 printers (one with a very long name). Every view still fits, nothing is cut off, and the page
stays quick: it loads fast and live updates never freeze it."""
import pytest

from .conftest import WIDTHS

LOOKS = ["b"]                  # the new look is the only look (0.24.0)
VIEWS = {"old": ["full", "compact", "list"], "b": ["full", "compact", "lanes", "list"]}
CASES = [(lk, v, w, h) for lk in LOOKS for v in VIEWS[lk] for (w, h) in (WIDTHS[0], WIDTHS[1], WIDTHS[3])]

LONG_TASKS = """() => new Promise(done => {
  const slow = [];
  new PerformanceObserver(l => l.getEntries().forEach(e => slow.push(Math.round(e.duration)))).observe({type: 'longtask', buffered: true});
  setTimeout(() => done(slow), 6000);                    // two live updates from every printer
})"""


@pytest.mark.parametrize("look,view,w,h", CASES, ids=[f"{a}-{b}-{c}" for a, b, c, _ in CASES])
def test_big_farm_fits_and_stays_quick(screen, big_url, look, view, w, h):
    s = screen(w, h, look, True, {"view": view}, url=big_url)
    s.open()
    assert s.page.eval_on_selector_all(".card", "c => c.length") >= 60
    load = s.page.evaluate("() => performance.getEntriesByType('navigation')[0].duration || 0")
    problems = s.check()
    assert problems == [] and s.errors == [], "\n".join(problems + s.errors)
    slow = s.page.evaluate(LONG_TASKS)
    assert max(slow, default=0) < 400, f"the page froze for {max(slow)} ms while printers reported in: {slow}"
    assert load < 5000, f"took {load:.0f} ms to load"
