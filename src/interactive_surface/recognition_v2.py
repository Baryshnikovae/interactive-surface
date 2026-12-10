"""Profile-based recognition. Detectors return wall-space observations and diagnostics."""
from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .geometry import transform
from .recognition import StableTracker

MODES = ("colour", "shape", "hybrid", "hand")
LIMITS = {"min_length": .028, "max_length": .35, "min_width": .008,
          "max_width": .16, "min_area": .00025, "max_area": .046,
          "min_ratio": 1.35, "max_ratio": 12., "shape_quality": .72}


def colour_range(pixels):
    if len(pixels) < 12:
        raise ValueError("Выделите более крупный образец")
    values = np.asarray(pixels, dtype=float)
    radians = values[:, 0] * np.pi/90
    hue = float((np.angle(np.exp(1j*radians).mean()) * 90/np.pi) % 180)
    delta = abs((values[:, 0]-hue+90) % 180-90)
    radius = float(np.clip(np.percentile(delta, 92)+3, 3, 35))
    lo = np.clip(np.percentile(values[:, 1:], 5, axis=0)-18, 0, 255)
    hi = np.clip(np.percentile(values[:, 1:], 95, axis=0)+18, 0, 255)
    return [hue, radius, *lo.tolist(), *hi.tolist()]


def colour_mask(hsv, ranges):
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for hue, radius, sat_min, val_min, sat_max, val_max in ranges:
        lo, hi = round(hue-radius), round(hue+radius)
        intervals = [(0, hi), (180+lo, 179)] if lo < 0 else (
            [(lo, 179), (0, hi-180)] if hi >= 180 else [(lo, hi)])
        for a,b in intervals:
            mask |= cv2.inRange(hsv, (a,sat_min,val_min), (b,sat_max,val_max))
    return mask


def polygon_mask(shape, points):
    height, width = shape[:2]
    out = np.zeros((height, width), np.uint8)
    polygon = np.rint(np.asarray(points) * [width-1,height-1]).astype(np.int32)
    cv2.fillPoly(out, [polygon], 255)
    return out


@dataclass
class Geometry:
    points: list
    matrix: np.ndarray
    aspect: float = 1.6

    def __post_init__(self):
        self.scale = np.array([1., 1./self.aspect])
        self.inverse = np.linalg.inv(self.matrix)
        self.masks = {}

    def mask(self, shape):
        if shape not in self.masks:
            self.masks[shape] = polygon_mask(shape, self.points)
        return self.masks[shape]


def rectangle(points):
    """Fit a rigid footprint in units of wall width, with equally scaled axes."""
    (x,y), (a,b), theta = cv2.minAreaRect(np.asarray(points, np.float32))
    length, width = max(a,b), min(a,b)
    angle = math.radians(theta if a >= b else theta+90)
    axis = np.array([math.cos(angle),math.sin(angle)])
    center = np.array([x,y])
    return center, axis, length, width


def _edge_support(poly, edges):
    poly = np.asarray(poly)
    h,w = edges.shape
    samples = np.linspace(.08,.92,18)
    hits = []
    for a,b in zip(poly,np.roll(poly,-1,axis=0)):
        xy = np.rint((a+(b-a)*samples[:,None])*[w-1,h-1]).astype(int)
        xy = np.clip(xy,[0,0],[w-1,h-1])
        hits.append(float(np.mean(edges[xy[:,1],xy[:,0]]>0)))
    return min(hits)


def detect_plate(frame, profile, geometry, *, diagnostic=False, background=None):
    """Propose from the whole image so cropping cannot turn clothing into a plate."""
    height,width = frame.shape[:2]
    if width>960:
        frame = cv2.resize(frame,(960,round(height*960/width)), interpolation=cv2.INTER_AREA)
    h,w = frame.shape[:2]
    roi = geometry.mask((h,w))
    mode = profile["mode"]
    limits = {**LIMITS, **profile.get("limits",{})}
    positives = profile.get("positive",[])
    negatives = profile.get("negative",[])
    if mode != "shape" or negatives or diagnostic:
        hsv = cv2.cvtColor(frame,cv2.COLOR_BGR2HSV)
        positive = colour_mask(hsv, positives)
        rejected = colour_mask(hsv, negatives)
        colour = cv2.bitwise_and(positive,cv2.bitwise_not(rejected))
    else:
        positive = rejected = colour = np.zeros((h,w),np.uint8)
    edge = None
    if mode in ("shape","hybrid"):
        grey = cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
        edge = cv2.Canny(grey,35,100)
        if mode == "shape":
            for band in cv2.split(cv2.cvtColor(frame,cv2.COLOR_BGR2Lab))[1:]:
                edge |= cv2.Canny(band,18,55)
        support = cv2.dilate(edge,np.ones((5,5),np.uint8))
    if mode == "shape":
        mask = cv2.morphologyEx(edge,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
        masks = [mask]
        if background is not None:
            bg = cv2.resize(background,(w,h),interpolation=cv2.INTER_AREA)
            delta = np.max(cv2.absdiff(bg,frame),axis=2)
            masks.append(cv2.morphologyEx((delta>24).astype(np.uint8)*255,cv2.MORPH_OPEN,np.ones((3,3),np.uint8)))
    else:
        mask = cv2.morphologyEx(colour,cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
        masks = [mask]
    excluded = [np.asarray(p,np.float32) for p in profile.get("zones",[])]
    candidates, debug = [], []
    for proposal in masks:
        contours,_ = cv2.findContours(proposal,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        for cnt in sorted(contours,key=cv2.contourArea,reverse=True)[:48]:
            if cv2.contourArea(cnt)<20:
                break
            hull = cv2.convexHull(cnt)
            approx = cv2.approxPolyDP(hull,.026*cv2.arcLength(hull,True),True)
            cam = hull.reshape(-1,2)/[w-1,h-1]
            wall = transform(geometry.matrix,cam)
            metric = wall*geometry.scale
            center,axis,length,thickness = rectangle(metric)
            if thickness<1e-6:
                continue
            ratio = length/thickness
            area = float(cv2.contourArea(transform(geometry.matrix,cnt.reshape(-1,2)/[w-1,h-1]).astype(np.float32)))
            filled = min(1.,area*geometry.scale[1]/(length*thickness))
            quality = filled
            if edge is not None:
                quality = min(quality,_edge_support(approx.reshape(-1,2)/[w-1,h-1],support)) if len(approx)==4 else 0.
                if len(approx)==4:
                    wall_poly=transform(geometry.matrix,approx.reshape(-1,2)/[w-1,h-1])*geometry.scale
                    vectors=np.roll(wall_poly,-1,axis=0)-wall_poly
                    vectors/=np.maximum(np.linalg.norm(vectors,axis=1)[:,None],1e-6)
                    quality=min(quality,1-float(np.max(np.abs(np.sum(vectors*np.roll(vectors,1,axis=0),axis=1)))))
            x,y,bw,bh=cv2.boundingRect(cnt)
            on_boundary = (x==0 or y==0 or x+bw==w or y+bh==h or
                           np.min(wall)<.003 or np.max(wall)>.997)
            in_zone = any(cv2.pointPolygonTest(p,tuple(center/geometry.scale),False)>=0 for p in excluded)
            local=np.zeros((bh,bw),np.uint8)
            cv2.drawContours(local,[cnt-[x,y]],-1,255,cv2.FILLED)
            unwanted=cv2.countNonZero(cv2.bitwise_and(local,rejected[y:y+bh,x:x+bw]))/max(cv2.countNonZero(local),1)
            reason = None
            if on_boundary:
                reason = "За границей рабочей зоны"
            elif in_zone:
                reason = "Зона исключения"
            elif unwanted>.18:
                reason = "Исключённый цвет"
            elif area>limits["max_area"] or length>limits["max_length"] or thickness>limits["max_width"]:
                reason = "Слишком крупный объект"
            elif length<limits["min_length"] or thickness<limits["min_width"] or area<limits["min_area"]:
                reason = "Слишком маленький объект"
            elif not limits["min_ratio"]<=ratio<=limits["max_ratio"]:
                reason = "Пропорции вне допуска"
            elif mode!="colour" and quality<limits["shape_quality"]:
                reason = "Недостаточно опоры по сторонам"
            elif mode=="colour" and filled<.55:
                reason = "Слабое заполнение кадра"
            if diagnostic:
                debug.append({"points":(approx.reshape(-1,2)/[w-1,h-1]).tolist(),
                              "reason":reason,"length":length,"width":thickness,
                              "area":area,"ratio":ratio,"quality":quality})
            # Fragments can influence an existing pose, never establish a new track.
            partial = reason in ("Слишком маленький объект","Недостаточно опоры по сторонам") and mode!="shape" and ratio>=2 and filled>=.65 and length>=.013
            if reason and not partial:
                continue
            if any(np.linalg.norm(center-c["center"])<.006 for c in candidates):
                continue
            a,b = center-axis*length/2,center+axis*length/2
            candidates.append({"a":a.tolist(),"b":b.tolist(),"center":center.tolist(),
                               "half_width":thickness/2,"elongation":ratio,
                               "partial":partial,"confidence": quality if mode!="colour" else filled})
    candidates.sort(key=lambda c:(c["partial"],-c["confidence"]))
    masks = {"colour": cv2.bitwise_and(positive,roi), "excluded":cv2.bitwise_and(rejected,roi)}
    return candidates[:16],debug,masks


class PlateTracker:
    def __init__(self):
        self.tracker = StableTracker(association_distance=.10)
        self.confirmations = {}

    def update(self, candidates, stamp, geometry, profile_id):
        output = []
        for obj in self.tracker.update(candidates,stamp):
            ident = obj["id"]
            track = self.tracker.tracks[ident]
            full_age = stamp-track.get("last_full",0.)
            previous = self.confirmations.get(ident,0)
            observed = track["seen"]==stamp
            if obj["state"]=="tracked" and observed:
                self.confirmations[ident] = min(2,previous+1)
            elif previous<2:
                self.confirmations[ident]=0
            full = self.confirmations.get(ident,0)>=2
            state = ("candidate" if not full else "tracked" if obj["state"]=="tracked" and observed
                     else "partially_occluded" if full_age<=.15 and track["seen"]==stamp else "lost")
            points = np.asarray(obj["corners"])/geometry.scale
            axis = np.subtract(obj["b"],obj["a"])
            center = points.mean(axis=0).tolist()
            output.append({**obj,"id":f"{profile_id}:{ident}","kind":"plate","profile_id":profile_id,
                           "a":(np.array(obj["a"])/geometry.scale).tolist(),"b":(np.array(obj["b"])/geometry.scale).tolist(),
                           "center":center,"corners":points.tolist(),
                           "camera_corners": transform(geometry.inverse,points).tolist(),
                           "angle": (math.degrees(math.atan2(axis[1],axis[0]))%180
                                     if track.get("elongation",0.)>=1.2 else None),
                           "state":state,"confidence":track.get("confidence",0.),
                           "last_observed_at":track["seen"],"last_full_at":track.get("last_full"),
                           "eligible": state in ("tracked","partially_occluded")})
        self.confirmations = {k:v for k,v in self.confirmations.items() if k in self.tracker.tracks}
        return output
