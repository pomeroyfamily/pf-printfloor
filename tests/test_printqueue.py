import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import config
from app.cloud import bambu as bc
from app.manager import Manager
from app.models import ConnState, FilamentSlot, FilamentUnit, JobState, PrinterStatus, Temperature
from app.printqueue import detect_slots, detect_toolheads, norm_name, warnings_for
from app.web import create_app

BAMBU = {"driver": "bambu.p1p", "name": "P1-1", "host": "10.0.0.189", "serial": "01S099000000014",
         "secrets": {"access_code": "aaaa1111"}}
PNG = b"\x89PNG\r\n\x1a\nfake"


def make_3mf(path, plates):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        for n in plates:
            z.writestr(f"Metadata/plate_{n}.png", PNG + str(n).encode())


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "THUMB_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(Manager, "_start", lambda self, cfg: None)
    bc.set_account(None)
    models = tmp_path / "models"
    (models / "Grinch").mkdir(parents=True)
    make_3mf(models / "XL Grinch.3mf", [1, 2, 3])
    make_3mf(models / "Grinch" / "a.3mf", [1])
    (models / "Grinch" / "b.stl").write_bytes(b"solid x")
    (models / ".hidden").mkdir()
    (tmp_path / "secret.3mf").write_bytes(b"x")
    with TestClient(create_app(tmp_path / "db.sqlite", start_drivers=False, ssdp_ports=())) as c:
        c.models = models
        yield c
    bc.set_account(None)


def setup_loc(c):
    r = c.put("/api/pq/settings", json={"locations": [{"id": "nas", "name": "NAS", "path": str(c.models),
                                                       "show_as": "Y:\\3DPrint"}]})
    assert r.status_code == 200, r.text


def cats(c):
    return {x["name"]: x for x in c.get("/api/pq/board").json()["categories"]}


def test_default_board(env):
    b = env.get("/api/pq/board").json()
    assert b["enabled"] and [x["name"] for x in b["categories"]] == ["Next", "Customer", "Resupply", "Filler"]
    assert b["printers"] == [] and b["inbox_count"] == 0 and b["settings"]["done_days"] == 3


def test_idea_ticket_copies_and_menu(env):
    nxt = cats(env)["Next"]["id"]
    made = env.post("/api/pq/tickets", json={"name": "Christmas minis", "category_id": nxt,
                                             "rows": [{"copies": 3, "colors": 2}]}).json()
    assert len(made) == 3 and all(t["name"] == "Christmas minis" and t["file_kind"] == "none" for t in made)
    dup = env.post(f"/api/pq/tickets/{made[0]['id']}/duplicate").json()
    order = [t["id"] for t in cats(env)["Next"]["tickets"]]
    assert order == [made[0]["id"], dup["id"], made[1]["id"], made[2]["id"]]     # right after the original
    assert env.delete(f"/api/pq/tickets/{dup['id']}").status_code == 204
    assert len(cats(env)["Next"]["tickets"]) == 3
    env.post(f"/api/pq/tickets/{dup['id']}/undo")
    assert len(cats(env)["Next"]["tickets"]) == 4
    assert env.post("/api/pq/tickets", json={"name": ""}).status_code == 400


def test_browse_stays_inside_location(env):
    setup_loc(env)
    root = env.get("/api/pq/browse", params={"loc": "nas"}).json()
    assert [(e["name"], e["kind"]) for e in root["entries"]] == [("Grinch", "folder"), ("XL Grinch.3mf", "3mf")]
    assert root["shown"] == "Y:\\3DPrint"
    sub = env.get("/api/pq/browse", params={"loc": "nas", "path": "Grinch"}).json()
    assert [e["name"] for e in sub["entries"]] == ["a.3mf", "b.stl"] and sub["parent"] == ""
    assert env.get("/api/pq/browse", params={"loc": "nas", "path": "../"}).status_code == 400
    assert env.get("/api/pq/image", params={"loc": "nas", "path": "../secret.3mf"}).status_code == 400


def test_file_ticket_plates_names_memory_and_images(env):
    setup_loc(env)
    info = env.post("/api/pq/fileinfo", json={"loc": "nas", "path": "XL Grinch.3mf"}).json()
    assert info["plates"] == [1, 2, 3] and info["name"] == "XL Grinch" and not info["remembered"]
    assert info["shown"] == "Y:\\3DPrint\\XL Grinch.3mf"
    made = env.post("/api/pq/tickets", json={
        "name": "Grinch XL", "source": {"loc": "nas", "path": "XL Grinch.3mf"},
        "rows": [{"plate": 2, "colors": 4, "multi": True, "min_size": "Standard", "copies": 2},
                 {"plate": 3}]}).json()
    assert [t["name"] for t in made] == ["Grinch XL : plate 2"] * 2 + ["Grinch XL : plate 3"]
    assert made[0]["path_shown"] == "Y:\\3DPrint\\XL Grinch.3mf" and made[0]["has_image"]
    img = env.get(f"/api/pq/tickets/{made[0]['id']}/image")
    assert img.status_code == 200 and img.content == PNG + b"2"
    again = env.post("/api/pq/fileinfo", json={"pasted": "Y:\\3DPrint\\XL Grinch.3mf"}).json()
    assert again["loc"] == "nas" and again["name"] == "Grinch XL" and again["remembered"]
    assert again["rows"]["2"]["colors"] == 4 and again["rows"]["2"]["multi"] is True

    # single-plate file: no picker, no ": plate N", picture still shows
    one = env.post("/api/pq/tickets", json={"source": {"loc": "nas", "path": "Grinch/a.3mf"}}).json()[0]
    assert one["name"] == "a" and one["plate"] == 1
    assert env.get(f"/api/pq/tickets/{one['id']}/image").content == PNG + b"1"
    # folder: first plate of the first 3MF
    fold = env.post("/api/pq/tickets", json={"source": {"loc": "nas", "path": "Grinch"}}).json()[0]
    assert fold["file_kind"] == "folder" and env.get(f"/api/pq/tickets/{fold['id']}/image").status_code == 200
    # path from a PC only: kept as typed, no picture
    pc = env.post("/api/pq/tickets", json={"source": {"pasted": "C:\\Users\\danny\\Downloads\\owl.stl"}}).json()[0]
    assert pc["name"] == "owl" and pc["file_kind"] == "stl" and not pc["has_image"]
    assert pc["path_shown"] == "C:\\Users\\danny\\Downloads\\owl.stl"


def online(pid, units=(), tools=0):
    temps = [Temperature(key="nozzle", label="Nozzle")] + [Temperature(key=f"tool{i}", label="T") for i in range(tools)]
    return PrinterStatus(printer_id=pid, connection=ConnState.ONLINE, temps=temps, filament=list(units))


def unit(uid, kind, n, src="ams"):
    return FilamentUnit(id=uid, kind=kind, slots=[FilamentSlot(index=i, source=src) for i in range(n)])


def test_detection():
    assert detect_slots(online("a", [unit("external", "External spool", 1, "external")])) == 1
    assert detect_slots(online("a", [unit("ams0", "AMS", 4), unit("external", "External spool", 1, "external")])) == 4
    assert detect_slots(online("a", [unit("ams0", "AMS", 2)])) == 4            # empty slots still count
    assert detect_slots(online("a", [unit("ams0", "AMS", 4), unit("ams1", "AMS", 4)])) == 8
    assert detect_slots(online("a", [unit("toolheads", "Toolheads", 4, "toolhead"),
                                     unit("slicer", "From slicer", 7, "slicer")])) == 4
    assert detect_toolheads(online("a", tools=4)) == 4 and detect_toolheads(online("a")) == 1
    assert detect_slots(PrinterStatus(printer_id="a")) is None                   # offline: keep last known
    t = {"colors": 5, "multi": True, "min_size": "Large"}
    assert warnings_for(t, {"slots": 4, "toolheads": 1, "size": "Standard"}) == [
        "Needs 5 colors, has 4", "Multi-toolhead preferred", "Needs Large"]
    assert warnings_for({}, {"slots": 1, "toolheads": 1, "size": "Mini"}) == []
    assert norm_name("  XL  Grinch_plate_2.gcode.3mf") == "xl grinch_plate_2"


def test_printers_lineup_suggestions_and_counting(env):
    p = env.post("/api/printers", json=BAMBU).json()
    mgr = env.app.state.mgr
    assert env.get("/api/pq/board").json()["not_added"][0]["id"] == p["id"]
    assert env.post("/api/pq/printers", json={"printer_id": p["id"]}).json()["ok"]
    mgr.status[p["id"]] = online(p["id"], [unit("external", "External spool", 1, "external")])
    mgr.pq.observe(mgr.status[p["id"]])
    c = cats(env)
    a = env.post("/api/pq/tickets", json={"name": "Owl", "category_id": c["Filler"]["id"],
                                          "rows": [{"colors": 3}]}).json()[0]
    b = env.post("/api/pq/tickets", json={"name": "Order 12", "category_id": c["Customer"]["id"]}).json()[0]
    pr = env.get("/api/pq/board").json()["printers"][0]
    assert pr["slots"] == 1 and pr["toolheads"] == 1 and pr["size"] == "Standard"
    assert [o["name"] for o in pr["options"]] == ["Order 12", "Owl"]               # priority order
    assert pr["options"][1]["warnings"] == ["Needs 3 colors, has 1"]

    env.post(f"/api/pq/tickets/{a['id']}/assign", json={"printer_id": p["id"]})
    board = env.get("/api/pq/board").json()
    assert [t["id"] for t in board["printers"][0]["lineup"]] == [a["id"]]
    assert all(t["id"] != a["id"] for cat in board["categories"] for t in cat["tickets"])   # left the queue
    assert board["printers"][0]["lineup"][0]["warnings"] == ["Needs 3 colors, has 1"]  # warns, stays
    env.patch(f"/api/pq/printers/{p['id']}", json={"slots": 4})
    assert env.get("/api/pq/board").json()["printers"][0]["lineup"][0]["warnings"] == []

    # first print of it: the printer reports the sliced name -> inbox; link once; next one counts itself
    mgr.on_job_event({"type": "job_ended", "printer_id": p["id"], "printer": "P1-1", "result": "finished",
                      "job": "Owl_PLA_1h", "file_name": "Owl_PLA_1h.gcode.3mf", "job_id": 7})
    inbox = env.get("/api/pq/inbox").json()
    assert len(inbox) == 1 and env.get("/api/pq/board").json()["inbox_count"] == 1
    env.post(f"/api/pq/inbox/{inbox[0]['id']}", json={"action": "link", "ticket_id": a["id"]})
    board = env.get("/api/pq/board").json()
    assert board["inbox_count"] == 0 and board["done"][0]["id"] == a["id"] and board["printers"][0]["lineup"] == []

    a2 = env.post(f"/api/pq/tickets/{a['id']}/duplicate").json()
    assert a2["status"] == "queued"
    mgr.on_job_event({"type": "job_ended", "printer_id": p["id"], "result": "failed", "job": "Owl_PLA_1h"})
    assert env.get("/api/pq/board").json()["inbox_count"] == 0                     # failures don't count
    mgr.on_job_event({"type": "job_ended", "printer_id": p["id"], "result": "finished", "job": "Owl_PLA_1h",
                      "file_name": "owl_pla_1h.3mf", "job_id": 8})
    assert env.get("/api/pq/board").json()["done"][0]["id"] == a2["id"]

    # print nobody planned: new ticket (done) / not a job
    mgr.on_job_event({"type": "job_ended", "printer_id": p["id"], "result": "finished", "job": "Calibration"})
    mgr.on_job_event({"type": "job_ended", "printer_id": p["id"], "result": "finished", "job": "Test cube"})
    i1, i2 = env.get("/api/pq/inbox").json()
    env.post(f"/api/pq/inbox/{i1['id']}", json={"action": "new"})
    env.post(f"/api/pq/inbox/{i2['id']}", json={"action": "dismiss"})
    assert env.get("/api/pq/board").json()["inbox_count"] == 0

    # printer leaves PQ: its line-up goes back to the queue
    env.post(f"/api/pq/tickets/{b['id']}/assign", json={"printer_id": p["id"]})
    assert env.delete(f"/api/pq/printers/{p['id']}").status_code == 204
    assert any(t["id"] == b["id"] for t in cats(env)["Customer"]["tickets"])


def test_categories_views_and_drag(env):
    c = cats(env)
    ids = [t["id"] for t in env.post("/api/pq/tickets", json={"name": "Zed", "category_id": c["Filler"]["id"],
                                                               "rows": [{"copies": 2}]}).json()]
    nxt = env.post("/api/pq/tickets", json={"name": "Apple", "category_id": c["Next"]["id"]}).json()[0]["id"]
    # drag Apple into Filler at the top
    env.put(f"/api/pq/categories/{c['Filler']['id']}/order", json={"ids": [nxt] + ids})
    assert [t["name"] for t in cats(env)["Filler"]["tickets"]] == ["Apple", "Zed", "Zed"]
    assert env.put(f"/api/pq/categories/{c['Filler']['id']}/view",
                   json={"sort": "za", "filter": {"max_colors": 4, "sizes": ["Mini", "bogus"]}}).status_code == 200
    f = cats(env)["Filler"]
    assert f["sort"] == "za" and f["filter"] == {"max_colors": 4, "sizes": ["Mini"]}
    # rename / reprioritize / remove (tickets move where asked)
    items = [{"id": x["id"], "name": x["name"], "priority": x["priority"]} for x in env.get("/api/pq/board").json()
             ["categories"] if x["name"] != "Filler"]
    items[0]["name"] = "Up next"
    items.append({"name": "Markets", "priority": 2, "ref": "new1"})
    out = env.put("/api/pq/categories", json={"categories": items, "moves": {f["id"]: "new1"}}).json()
    assert [x["name"] for x in out] == ["Up next", "Customer", "Resupply", "Markets"]
    assert len(cats(env)["Markets"]["tickets"]) == 3
    assert env.put("/api/pq/categories", json={"categories": []}).status_code == 400


def test_settings_validation_and_page(env):
    assert env.put("/api/pq/settings", json={"locations": [{"name": "x", "path": "relative"}]}).status_code == 400
    assert env.put("/api/pq/settings", json={"enabled": False, "done_days": 5}).json()["enabled"] is False
    page = env.get("/").text
    assert 'src="/static/pq.js?v=' in page and 'href="/static/pq.css?v=' in page


def test_compose_path_mapping(env, monkeypatch):
    setup_loc(env)                                    # one set in the app earlier: still works alongside
    old = env.post("/api/pq/tickets", json={"source": {"loc": "nas", "path": "Grinch/a.3mf"}}).json()[0]
    monkeypatch.setenv("PQ_PATHS", f"Y:\\={env.models}; /Volumes/3D = /nowhere")
    s = env.get("/api/pq/board").json()["settings"]
    assert [l["show_as"] for l in s["env_locations"]] == ["Y:\\", "/Volumes/3D"]
    # pasted Windows path -> read on the server: plates, picture, remembered; kept exactly as typed
    info = env.post("/api/pq/fileinfo", json={"pasted": "y:\\XL Grinch.3mf"}).json()
    assert info["readable"] and info["plates"] == [1, 2, 3] and info["shown"] == "y:\\XL Grinch.3mf"
    t = env.post("/api/pq/tickets", json={"source": {"pasted": "Y:\\Grinch\\a.3mf"}}).json()[0]
    assert t["path_shown"] == "Y:\\Grinch\\a.3mf" and t["has_image"]
    assert env.get(f"/api/pq/tickets/{t['id']}/image").content == PNG + b"1"
    # mapped but missing, or not mapped: kept as typed, no picture, still saves
    miss = env.post("/api/pq/fileinfo", json={"pasted": "Y:\\nope.3mf"}).json()
    assert not miss["readable"] and miss["mapped"] and miss["name"] == "nope"
    t2 = env.post("/api/pq/tickets", json={"source": {"pasted": "Y:\\nope.3mf"}}).json()[0]
    assert t2["path_shown"] == "Y:\\nope.3mf" and not t2["has_image"]
    assert env.get(f"/api/pq/tickets/{old['id']}/image").status_code == 200
    assert env.put("/api/pq/settings", json={"done_days": 4}).status_code == 200
    assert [l["id"] for l in env.get("/api/pq/board").json()["settings"]["saved_locations"]] == ["nas"]
    other = env.post("/api/pq/fileinfo", json={"pasted": "C:\\Users\\d\\Downloads\\Owl Box"}).json()
    assert not other["readable"] and not other["mapped"] and other["name"] == "Owl Box"


def test_only_added_printers_count(env):
    mgr = env.app.state.mgr
    a = env.post("/api/printers", json=BAMBU).json()
    other = dict(BAMBU, name="U1-1", host="10.0.0.190", serial="01S099000000015")
    b = env.post("/api/printers", json=other).json()
    env.post("/api/pq/printers", json={"printer_id": a["id"]})
    ev = {"type": "job_ended", "result": "finished", "job": "Claw_PETG"}
    assert mgr.pq.on_job_ended({**ev, "printer_id": b["id"]}) is None        # not in the queue: ignored
    assert mgr.pq.on_job_ended({**ev, "printer_id": a["id"]}) == "inbox"
    assert env.get("/api/pq/board").json()["inbox_count"] == 1
    # an item left from a printer later taken out of the queue stops showing
    env.delete(f"/api/pq/printers/{a['id']}")
    assert env.get("/api/pq/inbox").json() == [] and env.get("/api/pq/board").json()["inbox_count"] == 0


def test_browse_like_windows_roots_models_and_icons(env, monkeypatch):
    (env.models / "Grinch" / "c.obj").write_text("o x")
    (env.models / "Grinch" / "d.STEP").write_text("x")
    (env.models / "Grinch" / "notes.pdf").write_text("x")
    monkeypatch.setenv("PQ_PATHS", f"Y:\\={env.models}")
    roots = env.get("/api/pq/browse").json()
    assert [(e["name"], e["kind"], e["shown"]) for e in roots["entries"]] == [("Y:\\", "location", "Y:\\")]
    loc = roots["entries"][0]["loc"]
    top = env.get("/api/pq/browse", params={"loc": loc}).json()
    assert top["loc_name"] == "Y:\\" and top["shown"] == "Y:\\"
    grinch = env.get("/api/pq/browse", params={"loc": loc, "path": "Grinch"}).json()
    assert [(e["name"], e["kind"]) for e in grinch["entries"]] == [
        ("a.3mf", "3mf"), ("b.stl", "stl"), ("c.obj", "obj"), ("d.STEP", "step")]      # models only, no PDF
    a = grinch["entries"][0]
    assert a["shown"] == "Y:\\Grinch\\a.3mf" and a["v"]
    # Icons view: the 3MF's own picture, kept by the browser for that version
    img = env.get("/api/pq/image", params={"loc": loc, "path": a["path"], "v": a["v"]})
    assert img.status_code == 200 and img.content == PNG + b"1" and "immutable" in img.headers["cache-control"]
    cache = config.THUMB_DIR / "pq-browse"
    assert len(list(cache.glob("*.png"))) == 1
    env.get("/api/pq/image", params={"loc": loc, "path": a["path"]})
    assert len(list(cache.glob("*.png"))) == 1                                         # read from the cache
    # saved again with a new picture -> new version, new picture
    import os, time
    make_3mf(env.models / "Grinch" / "a.3mf", [1, 2])
    st = (env.models / "Grinch" / "a.3mf").stat()
    os.utime(env.models / "Grinch" / "a.3mf", ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    a2 = env.get("/api/pq/browse", params={"loc": loc, "path": "Grinch"}).json()["entries"][0]
    assert a2["v"] != a["v"]
    assert env.get("/api/pq/image", params={"loc": loc, "path": a2["path"], "v": a2["v"]}).status_code == 200
    assert len(list(cache.glob("*.png"))) == 2
    assert env.get("/api/pq/image", params={"loc": loc, "path": "Grinch/b.stl"}).status_code == 404
    del time


def test_edit_changes_path_and_plate_like_new(env, monkeypatch):
    monkeypatch.setenv("PQ_PATHS", f"Y:\\={env.models}")
    t = env.post("/api/pq/tickets", json={"name": "Idea"}).json()[0]
    assert t["file_kind"] == "none"
    # give an idea a file + plate
    e = env.patch(f"/api/pq/tickets/{t['id']}", json={"source": {"pasted": "Y:\\XL Grinch.3mf"}, "plate": 2}).json()
    assert e["file_kind"] == "3mf" and e["plate"] == 2 and e["path_shown"] == "Y:\\XL Grinch.3mf" and e["has_image"]
    assert env.get(f"/api/pq/tickets/{t['id']}/image").content == PNG + b"2"
    key = e["match_key"]
    # same path + plate again: nothing changes (keeps the link to its prints)
    same = env.patch(f"/api/pq/tickets/{t['id']}", json={"source": {"pasted": "Y:\\XL Grinch.3mf"}, "plate": 2,
                                                         "colors": 3}).json()
    assert same["match_key"] == key and same["colors"] == 3
    # another plate
    p3 = env.patch(f"/api/pq/tickets/{t['id']}", json={"source": {"pasted": "Y:\\XL Grinch.3mf"}, "plate": 3}).json()
    assert p3["plate"] == 3 and p3["match_key"] != key
    # single-plate file: plate set by itself; a plate it doesn't have is ignored
    one = env.patch(f"/api/pq/tickets/{t['id']}", json={"source": {"pasted": "Y:\\Grinch\\a.3mf"}, "plate": 7}).json()
    assert one["plate"] == 1 and one["path_shown"] == "Y:\\Grinch\\a.3mf"
    # cleared: back to an idea
    idea = env.patch(f"/api/pq/tickets/{t['id']}", json={"source": {"pasted": ""}}).json()
    assert idea["file_kind"] == "none" and idea["path_shown"] is None and not idea["has_image"]
    assert idea["match_key"] == "name:" + norm_name("Idea")


def test_project_picture_like_windows(env, monkeypatch, tmp_path):
    """No plate (Browse icons, 'All' plates, folders): the project's own picture - the package thumbnail in
    _rels/.rels (what Windows shows; on MakerWorld downloads the project photo), else Bambu's cover thumbnail,
    else the first Model Picture, else plate 1."""
    from app.printqueue import image_type, plate_image
    JPG = b"\xff\xd8\xff\xe0fakejpeg"
    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="r1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            '<Relationship Target="/Auxiliaries/.thumbnails/thumbnail_3mf.png" Id="r2" '
            'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/>'
            '<Relationship Target="/Auxiliaries/.thumbnails/thumbnail_middle.png" Id="r4" '
            'Type="http://schemas.bambulab.com/package/2021/cover-thumbnail-middle"/></Relationships>')
    a = tmp_path / "mw.3mf"
    with zipfile.ZipFile(a, "w") as z:
        z.writestr("_rels/.rels", rels)
        z.writestr("Auxiliaries/.thumbnails/thumbnail_3mf.png", PNG + b"photo")
        z.writestr("Auxiliaries/.thumbnails/thumbnail_middle.png", PNG + b"middle")
        z.writestr("Metadata/plate_1.png", PNG + b"1")
        z.writestr("Metadata/plate_2.png", PNG + b"2")
    assert plate_image(a, None) == PNG + b"photo" and plate_image(a, 2) == PNG + b"2"
    b = tmp_path / "pics.3mf"
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Auxiliaries/Model Pictures/b.jpg", JPG)
        z.writestr("Metadata/plate_1.png", PNG + b"1")
    assert plate_image(b, None) == JPG and image_type(JPG) == "image/jpeg"
    # served with the right type, through Browse
    import shutil
    shutil.copy(b, env.models / "pics.3mf")
    monkeypatch.setenv("PQ_PATHS", f"Y:\\={env.models}")
    loc = env.get("/api/pq/browse").json()["entries"][0]["loc"]
    r = env.get("/api/pq/image", params={"loc": loc, "path": "pics.3mf"})
    assert r.content == JPG and r.headers["content-type"] == "image/jpeg"


def test_category_colors(env):
    c = cats(env)
    assert c["Customer"]["color"] == "#22C55E" and c["Next"]["color"] is None
    items = [{"id": x["id"], "name": x["name"], "priority": x["priority"], "color": "#ff0000" if x["name"] == "Next" else x["color"]}
             for x in env.get("/api/pq/board").json()["categories"]]
    items[2]["color"] = "nope"
    assert env.put("/api/pq/categories", json={"categories": items}).status_code == 200
    c = cats(env)
    assert c["Next"]["color"] == "#FF0000" and c["Resupply"]["color"] is None and c["Customer"]["color"] == "#22C55E"


def test_failed_prints_due_sort_customer_group_and_next_up(env):
    mgr = env.app.state.mgr
    p = env.post("/api/printers", json=BAMBU).json()
    env.post("/api/pq/printers", json={"printer_id": p["id"]})
    mgr.status[p["id"]] = online(p["id"], [unit("external", "External spool", 1, "external")])
    mgr.pq.observe(mgr.status[p["id"]])
    c = cats(env)
    owl = env.post("/api/pq/tickets", json={"name": "Owl", "category_id": c["Filler"]["id"]}).json()[0]
    env.post(f"/api/pq/tickets/{owl['id']}/assign", json={"printer_id": p["id"]})

    # failed / cancelled print with the ticket's name: noted on it (no inbox), cleared by hand or when done
    assert mgr.pq.on_job_ended({"type": "job_ended", "printer_id": p["id"], "result": "failed", "job": "Owl"}) == "failed"
    t = env.get("/api/pq/board").json()["printers"][0]["lineup"][0]
    assert t["fail_result"] == "failed" and t["fail_printer"] == p["id"] and t["fail_at"]
    assert env.get("/api/pq/board").json()["inbox_count"] == 0
    assert env.post(f"/api/pq/tickets/{owl['id']}/clear-fail").json()["fail_at"] is None
    mgr.pq.on_job_ended({"type": "job_ended", "printer_id": p["id"], "result": "cancelled", "job": "Owl"})
    assert mgr.pq.ticket(owl["id"])["fail_result"] == "cancelled"
    assert mgr.pq.on_job_ended({"type": "job_ended", "printer_id": p["id"], "result": "failed", "job": "Nope"}) is None
    mgr.pq.mark_done(owl["id"], p["id"])
    assert mgr.pq.ticket(owl["id"])["fail_at"] is None

    # due-date sort and customer grouping are stored per category
    cid = c["Customer"]["id"]
    assert env.put(f"/api/pq/categories/{cid}/view", json={"sort": "due", "filter": {"group": "customer"}}).status_code < 300
    cc = cats(env)["Customer"]
    assert cc["sort"] == "due" and cc["filter"]["group"] == "customer"

    # free printer, empty line-up: next up keeps a customer's order together on the printer that did part of it
    mk = lambda n, cat, **kw: env.post("/api/pq/tickets", json={"name": n, "category_id": cat, **kw}).json()[0]
    a1 = mk("A part 1", cid, customer="Ann", order_no="7")
    mk("Rush", c["Next"]["id"])
    a2 = mk("A part 2", cid, customer="Ann", order_no="7")
    mgr.status[p["id"]].state = JobState.IDLE
    nxt = env.get("/api/pq/board").json()["printers"][0]["next"]
    assert nxt["name"] == "Rush"                                                  # nothing done for Ann here yet
    mgr.pq.mark_done(a1["id"], p["id"])
    nxt = env.get("/api/pq/board").json()["printers"][0]["next"]
    assert nxt["ticket_id"] == a2["id"] and "Ann" in nxt["why"]
    env.post(f"/api/pq/tickets/{a2['id']}/assign", json={"printer_id": p["id"]})
    assert env.get("/api/pq/board").json()["printers"][0]["next"] is None          # something lined up already


def test_tags(env):
    c = cats(env)
    a = env.post("/api/pq/tickets", json={"name": "Owl", "category_id": c["Next"]["id"],
                                          "tags": "Holiday,  market , holiday, " + "x" * 40}).json()[0]
    assert a["tags"] == ["Holiday", "market", "x" * 30]
    b = env.post("/api/pq/tickets", json={"name": "Bat", "category_id": c["Next"]["id"], "tags": ["Etsy"]}).json()[0]
    assert env.get("/api/pq/board").json()["tags"] == ["Etsy", "Holiday", "market", "x" * 30]
    assert env.patch(f"/api/pq/tickets/{a['id']}", json={"tags": ["market"]}).json()["tags"] == ["market"]
    assert env.post(f"/api/pq/tickets/{b['id']}/duplicate").json()["tags"] == ["Etsy"]
    assert env.get("/api/pq/board").json()["tags"] == ["Etsy", "market"]


def test_unsliced_project_lists_every_plate(tmp_path):
    from pathlib import Path
    from app.printqueue import plate_image, plates_of
    p = Path(tmp_path) / "ribbit.3mf"
    cfg = "<config>" + "".join(f'<plate><metadata key="plater_id" value="{n}"/></plate>' for n in (1, 2, 3)) + "</config>"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Metadata/model_settings.config", cfg)
        z.writestr("Metadata/plate_1.png", b"P1")
        z.writestr("Auxiliaries/Model Pictures/cover.png", b"COVER")
    assert plates_of(p) == [1, 2, 3]                   # Bambu Studio saves a picture for plate 1 only
    assert plate_image(p, 1) == b"P1" and plate_image(p, 2) == b"COVER" and plate_image(p, None) == b"COVER"


def test_customers_across_time(env):
    c = cats(env)
    mk = lambda **kw: env.post("/api/pq/tickets", json={"category_id": c["Customer"]["id"], **kw}).json()[0]
    a = mk(name="Ribbit", customer="Kate", order_no="1")
    mk(name="Sonic", customer="kate", order_no="2")
    mk(name="Owl", customer="Bob")
    env.post(f"/api/pq/tickets/{a['id']}/done")
    out = env.get("/api/pq/customers").json()
    names = {x["name"]: x for x in out["customers"]}
    assert set(names) == {"Kate", "Bob"}                                   # same name, any case = one customer
    assert names["Kate"]["orders"] == 2 and names["Kate"]["prints_done"] == 1 and names["Kate"]["open"] == 1
    assert env.get("/api/pq/board").json()["customer_names"] == ["Bob", "Kate"]
    kid = names["Kate"]["id"]
    k = env.patch(f"/api/pq/customers/{kid}", json={"source": "FB Marketplace", "email": "k@example.com",
                                                    "notes": "Lightboxes", "name": "Kate M"}).json()
    assert k["source"] == "FB Marketplace" and len(k["tickets"]) == 2 and all(t["customer"] == "Kate M" for t in k["tickets"])
    env.patch(f"/api/pq/customers/{names['Bob']['id']}", json={"source": "FB Marketplace"})
    src = env.get("/api/pq/customers").json()["sources"][0]
    assert src == {"source": "FB Marketplace", "customers": 2, "repeat": 1, "orders": 3, "prints_done": 1}
    assert env.patch(f"/api/pq/customers/{kid}", json={"name": "bob"}).status_code == 400   # clash
    assert env.post("/api/pq/customers", json={"name": "Sue", "source": "Etsy"}).json()["source"] == "Etsy"


def test_pictures_follow_their_files(env):
    import os
    setup_loc(env)
    mgr = env.app.state.mgr
    c = cats(env)
    t = env.post("/api/pq/tickets", json={"name": "G", "category_id": c["Next"]["id"],
                                          "source": {"pasted": "Y:\\3DPrint\\XL Grinch.3mf"}, "rows": [{"plate": 2}]}).json()[0]
    late = env.post("/api/pq/tickets", json={"name": "L", "category_id": c["Next"]["id"],
                                             "source": {"pasted": "Y:\\3DPrint\\Later.3mf"}}).json()[0]
    assert late["has_image"] is False                                    # not on the NAS yet
    assert mgr.pq.refresh_images() == 1                                  # first pass records G's file version
    v1 = mgr.pq.ticket(t["id"])["img_v"]
    assert v1 and mgr.pq.refresh_images() == 0                           # nothing changed
    make_3mf(env.models / "XL Grinch.3mf", [1, 2, 3, 4])                 # saved again
    os.utime(env.models / "XL Grinch.3mf", ns=(1, 10**18))
    make_3mf(env.models / "Later.3mf", [1])                              # the missing file shows up
    assert mgr.pq.refresh_images() == 2
    g, l2 = mgr.pq.ticket(t["id"]), mgr.pq.ticket(late["id"])
    assert g["img_v"] != v1 and g["match_key"] == t["match_key"]          # same link to its prints
    assert l2["has_image"] and l2["img_v"] and l2["match_key"] == late["match_key"]
    r = env.get(f"/api/pq/tickets/{t['id']}/image?v={g['img_v']}")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
    assert env.put("/api/pq/settings", json={"image_check_min": 0}).json()["image_check_min"] == 0


def test_duplicate_per_plate_makes_a_project(env):
    setup_loc(env)
    c = cats(env)
    mk = lambda **kw: env.post("/api/pq/tickets", json={"category_id": c["Next"]["id"], **kw}).json()
    dp = lambda tid: env.post(f"/api/pq/tickets/{tid}/duplicate-plates").json()
    t = mk(name="XL Grinch", source={"pasted": "Y:\\3DPrint\\XL Grinch.3mf"}, rows=[{"plate": 2, "colors": 4}],
           customer="Kate", tags=["Holiday"])[0]
    r = dp(t["id"])
    made = r["made"]
    assert r["linked"] == 0 and [x["plate"] for x in made] == [1, 3]   # 3 plates -> 3 tickets in all
    assert [x["name"] for x in made] == ["XL Grinch : plate 1", "XL Grinch : plate 3"]
    assert all(x["customer"] == "Kate" and x["tags"] == ["Holiday"] and x["match_key"].endswith(f"#{x['plate']}")
               for x in made)
    tickets = env.get("/api/pq/board").json()["categories"][0]["tickets"]
    assert [x["plate"] for x in tickets] == [2, 1, 3]                # right after the original
    assert len({x["project_id"] for x in tickets}) == 1 and tickets[0]["project_id"]
    assert dp(t["id"]) == {"made": [], "linked": 0}                  # all plates already there
    plain = env.post(f"/api/pq/tickets/{t['id']}/duplicate").json()
    assert plain["plate"] == 2 and plain["project_id"] == tickets[0]["project_id"]  # straight copy, same project
    one = mk(name="a", source={"pasted": "Y:\\3DPrint\\Grinch\\a.3mf"})[0]
    assert dp(one["id"]) == {"made": [], "linked": 0}                # one plate: nothing
    # New with several plates of one file = one project
    many = mk(name="XL Grinch", source={"pasted": "Y:\\3DPrint\\XL Grinch.3mf"}, rows=[{"plate": 1}, {"plate": 3}])
    assert many[0]["project_id"] and many[0]["project_id"] == many[1]["project_id"]


def test_duplicate_per_plate_links_tickets_after_the_fact(env):
    setup_loc(env)
    c = cats(env)
    mk = lambda plate: env.post("/api/pq/tickets", json={"category_id": c["Next"]["id"], "name": "G",
                                "source": {"pasted": "Y:\\3DPrint\\XL Grinch.3mf"}, "rows": [{"plate": plate}]}).json()[0]
    a, b = mk(1), mk(3)                                              # made one at a time: no project
    assert a["project_id"] is None and b["project_id"] is None
    r = env.post(f"/api/pq/tickets/{a['id']}/duplicate-plates").json()
    assert r["linked"] == 1 and [x["plate"] for x in r["made"]] == [2]   # plate 3 joined, only plate 2 made
    pa, pb = env.app.state.mgr.pq.ticket(a["id"]), env.app.state.mgr.pq.ticket(b["id"])
    assert pa["project_id"] and pa["project_id"] == pb["project_id"] == r["made"][0]["project_id"]
    # whole-file ticket takes plate 1; a done ticket of the file isn't pulled in
    w = env.post("/api/pq/tickets", json={"category_id": c["Next"]["id"], "name": "W",
                 "source": {"pasted": "Y:\\3DPrint\\Grinch\\a.3mf"}}).json()[0]
    assert env.post(f"/api/pq/tickets/{w['id']}/duplicate-plates").json() == {"made": [], "linked": 0}
