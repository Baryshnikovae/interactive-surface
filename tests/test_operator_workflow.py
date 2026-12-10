from fastapi.testclient import TestClient

from interactive_surface.controller import Controller
from interactive_surface.storage import Store
from interactive_surface.visitor_menu import DEFAULT_CARDS, VisitorSelection
from interactive_surface.web import create_app


def test_setup_preserves_colour_and_confirms_preview(tmp_path):
    device = Controller(Store(tmp_path/"calibration.json"))
    try:
        app = create_app(controller=device, token="test")
        with TestClient(app, headers={"X-Control-Token": "test"}) as client:
            def post(path, **body):
                response = client.post("/api/"+path, json=body)
                assert response.status_code == 200, response.text
                return response.json()

            post("camera/select", id="simulation")
            post("display/open", id="virtual")
            assert client.get("/api/camera/frame").headers["content-type"] == "image/jpeg"
            assert client.get("/api/projector/visual").json()["grid"]
            post("calibration/complete")
            post("recognition/background", background="black")
            post("recognition/capture")
            region = [[125/1280,144/720],[220/1280,144/720],
                      [220/1280,168/720],[125/1280,168/720]]
            post("recognition/learn", regions=[region], preview=True)
            assert "recognition" not in device.store.read()
            assert client.post("/api/game/start", json={}).status_code == 400
            post("recognition/finish")
            unchanged = post("calibration/points/camera", points=device.camera_quad)
            assert unchanged["verified"] and unchanged["recognition"]["configured"]
            points = [[.13,.14],[.86,.15],[.86,.85],[.14,.85]]
            changed = post("calibration/points/projector", points=points)
            assert not changed["verified"] and changed["recognition"]["configured"]
            post("calibration/verify")
            assert post("calibration/complete")["recognition"]["configured"]
            post("visitor-menu", enabled=True, seconds=2, cards=DEFAULT_CARDS)
            post("visitor-menu/show")
            assert client.get("/api/projector/visual").json()["mode"] == "menu"
    finally:
        device.close()


def test_hold_resets_when_tracking_is_lost(monkeypatch):
    stamp = [0.]
    monkeypatch.setattr("interactive_surface.visitor_menu.monotonic", lambda: stamp[0])
    selection = VisitorSelection()
    object_ = {"id": 5, "state": "tracked", "corners": [[.2,.5]]*4}
    assert selection.update(DEFAULT_CARDS, [object_], 1.) is None
    stamp[0] = .8
    assert selection.update(DEFAULT_CARDS, [object_], 1.) is None
    assert selection.frame["progress"] == .8
    assert selection.update(DEFAULT_CARDS, [], 1.) is None
    stamp[0] = 2.
    assert selection.update(DEFAULT_CARDS, [object_], 1.) is None
    stamp[0] = 3.
    assert selection.update(DEFAULT_CARDS, [object_], 1.) == DEFAULT_CARDS[0]


def test_theme_settings_survive_switch_and_restart(tmp_path):
    store = Store(tmp_path/"calibration.json")
    device = Controller(store)
    try:
        device.configure_game({"ball_radius": 23, "target_hits": 9})
        device.configure_game({"theme": "createch", "target_hits": 12})
        classic = device.configure_game({"theme": "classic"})["settings"]
        assert (classic["ball_radius"], classic["target_hits"]) == (23, 9)
    finally:
        device.close()
    reopened = Controller(store)
    try:
        assert reopened.game.state()["settings"]["target_hits"] == 9
        assert reopened.configure_game({"theme": "createch"})["settings"]["target_hits"] == 12
    finally:
        reopened.close()
