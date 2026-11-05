from fastapi.testclient import TestClient

from loopviz.server.app import create_app
from loopviz.synth.boards import BUCK_LOOPS


def test_board_api_and_loop_validation(synth_dir):
    client = TestClient(create_app([synth_dir / "buck_good.kicad_pcb"]))
    assert client.get("/api/boards").json()[0]["id"] == "a"
    b = client.get("/api/boards/a").json()
    assert b["layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert "GND" in b["nets"]
    assert any(p["id"] == "Q1.D" for fp in b["footprints"] for p in fp["pads"])
    assert b["copper"]["In1.Cu"]["zones"][0]["net"] == "GND"

    r = client.post("/api/boards/a/loop/validate", json={"pads": BUCK_LOOPS["hot"]}).json()
    assert r["ok"] and [s["kind"] for s in r["segments"]] == ["copper", "component"] * 3

    r = client.post("/api/boards/a/loop/validate", json={"pads": "Q1.D Q2.S"}).json()
    assert not r["ok"]
    assert client.get("/api/boards/zz").status_code == 404


def test_upload(synth_dir):
    client = TestClient(create_app())
    data = (synth_dir / "l_strip.kicad_pcb").read_bytes()
    r = client.post("/api/boards?filename=l_strip.kicad_pcb", content=data)
    assert r.json() == {"id": "a"}
    assert client.post("/api/boards?filename=x.kicad_pcb", content=b"(nope").status_code == 400


def test_solve_endpoint(synth_dir):
    client = TestClient(create_app([synth_dir / "buck_good.kicad_pcb"]))
    r = client.post("/api/boards/a/solve", json={"pads": BUCK_LOOPS["hot"], "settings": {"cell_mm": 0.1}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["mode"] == "dc" and d["total_copper_r_mohm"] > 0
    assert [L["name"] for L in d["layers"]] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert d["layers"][0]["png"] and d["layers"][0]["has_current"]
    assert len(d["layers"][0]["arrows"]) % 5 == 0
    assert any(a["name"] == "Return currents" for a in d["assumptions"])
    caps = next(s for s in d["segments"] if s["refs"] == ["C1", "C2"])
    assert abs(sum(b["share"] for b in caps["branches"]) - 1) < 1e-9
    g = d["geometry"]
    assert g["l_geom_nh"] > 0 and g["area_top_mm2"] > 0 and len(g["path"]) > 10
    assert {"s", "x", "y", "z", "w", "seg", "shares"} <= set(g["path"][0])
    assert abs(sum(x["l_nh"] for x in g["segments"]) - g["l_geom_nh"]) < 1e-6
    assert any(a["name"] == "Loop inductance" for a in d["assumptions"])
    bad = client.post("/api/boards/a/solve", json={"pads": "Q1.D Q2.S"})
    assert bad.status_code == 422


def test_solve_switching_endpoint(synth_dir):
    client = TestClient(create_app([synth_dir / "buck_good.kicad_pcb"]))
    r = client.post("/api/boards/a/solve_switching", json={
        "on": {"pads": BUCK_LOOPS["on"], "name": "on"}, "off": {"pads": BUCK_LOOPS["off"], "name": "off"},
        "settings": {"cell_mm": 0.1}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["kind"] == "switching"
    sm = d["summary"]
    assert 0 < sm["l_hot_nh"] < sm["l_on_nh"]
    assert sm["shared_components"] == ["C3", "L1"]
    # one colour scale for the three views
    assert d["on"]["scale"] == d["off"]["scale"] == d["hot"]["scale"]
    assert d["hot"]["layers"][0]["png"] and d["on"]["geometry"]["path"] and d["off"]["geometry"]["path"]
    assert any(a["name"] == "Hot loop" for a in d["assumptions"])
    bad = client.post("/api/boards/a/solve_switching", json={"on": {"pads": "Q1.D Q2.S"}, "off": {"pads": "x"}})
    assert bad.status_code == 422
