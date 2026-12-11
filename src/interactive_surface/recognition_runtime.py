"""Independent latest-frame workers and an optionally installed local hand model."""
from __future__ import annotations

import base64
import os
from pathlib import Path
from threading import Event, Thread
from time import monotonic, perf_counter
from collections import deque

import cv2
import numpy as np

from .geometry import transform
from .recognition_profiles import for_condition
from .recognition_v2 import PLATE_GRACE_SECONDS, PLATE_PARTIAL_SECONDS, Geometry, PlateTracker, detect_plate, rectangle


def jpeg(frame):
    ok, encoded=cv2.imencode(".jpg",frame,[cv2.IMWRITE_JPEG_QUALITY,88])
    if not ok:
        raise ValueError("Не удалось сохранить кадр")
    return encoded.tobytes()


def hand_observation(points, geometry, mode, armed, limits):
    wall=transform(geometry.matrix,points)
    palm = wall[[0,5,9,13,17]]
    center=palm.mean(axis=0)
    if np.min(palm)<.015 or np.max(palm)>.985:
        return None,False
    _,_,length,width=rectangle(palm*geometry.scale)
    if length<limits["min_width"] or length>limits["max_length"] or width<.005:
        return None,False
    wrist=wall[0]*geometry.scale
    joints=wall*geometry.scale
    extended=[np.linalg.norm(joints[tip]-wrist)>1.16*np.linalg.norm(joints[pip]-wrist)
              for tip,pip in [(8,6),(12,10),(16,14),(20,18)]]
    pointing=extended[0] and sum(extended[1:])==0
    open_palm=sum(extended)>=3
    if mode=="menu":
        active=pointing
    elif mode=="start_zone":
        active=armed or (.08<=center[0]<=.24 and .68<=center[1]<=.90)
    else:
        active=armed or open_palm
    corners=cv2.boxPoints(cv2.minAreaRect(np.float32(palm*geometry.scale)))/geometry.scale
    if min(wall[8])<0 or max(wall[8])>1:
        pointing=False
        if mode=="menu":
            active=False
    return {"id":"hand","kind":"hand","center":center.tolist(),"selector":wall[8].tolist(),
            "a":corners[0].tolist(),"b":corners[1].tolist(),"corners":corners.tolist(),
            "landmarks":wall.tolist(),"camera_landmarks":points.tolist(),
            "camera_corners":transform(geometry.inverse,corners).tolist(),
            "eligible":bool(active),"state":"tracked" if active else "candidate",
            "confidence":None,"angle":None}, active


class Runtime:
    def __init__(self,camera,profiles,geometry,signature,mode):
        self.camera,self.profiles,self.geometry,self.signature,self.mode=camera,profiles,geometry,signature,mode
        self.stop=Event()
        self.snapshots={}
        self.last_error={}
        self.timing={key:deque(maxlen=240) for key in ("plate","hand")}
        self.hand_model=None
        self.hand_error=None
        self.model_path=Path(os.environ.get("INTERACTIVE_SURFACE_HAND_MODEL",
                                          str(profiles.directory.parent/"hand_landmarker.task")))
        self.workers=[Thread(target=self.loop,args=(kind,),daemon=True,name=f"recognition-v2-{kind}") for kind in ("plate","hand")]
        for worker in self.workers:
            worker.start()

    def config(self, target):
        with self.profiles.lock:
            data=self.profiles.data
            return [data["profiles"][i] for i in data["active"][target]]

    def readiness(self,target):
        selected=self.config(target)
        if not selected:
            return None
        signature=self.signature()
        return any(p["applied"]["signature"]==signature and
                   (p["applied"]["mode"]!="hand" or self.hand_model_ready())
                   for p in selected)

    def hand_model_ready(self):
        from importlib.util import find_spec
        return self.model_path.is_file() and find_spec("mediapipe") is not None and not self.hand_error

    def hand_points(self,frame,stamp):
        if self.hand_model is None:
            from mediapipe.tasks.python import BaseOptions
            from mediapipe.tasks.python import vision
            self.hand_model=vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(self.model_path)),
                running_mode=vision.RunningMode.VIDEO,num_hands=1,
                min_hand_detection_confidence=.65,min_hand_presence_confidence=.65,min_tracking_confidence=.60))
        import mediapipe as mp
        height,width=frame.shape[:2]
        if width>640:
            frame=cv2.resize(frame,(640,round(height*640/width)),interpolation=cv2.INTER_AREA)
        img=mp.Image(image_format=mp.ImageFormat.SRGB,data=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB))
        stamp_ms=max(int(stamp*1000),getattr(self,"hand_stamp",-1)+1)
        self.hand_stamp=stamp_ms
        result=self.hand_model.detect_for_video(img,stamp_ms)
        return next((np.array([[pt.x,pt.y] for pt in hand]) for hand in result.hand_landmarks),None)

    def loop(self,kind):
        last=None
        geom=None
        active_key=None
        plate=PlateTracker()
        armed=False
        previous_palm=None
        last_hand_time=0.
        background=None
        while not self.stop.wait(.005):
            target="menu" if self.mode()=="menu" else "game"
            signature=self.signature()
            profiles=[p for p in self.config(target) if (p["applied"]["mode"]=="hand")== (kind=="hand")
                      and p["applied"]["signature"]==signature]
            if not profiles:
                self.snapshots.pop(kind,None)
                last=None
                active_key=None
                continue
            profile=profiles[0]
            applied=profile["applied"]
            config={**for_condition(applied["config"]),"mode":applied["mode"]}
            key=(target,profile["id"],applied["revision"],tuple(map(str,signature)))
            if key!=active_key:
                plate=PlateTracker(single=bool(config.get("footprint")))
                armed=False
                previous_palm=None
                last_hand_time=0.
                points,matrix=self.geometry()
                geom=Geometry(points,matrix,config["aspect"])
                active_key=key
                last=None
                background=None
                if kind=="plate" and config["mode"]=="shape" and config.get("map_condition"):
                    background=self.background(profile,config["map_condition"])
            frame,seq,stamp=self.camera.get_latest()
            if frame is None or seq==last:
                continue
            last=seq
            start=perf_counter()
            try:
                if kind=="hand":
                    if not self.hand_model_ready():
                        continue
                    points=self.hand_points(frame,stamp)
                    hand=None
                    if points is not None:
                        if stamp-last_hand_time>.11 or (previous_palm is not None and
                                np.linalg.norm(points[9]-previous_palm)>.14):
                            armed=False
                        previous_palm=points[9]
                        hand,armed=hand_observation(points,geom,target if target=="menu" else config["hand_activation"],
                                                    armed,config["limits"])
                        last_hand_time=stamp
                    else:
                        armed=False
                        previous_palm=None
                    objects=[{**hand,"profile_id":profile["id"],"last_observed_at":stamp}] if hand else []
                else:
                    candidates,_,_=detect_plate(frame,config,geom,background=background)
                    objects=plate.update(candidates,stamp,geom,profile["id"])
                self.last_error.pop(kind,None)
            except Exception as exc:
                self.last_error[kind]=str(exc)
                if kind=="hand":
                    self.hand_error=str(exc)
                objects=[]
            self.timing[kind].append((perf_counter()-start)*1000)
            self.snapshots[kind]={"frame_id":seq,"captured_at":stamp,"processed_at":monotonic(),
                                  "profile_id":profile["id"],"config_revision":applied["revision"],"signature":signature,
                                  "target":target,"objects":objects}

    def background(self,profile,condition):
        for key in reversed(profile["samples"]):
            try:
                sample, data=self.profiles.sample(key)
            except (ValueError,OSError):
                continue
            if (sample["context"].get("condition")==condition and sample["context"].get("signature")==self.signature()
                    and any(a["kind"]=="background" for a in sample["annotations"])):
                return cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)
        return None

    def objects(self,target):
        signature=self.signature()
        profiles={p["id"]:p["applied"]["revision"] for p in self.config(target)}
        now=monotonic()
        result=[]
        plate_recent=False
        for kind in ("plate","hand"):
            snapshot=self.snapshots.get(kind)
            if (not snapshot or snapshot["signature"]!=signature or snapshot["target"]!=target or
                    profiles.get(snapshot["profile_id"])!=snapshot["config_revision"] or now-snapshot["captured_at"]>.20):
                continue
            if kind=="hand" and plate_recent:
                continue
            if kind=="plate":
                plate_recent=any(o.get("last_full_at") is not None and now-o["last_full_at"]<.15
                                 and o["state"]!="candidate" for o in snapshot["objects"])
            valid=[{**o,"frame_id":snapshot["frame_id"],"config_revision":snapshot["config_revision"],
                    "captured_at":snapshot["captured_at"]} for o in snapshot["objects"]
                   if o["eligible"] and (o["state"] not in ("held","partially_occluded") or now-o["last_full_at"]<=(PLATE_PARTIAL_SECONDS if o["state"]=="partially_occluded" else PLATE_GRACE_SECONDS)) and now-o["last_observed_at"]<=(PLATE_GRACE_SECONDS if kind=="plate" else .10) and (target!="menu" or o["state"]=="tracked")]
            if valid:
                result.extend(valid)
                if kind=="plate":  # Prefer the designated physical object.
                    break
        return result

    def inspect(self,frame,config,mode,geom,background=None,include_masks=False):
        if mode=="hand":
            if not self.hand_model_ready():
                return {"candidates":[],"message": self.hand_error or "Установите локальную модель кисти"}
            # Preview must not advance the real-time model's VIDEO timeline.
            import mediapipe as mp
            from mediapipe.tasks.python import BaseOptions,vision
            with vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
                    base_options=BaseOptions(model_asset_path=str(self.model_path)))) as preview:
                data=preview.detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB)))
            hands=[]
            for landmarks in data.hand_landmarks:
                points=np.asarray([[p.x,p.y] for p in landmarks])
                hand,_=hand_observation(points,geom,"menu",False,config["limits"])
                hands.append({"points":points[[0,1,2,3,4,8,12,16,20,17]].tolist(),"landmarks":points.tolist(),
                              "reason":None if hand and hand["eligible"] else "Кисть видна, не активирована"})
            return {"candidates":hands}
        candidates,debug,masks=detect_plate(frame,{**config,"mode":mode},geom,diagnostic=True,background=background)
        encoded={}
        if include_masks:
            for name,mask in masks.items():
                ok,buffer=cv2.imencode(".png",mask)
                if ok:
                    encoded[name]=base64.b64encode(buffer).decode()
        game_contours=[]
        from .recognition import rectangular_corners
        for candidate in candidates:
            if not candidate["partial"]:
                wall=np.array(rectangular_corners(candidate["a"],candidate["b"],candidate["half_width"]))/geom.scale
                game_contours.append(transform(geom.inverse,wall).tolist())
        return {"candidates":debug,"masks":encoded,"game_contours":game_contours}

    def diagnostics(self):
        timing={}
        for kind,values in self.timing.items():
            items=values.copy()
            timing[kind]=np.percentile(items,[50,95]).round(2).tolist() if items else []
        return {"ms_p50_p95":timing,"errors":dict(self.last_error),"hand_ready":self.hand_model_ready(),
                "hand_error":self.hand_error,"hand_model":str(self.model_path),
                "streams":{key:{k:v for k,v in item.items() if k not in ("signature","objects")}
                           for key,item in self.snapshots.copy().items()}}

    def close(self):
        self.stop.set()
        for worker in self.workers:
            worker.join(timeout=3)
        if self.hand_model and not self.workers[1].is_alive():
            self.hand_model.close()
