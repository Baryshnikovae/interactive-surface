"""Operator routes. Scenes, capture and editing do not change the active detector."""
from __future__ import annotations

import base64
import re
from time import monotonic

import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Response

from .recognition_profiles import BYTE_LIMIT, FRAME_LIMIT, for_condition, settings
from .recognition_runtime import jpeg
from .recognition_v2 import Geometry, colour_mask, polygon_mask


def router(c, authorized):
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
            _,image=c.profiles.sample(key)
        except (ValueError,OSError) as exc:
            raise HTTPException(404,str(exc)) from exc
        return Response(image,media_type="image/jpeg",headers={"Cache-Control":"no-store"})

    @api.post("/edit")
    def edit(data:dict):
        try:
            action=data.get("action","save")
            with c.lock:
                if action=="apply" and (not c.verified or not c.camera.status()["ready"]):
                    raise ValueError("Сначала настройте рабочую зону и камеру")
                values=c.profiles.edit(data.get("id"),data.get("revision"),data["name"],data["mode"],
                                       data.get("draft"),action,c.v2_signature())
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
                meta,encoded=c.profiles.sample(data["id"])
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
