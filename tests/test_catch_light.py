from interactive_surface.catch_light import CatchLightRound
from interactive_surface.game import GameSettings, GameEngine


def plate(y=500, x=420, ident="v2:1"):
    return {"id":ident,"eligible":True,"corners":[[(x-90)/1600,(y-10)/1000],[(x+90)/1600,(y-10)/1000],[(x+90)/1600,(y+10)/1000],[(x-90)/1600,(y+10)/1000]]}


def test_catch_carry_and_delivery():
    game=CatchLightRound(GameSettings(target_hits=1))
    for _ in range(600):
        game.set_obstacles([plate()])
        game.step(1/120)
        if game.state=="riding":break
    assert game.state=="riding"
    for x in range(420,1280,2):
        game.set_obstacles([plate(y=800,x=x)])
        game.step(1/120)
        if game.state=="delivered":break
    assert game.score==1
    for _ in range(190):game.step(1/120)
    assert game.finished


def test_stale_input_releases_and_can_restart():
    game=CatchLightRound(GameSettings())
    game.state="riding";game.carry_id="p";game.set_obstacles([])
    game.step(1/120)
    assert game.state=="falling"
    game.y=940
    game.step(1/120)
    assert game.misses==1 and game.y<400


def test_catalog_and_ledge():
    engine=GameEngine(lambda:[],lambda frame:None,start_worker=False,ledge_provider=lambda:{"enabled":True,"height":.4})
    try:
        assert "catch_light" in engine.available_games
        result=engine.start("catch_light")
        assert result["light"]["ledge"]["enabled"]
        assert result["light"]["spawn_y"]==.4
        assert engine.preview("catch_light")["phase"]=="preview"
        assert engine.start_demo("catch_light")["game"]=="catch_light"
    finally:
        engine.close()


def test_illustrated_assets_are_cached_and_transparent():
    from interactive_surface.catch_light_render import sprite

    for name in ("creature", "house", "moth", "flora"):
        image = sprite(name)
        assert not image.isNull()
        assert image.hasAlphaChannel()
        assert image.pixelColor(0, 0).alpha() == 0
        assert sprite(name) is image


def test_illustrated_assets_available_to_virtual_projector():
    from fastapi.testclient import TestClient
    from interactive_surface.controller import Controller
    from interactive_surface.web import create_app

    controller = Controller()
    try:
        with TestClient(create_app(controller=controller, token="test")) as client:
            for name in ("creature", "house", "moth", "flora"):
                response = client.get(f"/assets/catch-light-{name}.png")
                assert response.status_code == 200
                assert response.headers["content-type"] == "image/png"
            assert client.get('/assets/catch-light-unknown.png').status_code == 404
    finally:
        controller.close()


def test_hazard_knocks_character_off_without_immediate_recapture():
    game = CatchLightRound(GameSettings())
    game.elapsed = 8
    x, y = game.hazard()
    game.x, game.y = x, y
    game.state = 'riding'
    game.carry_id = 'p'
    game.set_obstacles([plate(y=y+40, x=x, ident='p')])
    game.step(1/120)
    assert game.state == 'falling'
    for _ in range(25):
        game.set_obstacles([plate(y=y+40, x=x, ident='p')])
        game.step(1/120)
        assert game.state == 'falling'
    assert game.invulnerable > 0
