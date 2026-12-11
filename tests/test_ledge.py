from fastapi.testclient import TestClient
from interactive_surface.controller import Controller
from interactive_surface.storage import Store
from interactive_surface.web import create_app


def test_ledge_persists_and_projects_in_wall_coordinates(tmp_path):
    store = Store(tmp_path / "calibration.json")
    controller = Controller(store)
    try:
        with TestClient(create_app(controller=controller, token="test"), headers={"X-Control-Token":"test"}) as client:
            assert client.get("/api/state").json()["ledge"] == {"enabled": False, "height": .5, "slope":0., "thickness":0., "offset_x":0., "offset_y":0.}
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
            client.post("/api/ledge",json={"enabled":False,"height":.3,"slope":0.,"thickness":0.,"offset_x":0.,"offset_y":0.})
    finally:
        controller.close()
    reopened = Controller(store)
    try:
        assert reopened.state()["ledge"] == {"enabled":False,"height":.3,"slope":0.,"thickness":0.,"offset_x":0.,"offset_y":0.}
    finally:
        reopened.close()


def test_ledge_slope_thickness_and_sticker_offset(tmp_path):
    controller=Controller(Store(tmp_path/'calibration.json'))
    try:
        controller.verified=True
        controller.recognition_v2.stop.set()
        controller.recognition_v2.config=lambda target: [object()]
        controller.recognition_v2.objects=lambda target: [{'id':'p','corners':[[.2,.3],[.4,.3],[.4,.35],[.2,.35]]}]
        controller.set_ledge(True,.4,.1,.04,.05,-.02)
        corners=controller.input_objects('game')[0]['corners']
        assert abs(corners[0][0]-.25)<1e-8 and abs(corners[0][1]-.28)<1e-8
        assert controller.input_objects('menu')[0]['corners'][0]==[.2,.3]
        assert controller.ledge['thickness']==.04
    finally:
        controller.close()
    again=Controller(Store(tmp_path/'calibration.json'))
    try:
        assert again.ledge['slope']==.1
        assert again.ledge['offset_x']==.05
    finally:
        again.close()


def test_spawn_and_ledge_clearance():
    from interactive_surface.catch_light import CatchLightRound
    from interactive_surface.game import GameSettings
    game=CatchLightRound(GameSettings(),{'enabled':True,'height':.5,'slope':.1,'thickness':.06})
    assert game.state == "entering" and game.x < 0
    for _ in range(310):
        game.step(1/120)
    assert game.state == "falling"
    bottom=(.5+.1*(game.x/1600-.5)+.06)*1000
    assert game.y-133 >= bottom
    game.y=bottom+20
    game.vy=-50
    game.step(1/120)
    assert game.y-133 >= bottom


def test_virtual_alignment_uses_corrected_coordinates(tmp_path):
    controller=Controller(Store(tmp_path/'calibration.json'))
    try:
        with TestClient(create_app(controller=controller,token='test'),headers={'X-Control-Token':'test'}) as client:
            client.post('/api/camera/select',json={'id':'simulation'})
            client.post('/api/display/open',json={'id':'virtual'})
            client.post('/api/calibration/complete')
            controller.recognition_v2.stop.set()
            controller.recognition_v2.config=lambda target: [object()]
            controller.recognition_v2.objects=lambda target: [{'id':'p','corners':[[.2,.3],[.4,.3],[.4,.35],[.2,.35]]}]
            assert client.post('/api/ledge',json={'enabled':True,'height':.4,'slope':.1,'thickness':.05,'offset_x':.04,'offset_y':-.02}).status_code==200
            assert client.post('/api/ledge/preview',json={'enabled':True}).status_code==200
            visual=client.get('/api/projector/visual').json()
            assert len(visual['ledge_band'])==5
            assert visual['ledge_line'][0][1] < visual['ledge_line'][1][1]
            client.post('/api/ledge/preview',json={'enabled':False})
            assert client.post('/api/alignment/start').status_code==200
            frame=client.post('/api/alignment/frame').json()
            assert abs(frame['objects'][0]['corners'][0][0]-.24)<1e-8
            visual=client.get('/api/projector/visual').json()
            assert visual['mode']=='alignment' and len(visual['alignment'])==1
            assert client.post('/api/alignment/stop').status_code==200
            assert controller.projector.mode=='ready'
    finally:
        controller.close()


def test_ledge_entry_advances_before_releasing():
    from interactive_surface.catch_light import CatchLightRound
    from interactive_surface.game import GameSettings
    game = CatchLightRound(GameSettings(), {'enabled': True, 'height': .5, 'slope': .1, 'thickness': .06})
    for _ in range(310):
        game.step(1 / 120)
    assert game.state == 'falling'
    assert game.x >= game.settings.light_path_end * 1600 + 109
    assert game.y - 133 >= game.ledge_top(game.x) + 60


def test_camera_zoom_invalidates_old_calibration_and_persists(tmp_path):
    store = Store(tmp_path / 'calibration.json')
    controller = Controller(store)
    try:
        controller.select_camera('simulation', 1280, 720)
        controller.open_projector('virtual')
        controller.complete()
        assert controller.verified
        controller.set_camera_zoom(2)
        assert not controller.verified
        assert controller.camera.status()['zoom'] == 2
        assert not controller._restore_if_compatible()
        controller.complete()
        assert controller.saved['camera_zoom'] == 2
    finally:
        controller.close()
    again = Controller(store)
    try:
        assert again.camera.status()['zoom'] == 2
    finally:
        again.close()
