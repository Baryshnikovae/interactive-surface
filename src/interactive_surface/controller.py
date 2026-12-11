"""One process owns installation state, shared between all authenticated browsers."""
from __future__ import annotations

from datetime import datetime, timezone
import threading
import time


from .recognition_profiles import Profiles
from .recognition_runtime import Runtime

from .visitor_menu import VisitorSelection, menu_settings

from .cameras import CameraService, discover as discover_cameras, prefer_camera
from .displays import ProjectorService, prefer_display
from .geometry import Calibration, quad
from .recognition import RecognitionService
from .game import GameEngine, GameSettings
from .storage import Store

DEFAULT_CAMERA_QUAD = [[.14,.15],[.86,.15],[.86,.85],[.14,.85]]
DEFAULT_PROJECTOR_QUAD = [[.12,.13],[.88,.13],[.88,.87],[.12,.87]]


class Controller:
    def __init__(self, store: Store | None = None):
        self.lock = threading.RLock()
        self.camera = CameraService()
        self.projector = ProjectorService()
        self.store = store or Store()
        self.camera_zoom_store = Store(self.store.path.with_name("camera-zoom.json"))
        try:
            self.camera.set_zoom(self.camera_zoom_store.read().get("zoom", 1.0))
        except (ValueError, TypeError):
            self.camera.set_zoom(1.0)
        self.ledge_store = Store(self.store.path.with_name("wall-ledge.json"))
        data = self.ledge_store.read()
        height = data.get("height", .5)
        self.ledge = {"enabled": data.get("enabled") is True,
                      "height": float(height) if isinstance(height, (int, float)) and 0 <= height <= 1 else .5}
        for key in ("slope", "thickness", "offset_x", "offset_y"):
            value = data.get(key, 0.)
            self.ledge[key] = float(value) if isinstance(value, (int,float)) and not isinstance(value,bool) and -1 <= value <= 1 else 0.
        self.ledge_preview = None
        self.alignment_preview = None
        self.theme_store = Store(self.store.path.with_name("theme-settings.json"))
        theme_data = self.theme_store.read()
        self.variants = theme_data.get("variants", {})
        if not isinstance(self.variants, dict):
            self.variants = {}
        self.variants = {key: value for key, value in self.variants.items() if isinstance(value, dict)}
        self.camera_quad = [p[:] for p in DEFAULT_CAMERA_QUAD]
        self.projector_quad = [p[:] for p in DEFAULT_PROJECTOR_QUAD]
        self.verified = False
        self.colour_pending = False
        self.selected_resolution = None
        self.saved = self.store.read()
        self.warning = ""
        self._geometry_cache = None
        self.recognition = RecognitionService(self.camera, self._recognition_geometry)
        if self.saved.get("recognition"):
            self.recognition.restore(self.saved["recognition"])
        self.profiles = Profiles(self.store.path.with_name("recognition-v2"), self.saved.get("recognition") or {})
        self.recognition_v2 = Runtime(self.camera,self.profiles,self.v2_geometry,self.v2_signature,
                                      lambda: self.projector.mode)
        self.recognition_preview = None
        try:
            previous_game = self.saved.get("game", {})
            theme = theme_data.get("theme", previous_game.get("theme", "classic"))
            game_settings = GameSettings.parse({**previous_game, **self.variants.get(theme, {}), "theme": theme})
        except ValueError:
            game_settings = GameSettings()
        # Shorten the former default path; retain deliberately adjusted positions.
        if game_settings.light_path_end == .26:
            game_settings.light_path_end = .16
        # Earlier Createch builds forced 23 px in the browser. Migrate that
        # old theme-only value at startup too: the real Qt projector must use
        # the same new size even when nobody opens the web controls.
        if game_settings.theme == "createch" and game_settings.ball_radius in (14, 23):
            game_settings.ball_radius = 19
        self.game = GameEngine(lambda: self.input_objects("game"), self.projector.publish_game,
                               config=game_settings.__dict__, ledge_provider=lambda: self.ledge.copy())

        self.menu_store = Store(self.store.path.with_name("visitor-menu.json"))
        try:
            self.menu = menu_settings(self.menu_store.read(), self.game.available_games)
        except (ValueError, TypeError):
            self.menu = menu_settings({}, self.game.available_games)
        self.selection = VisitorSelection()
        self.visitor_round = False
        self.operator_game_settings = None
        self.visitor_won_at = None
        self.menu_stop = threading.Event()
        self.menu_thread = threading.Thread(target=self._menu_loop, daemon=True)
        self.menu_thread.start()

    def configure_menu(self, data):
        with self.lock:
            self.menu = menu_settings(data, self.game.available_games)
            self.menu_store.write(self.menu)
            if not self.menu["enabled"] and self.projector.mode == "menu":
                self.projector.set_mode("ready")
            self.selection = VisitorSelection()
            return self.menu

    def _leave_visitor_round(self):
        if self.operator_game_settings is not None:
            self.game.configure(self.operator_game_settings)
            self.operator_game_settings = None
        self.visitor_round = False
        self.visitor_won_at = None

    def show_menu(self):
        with self.lock:
            if not self.menu["enabled"]:
                raise ValueError("Включите меню посетителя в настройках")
            if not self.verified or not self.projector.status()["active"] or not self.camera.status()["ready"] or not self.input_ready("menu"):
                raise ValueError("Подключите устройства и завершите настройку пластинки")
            self.game.stop()
            self.selection = VisitorSelection()
            self._leave_visitor_round()
            self.projector.set_mode("menu")
            return self.menu

    def _menu_loop(self):
        while not self.menu_stop.wait(.05):
            with self.lock:
                if self.projector.mode == "menu":
                    if not self.verified or not self.projector.status()["active"] or not self.camera.status()["ready"]:
                        self.selection = VisitorSelection()
                        continue
                    objects = self.input_objects("menu")
                    selected = self.selection.update(self.menu["cards"], objects, self.menu["seconds"])
                    self.projector.publish_menu(self.selection.frame)
                    if selected:
                        self.operator_game_settings = self.game.state()["settings"]
                        theme = selected["theme"]
                        defaults = GameSettings.parse({"theme": theme}).__dict__
                        self.game.configure({**defaults, **self.variants.get(theme, {}), "cycle_mode": "manual"})
                        self.game.start(selected["game"])
                        self.visitor_round = True
                        self.projector.set_mode("game")
                elif self.visitor_round and self.game.state()["phase"] == "won":
                    now = time.monotonic()
                    self.visitor_won_at = self.visitor_won_at or now
                    if now-self.visitor_won_at >= 2.7:
                        self._leave_visitor_round()
                        if self.menu["enabled"] and self.projector.status()["active"] and self.camera.status()["ready"] and self.verified and self.input_ready("menu"):
                            self.show_menu()

    def _recognition_geometry(self):
        from .geometry import homography, WALL
        with self.lock:
            key = tuple(tuple(p) for p in self.camera_quad)
            if self._geometry_cache is None or self._geometry_cache[0] != key:
                self._geometry_cache = (key, {"quad": [list(p) for p in key],
                                              "matrix": homography(quad(key),WALL)})
            return self._geometry_cache[1]

    def v2_geometry(self):
        value=self._recognition_geometry()
        return value["quad"],value["matrix"]

    def v2_signature(self):
        cam=self.camera.status()
        return {"camera":cam["selected"],"resolution":cam["resolution"],
                "camera_quad":[p[:] for p in self.camera_quad],
                "projector_quad":[p[:] for p in self.projector_quad]}

    def input_ready(self,target):
        ready=self.recognition_v2.readiness(target)
        if ready is not None:
            return ready
        return self.recognition.settings is not None and not self.colour_pending

    def input_objects(self,target):
        if not self.verified:
            return []
        if self.recognition_v2.config(target):
            objects = self.recognition_v2.objects(target)
        else:
            state=self.recognition.state()
            age=state["camera_latency_ms"]
            if age is None or age>100:
                return []
            objects=[o for o in state["objects"] if o["last_seen_age_ms"]+age<=100
                     and (target!="menu" or o["state"]=="tracked")]
        if target != "game":
            return objects
        dx,dy=self.ledge["offset_x"],self.ledge["offset_y"]
        if not (dx or dy):
            return objects
        corrected=[]
        for obj in objects:
            item=dict(obj)
            for key in ("corners",):
                if key in item:
                    item[key]=[[x+dx,y+dy] for x,y in item[key]]
            for key in ("center","a","b","selector"):
                if key in item:
                    item[key]=[item[key][0]+dx,item[key][1]+dy]
            corrected.append(item)
        return corrected

    def set_ledge(self, enabled, height, slope=0., thickness=0., offset_x=0., offset_y=0.):
        import math
        values=(height,slope,thickness,offset_x,offset_y)
        limits=((0,1),(-.8,.8),(0,.3),(-.25,.25),(-.25,.25))
        if type(enabled) is not bool or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi for v,(lo,hi) in zip(values,limits)):
            raise ValueError("Проверьте положение, толщину и смещение")
        with self.lock:
            self.ledge={"enabled":enabled,**dict(zip(("height","slope","thickness","offset_x","offset_y"),map(float,values)))}
            self.ledge_store.write(self.ledge)
            if self.ledge_preview is not None:
                self.projector.set_ledge_preview(self.ledge)
            return self.ledge.copy()

    def alignment(self, action):
        with self.lock:
            if action == "start":
                if not self.verified or not self.projector.status()["active"]:
                    raise ValueError("Сначала подключите экран и завершите совмещение")
                if self.game.state()["phase"] in ("playing", "preview"):
                    raise ValueError("Остановите игру перед проверкой")
                if self.ledge_preview is not None:
                    self.preview_ledge(False)
                if self.alignment_preview is None:
                    self.alignment_preview=self.projector.mode
                self.projector.set_mode("alignment")
            elif action == "frame":
                if self.alignment_preview is None:
                    raise ValueError("Сначала включите проверку")
                objects=self.input_objects("game")
                self.projector.publish_alignment(objects)
                return objects
            elif action == "stop" and self.alignment_preview is not None:
                previous=self.alignment_preview
                self.alignment_preview=None
                if self.projector.mode == "alignment":
                    self.projector.set_mode(previous)
            return []

    def preview_ledge(self, enabled):
        with self.lock:
            if enabled:
                if self.alignment_preview is not None:
                    self.alignment("stop")
                if not self.verified or not self.projector.status()["active"]:
                    raise ValueError("Сначала подключите экран и завершите совмещение")
                if self.ledge_preview is None:
                    self.ledge_preview = self.projector.mode
                self.projector.set_ledge_preview(self.ledge)
                self.projector.set_mode("ledge")
            elif self.ledge_preview is not None:
                previous = self.ledge_preview
                self.ledge_preview = None
                if self.projector.mode == "ledge":
                    self.projector.set_mode(previous)
            return self.projector.status()

    def devices(self) -> dict:
        screens = self.projector.screens()
        cameras = self.camera.devices()
        return {"cameras": cameras, "screens": screens, "recommended_camera": prefer_camera([d for d in cameras if d["id"] != "simulation"]), "recommended_screen": prefer_display(screens)}

    def select_camera(self, identity: str, width: int, height: int) -> dict:
        with self.lock:
            old = self.camera.status()
            requested = (width, height)
            if old["selected"] == identity and old["ready"] and requested == self.selected_resolution:
                return old
            result = self.camera.select(identity, width, height)
            if old["selected"] != identity or self.selected_resolution != requested:
                self.game.stop()
                self.verified = False
                self.recognition.restore({})
                self.colour_pending = False
            self.selected_resolution = requested
            self._restore_if_compatible()
            return result

    def set_camera_zoom(self, value):
        with self.lock:
            if abs(float(value) - self.camera.zoom) < 0.0001:
                return self.state()
            self.camera.set_zoom(value)
            self.camera_zoom_store.write({"zoom": self.camera.zoom})
            self.game.stop()
            self.verified = False
            self.camera_quad = [p[:] for p in DEFAULT_CAMERA_QUAD]
            return self.state()

    def open_projector(self, screen, windowed=False, expected=None):
        with self.lock:
            previous = self.projector.status()
            data = self.projector.open(screen, windowed, expected)
            if any(previous[key] != data[key] for key in ("screen", "display", "windowed", "active")):
                self.game.stop()
                self.verified = False
            restored = self._restore_if_compatible()
            if not restored and not self.verified:
                self.projector.set_mode("calibrate")
            return self.projector.status()

    def _restore_if_compatible(self) -> bool:
        """Restore only profiles from exactly the same camera, resolution and screen."""
        data = self.saved
        if not data or self.verified:
            return False
        cam, pro = self.camera.status(), self.projector.status()
        if not cam["ready"] or not pro["active"]:
            return False
        if abs(data.get("camera_zoom", 1.0) - cam["zoom"]) > .0001 or data.get("camera_id") != cam["selected"] or data.get("camera_resolution") != cam["resolution"] or (not data.get("display") and data.get("screen_id") != pro["screen"]):
            return False
        try:
            calibration = Calibration(data["camera_quad"], data["projector_quad"],
                                      tuple(cam["resolution"]), tuple(self.calculate().projector_resolution))
            if not self._matching_output(data, pro) or data.get("projector_resolution") != list(calibration.projector_resolution):
                return False
            self.camera_quad = quad(data["camera_quad"]).tolist()
            self.projector_quad = quad(data["projector_quad"]).tolist()
        except (ValueError, KeyError, TypeError):
            return False
        self.projector.set_quad(self.projector_quad)
        self.projector.set_background(data.get("recognition", {}).get("background", "black"))
        self.recognition.restore(data.get("recognition", {}))
        self.colour_pending = False
        self.projector.set_mode("ready")
        self.verified = True
        return True

    @staticmethod
    def _matching_output(saved, current):
        previous = saved.get("display")
        if previous is None and not saved.get("windowed"):
            return not current["windowed"]
        current_display = current["display"]
        if previous is None or current_display is None:
            return previous == current_display and saved.get("windowed", False) == current["windowed"]
        keys = ("name", "serial", "model", "resolution", "dpr")
        return (all(previous.get(key) == current_display.get(key) for key in keys)
                and saved.get("windowed", False) == current["windowed"])

    def _save_recognition(self) -> None:
        data = self.store.read()
        if data:
            data["recognition"] = {
                "background": self.recognition.background,
                "settings": self.recognition.settings.to_dict() if self.recognition.settings else None,
                "profiles": {name: colour.to_dict() for name, colour in self.recognition.profiles.items()},
            }
            self.store.write(data)
            self.saved = self.store.read()

    def update_points(self, which: str, points: list) -> dict:
        validated = quad(points).tolist()
        with self.lock:
            if (which == "camera" and validated == self.camera_quad
                    or which == "projector" and validated == self.projector_quad):
                return self.state()
            if which == "camera":
                self.camera_quad = validated
            elif which == "projector":
                self.projector_quad = validated
                self.projector.set_quad(validated)
            else:
                raise ValueError("Неизвестная система координат")
            self.game.stop()
            self.verified = False
            return self.state()

    def calculate(self) -> Calibration:
        cam = self.camera.status()
        pro = self.projector.status()
        if not cam["selected"] or not cam["ready"]:
            raise ValueError("Сначала выберите и включите камеру")
        if not pro["active"]:
            raise ValueError("Сначала откройте проекционное окно")
        if pro["virtual"]:
            res=(1920,1080)
        else:
            selected=pro["display"]
            if not selected:
                raise ValueError("Выбранный дисплей больше не подключён")
            res=tuple(selected["resolution"])
        return Calibration(self.camera_quad, self.projector_quad, tuple(cam["resolution"]), res)

    def verify(self) -> dict:
        with self.lock:
            calibration = self.calculate()
            info = calibration.info()
            self.verified = False
            self.projector.set_mode("verify")
            return info

    def complete(self) -> dict:
        with self.lock:
            calibration=self.calculate()
            if self.projector.mode not in ("verify", "calibrate"):
                raise ValueError("Перед завершением проверьте проекцию тестовой сеткой")
            camera=self.camera.status()
            projector=self.projector.status()
            payload = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "camera_id":camera["selected"],
                "camera_zoom":camera["zoom"],
                "camera_resolution":list(calibration.camera_resolution),
                "screen_id":projector["screen"],
                "display":projector["display"],
                "windowed":projector["windowed"],
                "projector_resolution":list(calibration.projector_resolution),
                "ledge":self.ledge.copy(),
            "camera_quad":self.camera_quad,
                "projector_quad":self.projector_quad,
                "matrices":calibration.info(),
                "simulation": camera["simulation"] or projector["virtual"],
            }
            if self.saved.get("recognition") and self.saved.get("camera_id")==camera["selected"] and self.saved.get("camera_resolution")==camera["resolution"]:
                payload["recognition"] = self.saved["recognition"]
                if not self.colour_pending:
                    self.recognition.restore(payload["recognition"])
            payload["game"] = self.game.state()["settings"]
            self.store.write(payload)
            self.saved=self.store.read()
            self.verified=True
            self.projector.set_mode("ready")
            return self.state()

    def restore(self) -> dict:
        with self.lock:
            data=self.saved
            if not data:
                raise ValueError("Нет сохранённой калибровки")
            camera=self.camera.status()
            projector=self.projector.status()
            if abs(data.get("camera_zoom", 1.0)-camera["zoom"]) > .0001 or data.get("camera_id")!=camera["selected"] or data.get("camera_resolution")!=camera["resolution"]:
                raise ValueError("Камера или её разрешение изменились; настройте точки заново")
            if not data.get("display") and data.get("screen_id")!=projector["screen"]:
                raise ValueError("Проекционный экран изменился; настройте точки заново")
            cal=self.calculate()
            if not self._matching_output(data, projector) or list(cal.projector_resolution)!=data.get("projector_resolution"):
                raise ValueError("Разрешение проектора изменилось; нужна повторная калибровка")
            self.camera_quad=quad(data["camera_quad"]).tolist()
            self.projector_quad=quad(data["projector_quad"]).tolist()
            self.projector.set_quad(self.projector_quad)
            self.projector.set_mode("ready")
            self.game.stop()
            self.recognition.restore(data.get("recognition", {}))
            self.projector.set_background(self.recognition.background)
            self.colour_pending = False
            self.verified=True
            return self.state()

    def reset(self):
        with self.lock:
            self.camera_quad=[p[:] for p in DEFAULT_CAMERA_QUAD]
            self.projector_quad=[p[:] for p in DEFAULT_PROJECTOR_QUAD]
            self.projector.set_quad(self.projector_quad)
            self.projector.set_mode("calibrate")
            self.verified=False
            self.recognition.restore({})
            self.colour_pending = False
            self.game.stop()
            self.store.clear()
            self.saved={}
            return self.state()

    def choose_background(self, background: str) -> dict:
        with self.lock:
            if not self.verified:
                raise ValueError("Сначала завершите калибровку камеры и проектора")
            self.game.stop()
            self.recognition.change_background(background)
            self.projector.set_background(background)
            self.projector.set_mode("background")
            return self.recognition.state()

    def freeze_recognition(self):
        with self.lock:
            if not self.verified:
                raise ValueError("Сначала завершите калибровку")
            return self.recognition.freeze()

    def teach_recognition(self, points=None, regions=None, negative_regions=None, preview=False):
        with self.lock:
            if not self.verified:
                raise ValueError("Сначала завершите калибровку")
            result = self.recognition.learn(points, regions=regions, negative_regions=negative_regions)
            self.colour_pending = preview
            if not preview:
                self._save_recognition()
            return result

    def finish_recognition(self):
        with self.lock:
            if not self.verified or self.recognition.settings is None:
                raise ValueError("Сначала завершите калибровку и обучение цвета")
            self._save_recognition()
            self.colour_pending = False
            self.projector.set_mode("ready")
            return self.state()

    def start_game(self, game: str = "hole") -> dict:
        with self.lock:
            self._leave_visitor_round()
            if not self.verified or not self.projector.status()["active"] or not self.camera.status()["ready"]:
                raise ValueError("Сначала завершите пространственную калибровку и включите проектор")
            if not self.input_ready("game"):
                raise ValueError("Примените профиль распознавания для этой установки")
            result = self.game.start(game)
            self.projector.set_mode("game")
            return result

    def preview_game(self, game="hole") -> dict:
        # Visual preview is intentionally possible before camera calibration.
        with self.lock:
            self._leave_visitor_round()
            result = self.game.preview(game)
            self.projector.set_mode("game")
            return result

    def start_demo(self, game="hole") -> dict:
        # Demo uses synthetic spawning and needs no camera or recognition.
        with self.lock:
            self._leave_visitor_round()
            result = self.game.start_demo(game)
            self.projector.set_mode("game")
            return result

    def stop_game(self) -> dict:
        with self.lock:
            self._leave_visitor_round()
            state = self.game.stop()
            self.projector.set_mode("ready")
            return state

    def configure_game(self, updates: dict) -> dict:
        with self.lock:
            if self.visitor_round:
                self.game.stop()
                self._leave_visitor_round()
                self.projector.set_mode("ready")
            current = self.game.state()["settings"]
            theme = updates.get("theme", current["theme"])
            if theme != current["theme"]:
                self.variants[current["theme"]] = current
                variant = self.variants.get(theme, GameSettings.parse({"theme": theme}).__dict__)
                updates = {**variant, **updates}
            state = self.game.configure(updates)
            self.variants[theme] = state["settings"]
            self.theme_store.write({"theme": theme, "variants": self.variants})
            data = self.store.read()
            if data:
                data["game"] = state["settings"]
                self.store.write(data)
                self.saved = self.store.read()
            return state

    def state(self) -> dict:
        return {
            "ledge":self.ledge.copy(),
            "camera_quad":self.camera_quad,
            "projector_quad":self.projector_quad,
            "camera":self.camera.status(),
            "projector":self.projector.status(),
            "verified":self.verified,
            "has_saved_profile":bool(self.saved),
            "saved_at":self.saved.get("timestamp"),
            "saved_devices": {key: self.saved[key] for key in ("camera_id", "camera_resolution", "screen_id", "display", "windowed") if key in self.saved},
            "colour_pending":self.colour_pending,
            "saved_simulation":self.saved.get("simulation",False),
            "recognition": {**self.recognition.state(),"configured":self.input_ready("game")},
            "game": self.game.state(),
        }

    def close(self):
        self.menu_stop.set()
        self.menu_thread.join(timeout=2)
        self.game.close()
        self.recognition_v2.close()
        self.recognition.close()
        self.camera.close()
        self.projector.close()
