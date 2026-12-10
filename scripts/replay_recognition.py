"""Measure legacy and V2 detection on the same recorded clip, without a camera."""
import argparse
import json
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from interactive_surface.geometry import WALL, homography, quad
from interactive_surface.recognition import ColourSettings, detect
from interactive_surface.recognition_v2 import Geometry, PlateTracker, detect_plate


def replay(video, profile, camera_quad, legacy, max_frames):
    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise ValueError(f"Cannot read {video}")
    geometry=Geometry(camera_quad,homography(quad(camera_quad),WALL),profile.get("aspect",1.6))
    tracker=PlateTracker()
    times={"legacy_ms":[],"v2_detection_ms":[],"v2_tracking_ms":[]}
    count={"legacy_positive":0,"v2_eligible":0}
    total=0
    fps=float(capture.get(cv2.CAP_PROP_FPS)) or 30
    try:
        while total<max_frames:
            ok,frame=capture.read()
            if not ok:
                break
            start=perf_counter()
            observed,_,_=detect(frame,legacy,camera_quad)
            times["legacy_ms"].append((perf_counter()-start)*1000)
            count["legacy_positive"]+=bool(observed)
            start=perf_counter()
            candidates,_,_=detect_plate(frame,profile,geometry)
            track_start=perf_counter()
            objects=tracker.update(candidates,total/fps,geometry,"replay")
            times["v2_detection_ms"].append((track_start-start)*1000)
            times["v2_tracking_ms"].append((perf_counter()-track_start)*1000)
            count["v2_eligible"]+=any(o["eligible"] for o in objects)
            total+=1
    finally:
        capture.release()
    return {"frames":total,"fps":fps,**count,
            "p50_p95":{k:np.percentile(v,[50,95]).round(2).tolist() if v else [] for k,v in times.items()}}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video",type=Path)
    parser.add_argument("config",type=Path,help="JSON with profile, camera_quad, legacy settings")
    parser.add_argument("--max-frames",type=int,default=3000)
    args=parser.parse_args()
    settings=json.loads(args.config.read_text())
    print(json.dumps(replay(args.video,settings["profile"],settings["camera_quad"],
                            ColourSettings.from_dict(settings["legacy"]),args.max_frames),indent=2))
