"""Persistent recognition drafts, immutable applied configurations and labelled frames."""
from __future__ import annotations

from copy import deepcopy
import math
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4

import cv2
import numpy as np

from .geometry import transform
from .recognition_v2 import LIMITS, MODES, colour_range, polygon_mask, rectangle
from .storage import Store

FRAME_LIMIT = 100
BYTE_LIMIT = 96*1024*1024


def number(value, lower, upper):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not lower<=value<=upper:
        raise ValueError(f"Допустимый диапазон: {lower:g}…{upper:g}")
    return float(value)


def polygon(data):
    if not isinstance(data,list) or not 3<=len(data)<=12:
        raise ValueError("Нужно от 3 до 12 точек")
    points = [[number(x,0,1),number(y,0,1)] for x,y in data]
    if abs(cv2.contourArea(np.float32(points)))<1e-6 or not cv2.isContourConvex(np.float32(points)):
        raise ValueError("Выделите выпуклую область достаточного размера")
    return points


def settings(data, *, include_conditions=True):
    result = {}
    for key in ("positive","negative"):
        ranges = data.get(key,[])
        if not isinstance(ranges,list) or len(ranges)>32:
            raise ValueError("В профиле допускается до 32 диапазонов каждого типа")
        result[key]=[]
        for entry in ranges:
            h, r, s, v, sm, vm = entry
            result[key].append([number(h,0,179.99999),number(r,1,90),number(s,0,255),
                                number(v,0,255),number(sm,s,255),number(vm,v,255)])
    limits = data.get("limits",{})
    result["limits"] = {k:number(limits.get(k,default),0,100 if "ratio" in k else 1)
                        for k,default in LIMITS.items()}
    for key in ("length","width","area","ratio"):
        if result["limits"]["min_"+key]>result["limits"]["max_"+key]:
            raise ValueError("Минимум должен быть меньше максимума")
    zones = data.get("zones",[])
    if not isinstance(zones,list) or len(zones)>32:
        raise ValueError("Допускается до 32 зон исключения")
    result["zones"] = [polygon(z) for z in zones]
    if data.get("footprint") is not None:
        length,width = data["footprint"]
        result["footprint"] = [number(length,.005,1),number(width,.003,1)]
    result["aspect"] = number(data.get("aspect",1.6),.25,8)
    result["map_condition"] = str(data.get("map_condition","")).strip()[:64]
    result["hand_activation"] = data.get("hand_activation","gesture")
    if result["hand_activation"] not in ("gesture","start_zone"):
        raise ValueError("Неизвестный режим активации кисти")
    if include_conditions:
        conditions=data.get("conditions",{})
        if not isinstance(conditions,dict) or len(conditions)>12:
            raise ValueError("Допускается до 12 условий съёмки")
        result["conditions"]={name:settings(values,include_conditions=False)
                              for name,values in conditions.items()
                              if name and len(name)<=64}
    return result


def for_condition(config):
    condition=config.get("map_condition","")
    return {**config,**config.get("conditions",{}).get(condition,{}),"map_condition":condition}


class Profiles:
    def __init__(self, path: Path, legacy):
        self.lock=RLock()
        self.store=Store(path/"settings.json")
        self.directory=path/"frames"
        self.data=self.store.read() or {"version":2,"profiles":{},"active":{"game":[],"menu":[]},"samples":{}}
        if self.data.get("version")!=2:
            raise ValueError("Версия хранилища распознавания не поддерживается")
        legacy_profiles=legacy.get("profiles") or {legacy.get("background","black"):legacy.get("settings")}
        if not self.data.get("migrated") and any(legacy_profiles.values()):
            self.migrate(legacy_profiles)

    def commit(self,data):
        self.store.write(data)
        self.data=data

    def migrate(self,legacy):
        with self.lock:
            if self.data.get("migrated"):
                return
            conditions={}
            for key, entry in legacy.items():
                if not entry:
                    continue
                positive = [[entry["hue"],entry["tolerance"],entry["saturation"],entry["value"],
                             entry.get("saturation_max",255),entry.get("value_max",255)]]
                negative = [[h,r,s,v,sm,vm] for h,r,s,sm,v,vm in entry.get("excluded_colours",[])]
                conditions[key]={"positive":positive,"negative":negative}
            if not conditions:
                return
            draft=settings({"positive":sum((v["positive"] for v in conditions.values()),[]),
                            "negative":sum((v["negative"] for v in conditions.values()),[])[:32]})
            draft["conditions"]={key:settings({**draft,**values},include_conditions=False) for key,values in conditions.items()}
            state=deepcopy(self.data)
            state["migrated"]=True
            state["profiles"]["legacy"]={"id":"legacy","name":"Старый цветовой профиль","mode":"colour",
                                         "revision":1,"draft":draft,"conditions":conditions,
                                         "applied":None,"archived":False,"samples":[]}
            self.commit(state)

    def read(self):
        with self.lock:
            return deepcopy(self.data)

    def edit(self, profile_id, revision, name, mode, draft=None, action="save", signature=None, *, route=False):
        with self.lock:
            state=deepcopy(self.data)
            profile=state["profiles"].get(profile_id)
            if profile_id and profile is None:
                raise ValueError("Профиль не найден")
            if profile and revision!=profile["revision"]:
                raise ValueError("Профиль изменён в другом окне. Обновите страницу")
            if action=="create" or action=="duplicate":
                if len(state["profiles"])>=48:
                    raise ValueError("Слишком много профилей")
                new_id=uuid4().hex
                profile = deepcopy(profile) if action=="duplicate" and profile else {"samples":[]}
                profile.update(id=new_id,revision=0,applied=None,archived=False)
                state["profiles"][new_id]=profile
            if profile is None:
                raise ValueError("Сначала создайте профиль")
            if mode not in MODES or not 1<=len(name.strip())<=64:
                raise ValueError("Укажите название и тип профиля")
            if action=="revert":
                if not profile["applied"]:
                    raise ValueError("У профиля нет применённой версии")
                profile["mode"]=profile["applied"]["mode"]
                profile["draft"]=deepcopy(profile["applied"]["config"])
            elif action=="archive":
                profile["archived"]=True
                for ids in state["active"].values():
                    if profile["id"] in ids:
                        ids.remove(profile["id"])
            elif action in ("create","duplicate","save","apply"):
                profile.update(name=name.strip(),mode=mode,draft=settings(draft if draft is not None else profile.get("draft",{})))
                if action=="apply":
                    if mode in ("colour","hybrid") and not profile["draft"]["positive"]:
                        raise ValueError("Добавьте положительный цветовой диапазон")
                    profile["applied"]={"mode":mode,"config":deepcopy(profile["draft"]),
                                        "signature":signature,"revision":profile["revision"]+1}
            else:
                raise ValueError("Неизвестное действие")
            if route:
                if action != "apply" or profile["archived"]:
                    raise ValueError("Можно включить только действующий профиль")
                hand = mode == "hand"
                for target, ids in state["active"].items():
                    state["active"][target] = [
                        key for key in ids if (state["profiles"][key]["applied"]["mode"] == "hand") != hand
                    ] + [profile["id"]]
            profile["revision"]+=1
            self.commit(state)
            return deepcopy(profile)

    def activate(self, target, ids):
        if target not in ("game","menu") or not isinstance(ids,list) or len(ids)>2 or len(set(ids))!=len(ids):
            raise ValueError("Выберите до двух разных профилей")
        with self.lock:
            state=deepcopy(self.data)
            choices=[state["profiles"].get(i) for i in ids]
            if any(not p or p["archived"] or not p["applied"] for p in choices):
                raise ValueError("Примените профиль перед включением")
            if len({p["applied"]["mode"]=="hand" for p in choices})!=len(choices):
                raise ValueError("Выберите до одного профиля пластинки и одного профиля кисти")
            state["active"][target]=ids
            self.commit(state)
            return state["active"]

    def capture(self, profile_id, jpeg, context):
        with self.lock:
            state=deepcopy(self.data)
            if profile_id not in state["profiles"]:
                raise ValueError("Профиль не найден")
            if len(state["samples"])>=FRAME_LIMIT or sum(s["bytes"] for s in state["samples"].values())+len(jpeg)>BYTE_LIMIT:
                raise ValueError("Галерея заполнена. Удалите ненужные кадры")
            key=uuid4().hex
            entry={"id":key,"bytes":len(jpeg),"context":context,"annotations":[]}
            self.directory.mkdir(parents=True,exist_ok=True)
            file=self.directory/(key+".jpg")
            temp=file.with_suffix(".tmp")
            temp.write_bytes(jpeg)
            os.replace(temp,file)
            try:
                state["samples"][key]=entry
                state["profiles"][profile_id]["samples"].append(key)
                self.commit(state)
            except Exception:
                file.unlink(missing_ok=True)
                raise
            return entry

    def sample(self,key):
        with self.lock:
            if key not in self.data["samples"]:
                raise ValueError("Кадр не найден")
            return deepcopy(self.data["samples"][key]),(self.directory/(key+".jpg")).read_bytes()

    def annotate(self,key,annotations):
        if len(annotations)>40:
            raise ValueError("Слишком много областей на одном кадре")
        valid=[]
        for entry in annotations:
            kind=entry["kind"]
            if kind not in ("positive","negative","false","background","hand","miss"):
                raise ValueError("Неизвестный тип разметки")
            valid.append({"kind":kind,"points":polygon(entry["points"]) if kind not in ("background","miss") else []})
        with self.lock:
            state=deepcopy(self.data)
            if key not in state["samples"]:
                raise ValueError("Кадр не найден")
            state["samples"][key]["annotations"]=valid
            self.commit(state)
            return state["samples"][key]

    def delete(self,key,profile_id):
        with self.lock:
            state=deepcopy(self.data)
            profile=state["profiles"].get(profile_id)
            if not profile or key not in profile["samples"]:
                raise ValueError("Кадр не найден в профиле")
            profile["samples"].remove(key)
            orphan=not any(key in p["samples"] for p in state["profiles"].values())
            if orphan:
                del state["samples"][key]
            self.commit(state)
            if orphan:
                (self.directory/(key+".jpg")).unlink(missing_ok=True)

    def suggest(self,profile_id,condition=""):
        profile=self.read()["profiles"].get(profile_id)
        if profile is None:
            raise ValueError("Профиль не найден")
        draft=deepcopy(profile["draft"])
        positives, negatives, dimensions = [],[],[]
        for key in profile["samples"]:
            meta,jpeg=self.sample(key)
            if condition and condition!=meta["context"]["condition"]:
                continue
            frame=cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR)
            hsv=cv2.cvtColor(frame,cv2.COLOR_BGR2HSV)
            for entry in meta["annotations"]:
                if entry["kind"] not in ("positive","negative"):
                    continue
                points=entry["points"]
                mask=cv2.erode(polygon_mask(hsv.shape,points),np.ones((3,3),np.uint8))
                pixels=hsv[mask>0]
                if len(pixels)<12:
                    continue
                if entry["kind"]=="negative":
                    negatives.append(colour_range(pixels))
                else:
                    positives.append(colour_range(pixels))
                    scale=np.array([1.,1/draft["aspect"]])
                    wall=transform(np.asarray(meta["context"]["matrix"]),points)
                    _,_,length,width=rectangle(wall*scale)
                    if width>1e-6:
                        dimensions.append((length,width,length*width/scale[1],length/width))
        if not positives:
            raise ValueError("Добавьте и выделите положительный образец")
        suggested={"positive":positives[:32],"negative":negatives[:32]}
        if condition:
            draft["conditions"][condition]=settings({**draft,**suggested},include_conditions=False)
        draft.update(suggested)
        draft["map_condition"]=condition

        for i,key in enumerate(("length","width","area","ratio")):
            vals=[d[i] for d in dimensions]
            if vals:
                draft["limits"]["min_"+key]=max(0.,min(vals)*.60)
                draft["limits"]["max_"+key]=min(100 if key=="ratio" else 1.,max(vals)*1.60)
        if condition:
            draft["conditions"][condition]["limits"]=deepcopy(draft["limits"])
        return draft
