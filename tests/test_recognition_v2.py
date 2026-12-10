from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

from interactive_surface.controller import Controller
from interactive_surface.recognition import StableTracker
from interactive_surface.recognition_runtime import hand_observation
from interactive_surface.recognition_v2 import Geometry, LIMITS, PlateTracker, colour_mask, detect_plate
from interactive_surface.storage import Store
from interactive_surface.visitor_menu import DEFAULT_CARDS, VisitorSelection
from interactive_surface.web import create_app

QUAD=[[0,0],[1,0],[1,1],[0,1]]


def test_shape_multiple_colours_and_reject_large_or_clipped():
    g=Geometry(QUAD,np.eye(3),640/400)
    profile={"mode":"shape"}
    for color in [(11,145,250),(200,20,105),(190,190,190)]:
        frame=np.full((400,640,3),34,np.uint8)
        box=cv2.boxPoints(((270,190),(120,35),31)).round().astype(np.int32)
        cv2.fillConvexPoly(frame,box,color)
        found,_,_=detect_plate(frame,profile,g)
        assert len(found)==1 and not found[0]["partial"]
        track=PlateTracker()
        assert track.update(found,1.,g,"a")[0]["state"]=="candidate"
        value=track.update(found,1.034,g,"a")[0]
        assert value["eligible"] and abs(value["angle"]-31)<3
        assert not track.update([],1.068,g,"a")[0]["eligible"]
    body=np.full((400,640,3),34,np.uint8)
    cv2.rectangle(body,(100,80),(460,350),(200,200,200),-1)
    assert not detect_plate(body,profile,g)[0]
    g=Geometry([[.20,0],[1,0],[1,1],[.20,1]],np.array([[1.25,0,-.25],[0,1,0],[0,0,1]]))
    clipped=np.full((400,640,3),34,np.uint8)
    cv2.rectangle(clipped,(100,120),(236,148),(200,200,200),-1)
    assert not detect_plate(clipped,profile,g)[0]


def test_wrapped_red_and_explicit_exclusion():
    hsv=np.asarray([[[179,200,200],[1,200,200],[15,200,200]]],np.uint8)
    assert colour_mask(hsv,[[0,4,0,0,255,255]]).tolist()==[[255,255,0]]
    img=np.full((400,640,3),34,np.uint8)
    cv2.rectangle(img,(220,120),(340,150),(0,0,220),-1)
    g=Geometry(QUAD,np.eye(3))
    cfg={"mode":"hybrid","positive":[[0,8,90,90,255,255]]}
    assert detect_plate(img,cfg,g)[0]
    cfg["negative"]=[[0,5,90,90,255,255]]
    assert not detect_plate(img,cfg,g)[0]


def test_two_tracks_keep_their_own_width():
    def observation(x,width):
        return {"a":[x-.04,.5],"b":[x+.04,.5],"half_width":width/2,"elongation":.08/width}
    observations=[observation(.2,.02),observation(.75,.06)]
    tracker=StableTracker()
    tracker.update(observations,1.)
    state=tracker.update(observations,1.034)
    assert [o["state"] for o in state]==["tracked","tracked"]
    assert np.allclose([o["width"] for o in state],[.02,.06])


def test_mixed_input_and_stale_menu_observations():
    selection=VisitorSelection()
    object_={"id":"p","state":"tracked","corners":[[.4,.48]]*4,"captured_at":12.}
    assert selection.update(DEFAULT_CARDS,[object_],.5) is None
    for _ in range(5):
        assert selection.update(DEFAULT_CARDS,[object_],.5) is None
    new={**object_,"captured_at":13.}
    assert selection.update(DEFAULT_CARDS,[new],.5) is None
    assert selection.frame["progress"]==0


def test_hand_near_unrelated_part_of_wall_is_not_armed():
    points=np.array([[.50,.65],[.46,.63],[.44,.60],[.41,.57],[.40,.56],
                     [.46,.57],[.45,.54],[.44,.50],[.43,.47],
                     [.49,.56],[.49,.53],[.49,.50],[.49,.48],
                     [.52,.57],[.53,.54],[.54,.51],[.54,.49],
                     [.55,.59],[.56,.57],[.57,.54],[.58,.52]])
    geo=Geometry(QUAD,np.eye(3))
    hand,armed=hand_observation(points,geo,"start_zone",False,LIMITS)
    assert hand and not armed and not hand["eligible"]
    hand,armed=hand_observation(points-[.36,-.12],geo,"start_zone",False,LIMITS)
    assert hand and armed and hand["eligible"]


def test_operator_workflow_and_optimistic_revision(tmp_path:Path):
    store=Store(tmp_path/"calibration.json")
    store.write({"recognition":{"background":"black","profiles":{"black":{
        "hue":0,"tolerance":6,"saturation":100,"value":80}}}})
    ctl=Controller(store)
    try:
        with TestClient(create_app(controller=ctl,token="test"),headers={"X-Control-Token":"test"}) as client:
            def post(path,**data):
                result=client.post("/api/"+path,json=data)
                assert result.status_code==200,result.text
                return result.json()
            state=client.get("/api/recognition-v2").json()
            assert state["profiles"]["legacy"]["draft"]["positive"]
            post("camera/select",id="simulation")
            post("display/open",id="virtual")
            post("calibration/complete")
            p=post("recognition-v2/edit",action="create",name="Пластинки",mode="shape")
            frame=post("recognition-v2/capture",profile_id=p["id"],condition="серый")
            assert client.get("/api/recognition-v2/frame/"+frame["id"]).headers["content-type"]=="image/jpeg"
            post("recognition-v2/annotate",id=frame["id"],annotations=[
                {"kind":"positive","points":[[.17,.30],[.29,.30],[.29,.33],[.17,.33]]}])
            post("recognition-v2/inspect",profile_id=p["id"],id=frame["id"],masks=True)
            applied=post("recognition-v2/edit",id=p["id"],revision=p["revision"],
                         action="apply",name=p["name"],mode=p["mode"])
            assert client.post("/api/recognition-v2/edit",json={
                "id":p["id"],"revision":p["revision"],"name":p["name"],"mode":p["mode"]}).status_code==400
            post("recognition-v2/activate",target="game",ids=[applied["id"]])
            assert ctl.input_ready("game")
            post("game/start",game="hole")
            changed=[p[:] for p in ctl.camera_quad]
            changed[0][0]+=.01
            post("calibration/points/camera",points=changed)
            assert not ctl.input_ready("game") and not ctl.input_objects("game")
    finally:
        ctl.close()
    c=Controller(store)
    try:
        assert c.profiles.read()["profiles"][p["id"]]["samples"]==[frame["id"]]
    finally:
        c.close()


def test_simple_setup_and_advanced_page_are_available(tmp_path):
    controller = Controller(Store(tmp_path / 'calibration.json'))
    try:
        with TestClient(create_app(controller=controller, token='test')) as client:
            simple = client.get('/recognition-v2')
            advanced = client.get('/recognition-v2-advanced')
            script = client.get('/recognition-simple.js')
            assert simple.status_code == 200 and 'Настройка управления' in simple.text
            assert advanced.status_code == 200 and 'Распознавание' in advanced.text
            assert script.status_code == 200 and '/activate' in script.text
    finally:
        controller.close()
