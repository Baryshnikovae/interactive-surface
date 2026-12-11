"""Operator routes. Scenes, capture and editing do not change the active detector."""
from __future__ import annotations

import base64
import re
from collections import OrderedDict
from threading import Lock
from time import monotonic
from uuid import uuid4

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Response

from .recognition_profiles import BYTE_LIMIT, FRAME_LIMIT, for_condition, polygon, settings
from .recognition_runtime import jpeg
from .geometry import transform
from .recognition_v2 import Geometry, PlateTracker, colour_mask, colour_range, detect_plate, polygon_mask, rectangle


def router(c, authorized):
    previews = OrderedDict()
    preview_lock = Lock()
    working_frames = OrderedDict()
    frame_lock = Lock()

    def sample(key):
        with frame_lock:
            if key in working_frames:
                return working_frames[key]
        return c.profiles.sample(key)
    api=APIRouter(prefix="/api/recognition-v2",dependencies=[Depends(authorized)])

    @api.get("")
    def state():
        data=c.profiles.read()
        signature=c.v2_signature()
        for profile in data["profiles"].values():
            applied=profile["applied"]
            profile["stale"]=bool(applied and applied["signature"]!=signature)
        return {**data,"verified":c.verified,"quota":{"frames":FRAME_LIMIT,"bytes":BYTE_LIMIT},
                "camera":c.camera.status(),"preview":bool(c.recognition_preview),
                "runtime":c.recognition_v2.diagnostics()}

    @api.get("/frame/{key}")
    def frame(key:str):
        try:
            _,image=sample(key)
        except (ValueError,OSError) as exc:
            raise HTTPException(404,str(exc)) from exc
        return Response(image,media_type="image/jpeg",headers={"Cache-Control":"no-store"})

    @api.post("/edit")
    def edit(data:dict):
        try:
            action=data.get("action","save")
            with c.lock:
                if action in ("apply", "apply-and-use") and (not c.verified or not c.camera.status()["ready"]):
                    raise ValueError("Сначала настройте рабочую зону и камеру")
                values=c.profiles.edit(data.get("id"),data.get("revision"),data["name"],data["mode"],
                                       data.get("draft"),"apply" if action=="apply-and-use" else action,
                                       c.v2_signature(),route=action=="apply-and-use")
            return values
        except (ValueError,TypeError,KeyError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @api.post("/activate")
    def activate(data:dict):
        try:
            with c.lock:
                if data["ids"] and not c.verified:
                    raise ValueError("Сначала проверьте калибровку стены")
                catalog=c.profiles.read()["profiles"]
                for key in data["ids"]:
                    entry=catalog.get(key,{}).get("applied")
                    if not entry or entry["signature"]!=c.v2_signature():
                        raise ValueError("Проверьте и примените профиль для этой установки")
                return c.profiles.activate(data["target"],data["ids"])
        except (ValueError,TypeError,KeyError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @api.post("/light")
    def light(data:dict):
        mode=data.get("mode")
        value=data.get("colour")
        if mode not in ("light","scene","restore"):
            raise HTTPException(400,"Неизвестный режим подсветки")
        if mode=="light" and (not isinstance(value,str) or not re.fullmatch(r"#[a-fA-F0-9]{6}",value)):
            raise HTTPException(400,"Укажите цвет RGB")
        with c.lock:
            if mode=="restore":
                if c.recognition_preview:
                    old_mode,_=c.recognition_preview
                    c.projector.set_sample_light(None)
                    if c.projector.mode in ("background","game"):
                        c.projector.set_mode(old_mode)
                    c.recognition_preview=None
                return {"mode":c.projector.mode}
            if not c.projector.status()["active"]:
                raise HTTPException(409,"Подключите проектор")
            if c.recognition_preview is None:
                c.recognition_preview=(c.projector.mode,monotonic())
            else:
                c.recognition_preview=(c.recognition_preview[0],monotonic())
            c.projector.set_sample_light(value if mode=="light" else None)
            if mode=="scene":
                if c.game.state()["phase"]=="idle":
                    # Static scene preview uses the normal game renderer.
                    c.game.preview()
                c.projector.set_mode("game")
            else:
                c.projector.set_mode("background")
        return {"mode":mode}

    @api.post("/capture")
    def capture(data:dict):
        try:
            with c.lock:
                source,seq,stamp=c.camera.get_latest()
                if not c.verified or source is None or monotonic()-stamp>.25:
                    raise ValueError("Нужен свежий кадр откалиброванной камеры")
                if c.recognition_preview and (stamp<c.recognition_preview[1]+.20 or not data.get("confirm_light")):
                    raise ValueError("Подтвердите подсветку на стене и дождитесь свежего кадра")
                points,matrix=c.v2_geometry()
                context={"condition":str(data.get("condition","")).strip()[:64],
                         "signature":c.v2_signature(),"frame_id":seq,"quad":points,
                         "matrix":matrix.tolist()}
            if data.get("temporary"):
                profile_id = data["profile_id"]
                if profile_id not in c.profiles.read()["profiles"]:
                    raise ValueError("Профиль не найден")
                key = uuid4().hex
                entry = {"id":key,"profile_id":profile_id,"context":context,"annotations":[]}
                with frame_lock:
                    working_frames[key] = (entry,jpeg(source))
                    if len(working_frames)>8:
                        working_frames.popitem(last=False)
                return entry
            entry=c.profiles.capture(data["profile_id"],jpeg(source),context)
            if data.get("empty"):
                entry=c.profiles.annotate(entry["id"],[{"kind":"background"}])
            return entry
        except (ValueError,KeyError,TypeError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @api.post("/annotate")
    def annotate(data:dict):
        try:
            return c.profiles.annotate(data["id"],data["annotations"])
        except (ValueError,TypeError,KeyError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @api.post("/delete-frame")
    def delete_frame(data:dict):
        try:
            c.profiles.delete(data["id"],data["profile_id"])
            return {"ok":True}
        except (ValueError,TypeError,KeyError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @api.post("/suggest")
    def suggest(data:dict):
        try:
            return c.profiles.suggest(data["id"],str(data.get("condition","")))
        except (ValueError,TypeError,KeyError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @api.post("/learn-plate")
    def learn_plate(data: dict):
        try:
            profile = c.profiles.read()["profiles"][data["profile_id"]]
            meta, encoded = sample(data["id"])
            if meta.get("profile_id") != profile["id"] and data["id"] not in profile["samples"]:
                raise ValueError("Снимок не относится к этой настройке")
            points = np.asarray(polygon(data["points"]))
            source = cv2.imdecode(np.frombuffer(encoded,np.uint8),cv2.IMREAD_COLOR)
            if source is None:
                raise ValueError("Кадр повреждён")
            config = settings(data.get("draft", profile["draft"]))
            mode = profile["mode"]
            condition = config["map_condition"]
            active = for_condition(config)
            geom = Geometry(meta["context"]["quad"],np.asarray(meta["context"]["matrix"]),active["aspect"])
            # Learn colour from the interior and dimensions from the detected outline.
            center = points.mean(axis=0)
            selection = polygon_mask(source.shape, points)
            roi = geom.mask(source.shape[:2])
            if cv2.countNonZero(cv2.bitwise_and(selection, roi)) < .98 * cv2.countNonZero(selection):
                raise ValueError("Выделите область внутри рабочей зоны")
            interior = center + .40 * (points-center)
            if mode != "shape":
                hsv = cv2.cvtColor(source,cv2.COLOR_BGR2HSV)
                colour = colour_range(hsv[polygon_mask(hsv.shape,interior)>0])
                previous = list(active["positive"])
                if len(previous) >= 32:
                    raise ValueError("Достигнут предел образцов цвета")
                active["positive"] = previous + [colour]
                if data.get("pipette"):
                    if condition:
                        config["conditions"][condition] = settings(active,include_conditions=False)
                    else:
                        config.update(active)
                    return settings(config)
                active["positive"] = [colour]
            search = {**active,"mode":mode,"footprint":None,"zones":[],"negative":[],
                      "limits":{"min_ratio":1.15,"max_ratio":20.,"shape_quality":.60}}
            candidates,_,_ = detect_plate(source,search,geom)
            expected = transform(geom.matrix,points)*geom.scale
            target,_,length,width = rectangle(expected)
            matches = [p for p in candidates if not p["partial"] and
                       np.linalg.norm(np.subtract(p["center"],target)) < max(.012,length*.18)]
            if not matches:
                raise ValueError("Грани не видны. Положите пластинку целиком в кадре и обведите её плотнее.")
            best = min(matches,key=lambda p: np.linalg.norm(np.subtract(p["center"],target)))
            measured = [float(np.linalg.norm(np.subtract(best["a"],best["b"]))),2*best["half_width"]]
            if not .65 <= measured[0]/length <= 1.18 or not .42 <= measured[1]/width <= 1.18:
                raise ValueError("Найденный контур выходит за рамку. Обведите пластинку целиком, не захватывая руку.")
            active["footprint"] = active.get("footprint") or measured
            active["positive"] = previous + [colour] if mode != "shape" else active["positive"]
            if condition:
                config["conditions"][condition] = settings(active,include_conditions=False)
            else:
                config.update(active)
            return settings(config)
        except (ValueError,TypeError,KeyError,OSError,cv2.error) as exc:
            raise HTTPException(400,str(exc)) from exc

    @api.post("/inspect")
    def inspect(data:dict):
        try:
            profile=c.profiles.read()["profiles"][data["profile_id"]]
            config=for_condition(settings(data.get("draft",profile["draft"])))
            mode=data.get("mode",profile["mode"])
            if mode not in ("colour","shape","hybrid","hand"):
                raise ValueError("Неизвестный режим")
            meta=None
            if data.get("id"):
                meta,encoded=sample(data["id"])
                source=cv2.imdecode(np.frombuffer(encoded,np.uint8),cv2.IMREAD_COLOR)
                points,matrix=meta["context"]["quad"],np.asarray(meta["context"]["matrix"])
                seq=meta["context"]["frame_id"]
            else:
                source,seq,stamp=c.camera.get_latest()
                if source is None or monotonic()-stamp>.25:
                    raise ValueError("Нет свежего кадра")
                points,matrix=c.v2_geometry()
            if source is None:
                raise ValueError("Кадр повреждён")
            before=monotonic()
            bg=c.recognition_v2.background(profile,config["map_condition"]) if mode=="shape" and config["map_condition"] else None
            preview = data.get("preview")
            tracked_preview = (meta is None and mode != "hand" and isinstance(preview,str)
                               and re.fullmatch(r"[a-f0-9]{36}",preview))
            if tracked_preview:
                result = {"candidates": [], "masks": {}}
                geometry = Geometry(points,matrix,config["aspect"])
                signature = (profile["id"],mode,c.v2_signature(),config)
                with preview_lock:
                    old = previews.get(preview)
                    if old is None or old[0] != signature or stamp-old[2] > 1:
                        old = (signature,PlateTracker(single=bool(config.get("footprint"))),0,None,[])
                    _,tracker,last_stamp,last_seq,objects = old
                    if seq != last_seq and stamp >= last_stamp:
                        candidates,_,_ = detect_plate(source,{**config,"mode":mode},geometry,background=bg)
                        objects = tracker.update(candidates,stamp,geometry,preview)
                        previews[preview] = signature,tracker,stamp,seq,objects
                        previews.move_to_end(preview)
                        if len(previews)>16:
                            previews.popitem(last=False)
                    result["game_contours"] = [obj["camera_corners"] for obj in objects if obj["eligible"]]
                    result["tracking"] = next((obj["state"] for obj in objects if obj["eligible"]),"lost")
            else:
                result=c.recognition_v2.inspect(source,config,mode,Geometry(points,matrix,config["aspect"]),
                                                background=bg,include_masks=bool(data.get("masks")))
            result.update(frame_id=seq,ms=round(1000*(monotonic()-before),2))
            if meta is None:
                result["image"]=base64.b64encode(jpeg(source)).decode()
            else:
                hsv=cv2.cvtColor(source,cv2.COLOR_BGR2HSV)
                pm=colour_mask(hsv,config["positive"])
                nm=colour_mask(hsv,config["negative"])
                result["examples"]=[]
                for annotation in meta["annotations"]:
                    if annotation["kind"] not in ("positive","negative"):
                        continue
                    area=polygon_mask(source.shape,annotation["points"])>0
                    if area.any():
                        result["examples"].append({"kind":annotation["kind"],
                            "match":round(float((pm[area]>0).mean()),2),
                            "blocked":round(float(((pm[area]>0)&(nm[area]>0)).mean()),2)})
            return result
        except (TypeError,KeyError,ValueError,OSError,RuntimeError,ImportError,cv2.error) as exc:
            raise HTTPException(400,str(exc)) from exc

    return api
