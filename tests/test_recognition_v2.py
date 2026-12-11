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
        assert track.update([],1.068,g,"a")[0]["state"]=="held"
        assert not track.update([],1.35,g,"a")[0]["eligible"]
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
            assert script.status_code == 200 and 'apply-and-use' in script.text
    finally:
        controller.close()


def test_calibrated_plate_separates_similar_colour_and_keeps_identity():
    geometry = Geometry(QUAD, np.eye(3))
    pink, similar = (150,100,230), (139,102,220)
    config = {"mode":"colour","positive":[[168,10,95,170,255,255]],
              "footprint":[110/639,30/399/1.6]}

    def detect(x, angle, overlap=False):
        frame = np.full((400,640,3),34,np.uint8)
        points = cv2.boxPoints(((x,190),(110,30),angle)).round().astype(np.int32)
        cv2.fillConvexPoly(frame,points,pink)
        if overlap:
            cv2.ellipse(frame,(x+65,205),(35,28),12,0,360,similar,-1)
        return detect_plate(frame,config,geometry)[0]

    candidates = detect(260,0,overlap=True)
    assert candidates and all(candidate["partial"] for candidate in candidates)
    assert abs(candidates[0]["center"][0]-260/639)<.02
    tracker = PlateTracker(single=True)
    assert tracker.update(candidates,.97,geometry,"plate") == []
    clean = detect(260,0)
    tracker.update(clean,1.0,geometry,"plate")
    established = tracker.update(clean,1.034,geometry,"plate")[0]
    assert established["eligible"]
    covered = tracker.update(candidates,1.067,geometry,"plate")[0]
    assert covered["id"] == established["id"] and covered["state"] == "partially_occluded"
    assert np.allclose(covered["corners"],established["corners"],atol=.003)
    held = tracker.update(detect(480,0),1.10,geometry,"plate")[0]
    assert held["id"] == established["id"] and held["state"] == "held"
    rotated = tracker.update(detect(280,27),1.135,geometry,"plate")[0]
    assert rotated["id"] == established["id"] and rotated["state"] == "tracked"
    assert 18 < rotated["angle"] < 29
    assert tracker.update([],1.46,geometry,"plate") == []


def test_working_snapshot_learning_and_atomic_activation(tmp_path, monkeypatch):
    from time import monotonic

    ctl = Controller(Store(tmp_path/"calibration.json"))
    try:
        with TestClient(create_app(controller=ctl,token="test"),headers={"X-Control-Token":"test"}) as client:
            def post(path, **data):
                result=client.post("/api/"+path,json=data)
                assert result.status_code==200,result.text
                return result.json()

            post("camera/select",id="simulation")
            post("display/open",id="virtual")
            post("calibration/complete")
            ctl.camera_quad = QUAD
            profile = post("recognition-v2/edit",action="create",name="Пластинка",mode="colour")
            frame = np.full((400,640,3),34,np.uint8)
            cv2.rectangle(frame,(205,175),(315,205),(150,100,230),-1)
            latest = iter(range(50,1000))
            monkeypatch.setattr(ctl.camera,"get_latest",lambda: (frame,next(latest),monotonic()))
            snap = post("recognition-v2/capture",profile_id=profile["id"],temporary=True)
            assert ctl.profiles.read()["profiles"][profile["id"]]["samples"] == []
            assert client.get("/api/recognition-v2/frame/"+snap["id"]).status_code==200
            draft = post("recognition-v2/learn-plate",profile_id=profile["id"],id=snap["id"],
                         points=[[.315,.43],[.50,.43],[.50,.52],[.315,.52]])
            assert draft["footprint"][0]>.15
            preview = dict(profile_id=profile["id"],draft=draft,preview="a"*36)
            assert post("recognition-v2/inspect",**preview)["tracking"]=="lost"
            assert post("recognition-v2/inspect",**preview)["tracking"]=="tracked"
            post("recognition-v2/edit",id=profile["id"],revision=profile["revision"],name=profile["name"],
                 mode="colour",draft=draft,action="apply-and-use")
            assert ctl.profiles.read()["active"] == {"game":[profile["id"]],"menu":[profile["id"]]}
    finally:
        ctl.close()


def test_colour_detection_ignores_outside_working_area():
    frame = np.full((400,640,3),34,np.uint8)
    cv2.rectangle(frame,(20,120),(145,150),(150,100,230),-1)
    cv2.rectangle(frame,(260,180),(370,210),(150,100,230),-1)
    quad=[[.3,0],[1,0],[1,1],[.3,1]]
    matrix=np.array([[1/.7,0,-.3/.7],[0,1,0],[0,0,1]])
    config={'mode':'colour','positive':[[168,8,90,90,255,255]]}
    found,debug,masks=detect_plate(frame,config,Geometry(quad,matrix),diagnostic=True)
    assert len(found)==1
    assert not masks['colour'][:,:180].any()
    assert all(min(p[0] for p in entry['points'])>=.29 for entry in debug)


def test_confirmed_plate_survives_partial_visibility_without_shrinking():
    g=Geometry(QUAD,np.eye(3))
    tracker=PlateTracker(single=True)
    def candidate(cx, length, partial=False):
        return {'center':[cx,.3], 'a':[cx-length/2,.3], 'b':[cx+length/2,.3],
                'half_width':.02,'elongation':length/.04,'partial':partial,'confidence':.9}
    tracker.update([candidate(.4,.20)],1.,g,'p')
    initial=tracker.update([candidate(.4,.20)],1.04,g,'p')[0]
    for i in range(1,13):
        current=tracker.update([candidate(.42,.14,True)],1.04+i*.04,g,'p')[0]
        assert current['eligible'] and current['id']==initial['id']
        assert abs(np.linalg.norm(np.subtract(current['a'],current['b']))-.20)<.002
    assert tracker.update([],1.9,g,'p')==[]
