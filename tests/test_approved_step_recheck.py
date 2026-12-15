"""An approved browser step whose page went stale while the owner decided (13 Dec 2026: "Observation expired" on Calendar)."""
import time

import pytest

from smara.managed_browser import StaleObservation
from smara.native_browser import OBS_MAX_AGE_S, NativeBrowser


def _look(ident, elements, *, age=0.0, url="https://example.com/cal"):
    return {"observation_id": ident, "session_id": "s1", "tab_id": "t", "url": url, "title": "", "timestamp": time.time() - age,
            "generation": 1, "elements": elements, "listing": "", "total_controls": len(elements), "body_text": "",
            "screenshot": "", "screenshot_sha256": ""}


class _Engine:
    def __init__(self, url, fresh): self.url = url; self.fresh = fresh; self.looks = 0
    def current_url(self, _session): return self.url
    def observe(self, _session): self.looks += 1; return self.fresh


def _browser(tmp_path, old, engine):
    browser = NativeBrowser(tmp_path, ["https://example.com"])
    browser.engine = engine; browser.session = "s1"
    browser.present(old)
    return browser


SAVE = {"role": "button", "name": "Save"}


def test_a_step_approved_after_the_page_aged_runs_on_a_fresh_look_at_the_same_control(tmp_path):
    old = _look("o1", {"7": SAVE}, age=OBS_MAX_AGE_S + 60)
    engine = _Engine(old["url"], _look("o2", {"3": {"role": "link", "name": "Help"}, "9": SAVE}))
    browser = _browser(tmp_path, old, engine)
    args = browser.still_there({"observation_id": "o1", "ref": "7", "action": "click"})
    assert args == {"observation_id": "o2", "ref": "9", "action": "click"} and engine.looks == 1
    assert browser.latest["observation"]["observation_id"] == "o2"


@pytest.mark.parametrize("fresh", [{"3": {"role": "link", "name": "Help"}}, {"1": SAVE, "2": SAVE}],
                         ids=["control gone", "now two of them"])
def test_the_approved_step_stops_when_the_control_is_gone_or_ambiguous(tmp_path, fresh):
    old = _look("o1", {"7": SAVE}, age=OBS_MAX_AGE_S + 60)
    browser = _browser(tmp_path, old, _Engine(old["url"], _look("o2", fresh)))
    with pytest.raises(StaleObservation, match="changed while the owner was deciding"):
        browser.still_there({"observation_id": "o1", "ref": "7", "action": "click"})


def test_a_fresh_page_another_address_or_another_look_is_left_to_the_usual_checks(tmp_path):
    fresh_page = _look("o1", {"7": SAVE})
    engine = _Engine(fresh_page["url"], _look("o2", {"9": SAVE}))
    browser = _browser(tmp_path, fresh_page, engine)
    same = {"observation_id": "o1", "ref": "7", "action": "click"}
    assert browser.still_there(same) is same                                  # young enough: nothing to do
    old = _look("o1", {"7": SAVE}, age=OBS_MAX_AGE_S + 60)
    browser = _browser(tmp_path, old, _Engine("https://example.com/other", _look("o2", {"9": SAVE})))
    assert browser.still_there(same) is same                                  # the tab moved: the usual "Page changed" refusal follows
    browser = _browser(tmp_path, old, _Engine(old["url"], _look("o2", {"9": SAVE})))
    other = {"observation_id": "o0", "ref": "7", "action": "click"}
    assert browser.still_there(other) is other and browser.engine.looks == 0  # not the latest look: "Observation expired" follows
