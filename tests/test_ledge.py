from fastapi.testclient import TestClient
from interactive_surface.controller import Controller
from interactive_surface.storage import Store
from interactive_surface.web import create_app


def test_ledge_persists_and_projects_in_wall_coordinates(tmp_path):
    store = Store(tmp_path / "calibration.json")
    controller = Controller(store)
    try:
        with TestClient(create_app(controller=controller, token="test"), headers={"X-Control-Token":"test"}) as client:
            assert client.get("/api/state").json()["ledge"] == {"enabled": False, "height": .5}
            assert client.post("/api/ledge/preview", json={"enabled": True}).status_code == 400
            client.post("/api/camera/select", json={"id":"simulation"})
            client.post("/api/display/open", json={"id":"virtual"})
            client.post("/api/calibration/complete")
            before = client.get("/api/state").json()
            assert client.post("/api/ledge",json={"enabled":True,"height":.3}).status_code == 200
            assert client.post("/api/ledge",json={"enabled":True,"height":2}).status_code == 400
            assert client.post("/api/ledge/preview",json={"enabled":True}).status_code == 200
            line = client.get("/api/projector/visual").json()
            assert line["mode"] == "ledge"
            assert len(line["ledge_line"]) == 2
            assert abs(line["ledge_line"][0][1] - (.13 + .74*.3)) < 1e-5
            client.post("/api/ledge/preview",json={"enabled":False})
            after = client.get("/api/state").json()
            assert after["projector"]["mode"] == "ready"
            assert after["verified"] == before["verified"]
            assert after["camera_quad"] == before["camera_quad"]
            assert after["recognition"]["configured"] == before["recognition"]["configured"]
            client.post("/api/ledge",json={"enabled":False,"height":.3})
    finally:
        controller.close()
    reopened = Controller(store)
    try:
        assert reopened.state()["ledge"] == {"enabled":False,"height":.3}
    finally:
        reopened.close()
