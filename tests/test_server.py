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
