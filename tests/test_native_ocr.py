"""Words read off the picture: found, placed, clicked by number, and never a way around an approval."""
import io
import os
import pytest
from PIL import Image, ImageDraw, ImageFont
from smara import native_computer as nc, native_ocr as ocr
from tests.test_native_computer import act, element, setup  # noqa: F401 - the fixture


def picture(*marks, size=(400, 300)):
    image = Image.new("RGB", size, "white"); draw = ImageDraw.Draw(image)
    for x1, y1, x2, y2 in marks: draw.rectangle((x1, y1, x2, y2), fill="black")
    out = io.BytesIO(); image.save(out, "PNG"); return out.getvalue()


ADD = {"text": "ADD", "rect": [300, 100, 340, 116]}
PAY = {"text": "Proceed to pay", "rect": [200, 250, 340, 266]}


@pytest.fixture
def page(setup):  # noqa: F811
    """A page that tells Windows about its search box, but not about its ADD buttons."""
    computer, backend, _, tmp = setup
    backend.window["app"] = "brave.exe"; backend.title = "Menu"; backend.shot = picture((300, 100, 340, 116)); backend.words = [ADD, PAY]; backend.reads = 0
    backend.elements = [element(0, "Document", "Menu", (0, 40, 400, 300)), element(1, "Text", "Farmhouse Pizza", (10, 90, 200, 110))]
    look = backend.observe
    def observe(target, identity, screenshot=True, text=True):
        out = look(target, identity, screenshot, text)
        return {**out, "elements": out["elements"] if text else [], "image": backend.shot if screenshot else None, "fingerprint": "tree" + str(len(backend.elements))}
    def read_words(image): backend.reads += 1; return [dict(w) for w in backend.words]
    backend.observe, backend.read_words = observe, read_words
    return computer, backend


def index_of(computer, name): return next(e["index"] for e in computer.latest["elements"] if e["name"] == name)


def test_a_button_the_page_does_not_describe_is_listed_and_clicked_at_its_exact_place(page):
    computer, backend = page
    out = computer.call("computer_observe", {"window_id": "7"})
    assert 'PictureText "ADD" @300,100 40x16' in out["tree"]
    act(computer, {"action": "click", "element_index": index_of(computer, "ADD")})
    assert ("click", 320, 108, "left", 1) in backend.calls


def test_words_on_the_picture_that_pay_still_need_the_owner(page):
    computer, backend = page
    computer.observe("7"); pay = index_of(computer, "Proceed to pay")
    for args in ({"element_index": pay}, {"x": 250, "y": 258}):          # by its number, or by a point on it
        with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {"action": "click", **args})
    assert not [c for c in backend.calls if c[0] == "click"]


def test_nothing_is_clicked_when_that_place_changed_since_the_look(page):
    computer, backend = page
    computer.observe("7"); add = index_of(computer, "ADD")
    backend.shot = picture()
    with pytest.raises(ValueError, match="screen changed where .ADD."): act(computer, {"action": "click", "element_index": add})
    assert not [c for c in backend.calls if c[0] == "click"]


def test_a_panel_the_tree_does_not_mention_is_read_after_the_click(page):
    computer, backend = page
    backend.words = []; computer.observe("7"); reads = backend.reads
    click = backend.click
    def opens(*a, **k): click(*a, **k); backend.shot = picture((150, 0, 400, 300)); backend.words = [{"text": "Choose a crust", "rect": [200, 60, 320, 76]}]
    backend.click = opens
    out = act(computer, {"action": "click", "x": 20, "y": 200})
    assert backend.reads == reads + 1 and "Choose a crust" in out["tree"]
    assert out["effect"]["changed_picture"] is True and "PictureText" in out["effect"]["note"]


def test_a_click_that_changed_nothing_is_called_a_miss_not_a_broken_button(page):
    computer, backend = page
    backend.words = []; computer.observe("7"); reads = backend.reads
    out = act(computer, {"action": "click", "x": 20, "y": 200})
    assert out["effect"]["changed_picture"] is False and "missed" in out["effect"]["note"] and backend.reads == reads


def test_several_steps_can_include_words_on_the_picture(page):
    computer, backend = page
    out = computer.observe("7"); add = index_of(computer, "ADD")
    done = computer.call("computer_steps", {"observation_id": out["observation_id"], "steps": [{"action": "press_key", "key": "Tab"}, {"action": "click", "element_index": add}]})
    assert done["steps_done"] == 2 and ("click", 320, 108, "left", 1) in backend.calls


def test_words_are_not_a_box(page):
    computer, _ = page
    computer.observe("7"); add = index_of(computer, "ADD")
    with pytest.raises(ValueError, match="click it, then use type_text"): act(computer, {"action": "set_value", "element_index": add, "value": "x"})


def test_only_what_the_tree_leaves_out_is_added():
    page = element(0, "Document", "Farmhouse Pizza ADD", (0, 40, 400, 300))
    known = [page, element(1, "Text", "Farmhouse Pizza", (10, 90, 200, 110)), element(2, "Edit", "Password", (10, 200, 200, 220), sensitive=True)]
    found = [{"text": "Farmhouse Pizza", "rect": [12, 92, 150, 108]}, ADD, {"text": "Tab title", "rect": [10, 5, 80, 20]},
             {"text": "hunter2", "rect": [12, 202, 80, 218]}, {"text": "|", "rect": [50, 150, 52, 160]}]
    assert [i["text"] for i in ocr.unseen(found, known)] == ["ADD"]


def test_a_wide_gap_on_one_line_is_two_pieces():
    line = [["Veg", 10, 10, 40, 24], ["Pizza", 46, 10, 90, 24], ["ADD", 300, 10, 340, 24]]
    assert [(p["text"], p["rect"]) for p in ocr.pieces([line])] == [("Veg Pizza", [10, 10, 90, 24]), ("ADD", [300, 10, 340, 24])]
    assert ocr.pieces(None) == [] and ocr.pieces([None, [["x"]]]) == []


def test_pictures_are_compared_where_it_matters():
    plain, mark = picture(), picture((300, 100, 340, 116))
    assert ocr.differs(plain, plain) is False and ocr.differs(plain, mark) is True
    assert ocr.differs(plain, mark, (0, 0, 100, 50)) is False and ocr.differs(plain, mark, (296, 96, 344, 120)) is True
    assert ocr.differs(None, plain) is None and ocr.differs(plain, picture(size=(10, 10))) is None and ocr.differs(b"x", b"y") is None


@pytest.mark.skipif(os.name != "nt", reason="Windows' own text reader")
def test_windows_reads_a_button_and_its_place():
    image = Image.new("RGB", (800, 300), "white"); draw = ImageDraw.Draw(image)
    draw.text((600, 120), "ADD", fill="green", font=ImageFont.truetype("arialbd.ttf", 26))
    out = io.BytesIO(); image.save(out, "PNG")
    found = ocr.read(out.getvalue())
    if not found: pytest.skip("no reading language is installed on this PC")
    add = next(i for i in found if i["text"] == "ADD")
    assert 595 <= add["rect"][0] <= 610 and 115 <= add["rect"][1] <= 135 and ocr.read(b"not a picture") == []


def test_the_list_reads_top_to_bottom_with_a_tiles_words_under_the_tile(page):
    """31 Dec 2026: the window was read level by level, so the reels came before the profile above them, and the first reel's
    words ("NEW ARRIVALS") were at the end of the list, apart from its tile. The job opened a later reel as the newest."""
    computer, backend = page
    backend.title = "Instagram"
    backend.elements = [element(0, "Document", "Instagram", (0, 40, 400, 300), order=[0]),
                        element(1, "Hyperlink", "View Count Icon 11", (0, 150, 190, 290), order=[0, 1, 0, 0]),       # first reel
                        element(2, "Hyperlink", "View Count Icon 187", (200, 150, 390, 290), order=[0, 1, 0, 1]),
                        element(3, "Hyperlink", "example_shop", (10, 50, 120, 70), order=[0, 0])]                 # the profile, above
    backend.words = [{"text": "NEW ARRIVALS,", "rect": [20, 260, 120, 276]}, {"text": "Weekend offer", "rect": [220, 260, 330, 276]},
                     {"text": "Watermark of the site", "rect": [250, 80, 390, 96]}]
    tree = computer.call("computer_observe", {"window_id": "7"})["tree"].splitlines()
    names = [line.split('"')[1] for line in tree]
    assert names == ["Instagram", "example_shop", "View Count Icon 11", "NEW ARRIVALS,", "View Count Icon 187", "Weekend offer",
                     "Watermark of the site"]                    # words on no control go last
    under = next(line for line in tree if "ARRIVALS" in line)
    assert under.startswith(" ") and "PictureText" in under      # indented under its tile
    act(computer, {"action": "click", "element_index": index_of(computer, "NEW ARRIVALS,")})
    assert ("click", 70, 268, "left", 1) in backend.calls       # still clicked at its own place
