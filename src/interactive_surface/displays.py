"""Isolate Qt in a subprocess so the FastAPI service is independent of GUI threads."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time


def discover() -> list[dict]:
    try:
        p = subprocess.run([sys.executable, "-m", "interactive_surface.projector_host", "--list"], capture_output=True, text=True, timeout=7)
        if p.returncode != 0:
            return []
        screens = json.loads(p.stdout.strip().splitlines()[-1])
        return screens if isinstance(screens, list) else []
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return []


def prefer_display(items: list[dict]) -> int | None:
    if not items:
        return None
    return next((d["id"] for d in items if not d["primary"]), items[0]["id"])


class ProjectorService:
    def __init__(self):
        self.proc = None
        self.lock = threading.RLock()
        self.screen_id = None
        self.mode = "calibrate"
        self.quad = [[.12,.13],[.88,.13],[.88,.87],[.12,.87]]
        self.virtual = False
        self.background = "black"
        self.sample_light = None
        self.error = ""
        self.display = None
        self.active_point = None
        self.ledge_height = .5
        self.ledge_geometry = {"height":.5,"slope":0.,"thickness":0.}

    def screens(self):
        return discover()

    def open(self, screen_id: int | str, windowed=False, expected=None):
        with self.lock:
            if screen_id == "virtual":
                self.close()
                self.virtual = True
                self.screen_id = "virtual"
                self.error = ""
                return self.status()
            screens = self.screens()
            if not isinstance(screen_id, int) or screen_id not in [x["id"] for x in screens]:
                raise ValueError("Указанный дисплей недоступен")
            target = next(screen for screen in screens if screen["id"] == screen_id)
            if expected is not None and target != expected:
                raise ValueError("Список экранов изменился. Обновите список и выберите экран снова")
            if self.proc and self.proc.poll() is None and target == self.display and windowed == self.windowed:
                return self.status()
            self.close()
            args = [sys.executable, "-u", "-m", "interactive_surface.projector_host",
                    "--screen", str(screen_id), "--expected", json.dumps(target)]
            if windowed:
                args.append("--windowed")
            try:
                proc = subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, bufsize=1,
                )
                responses = queue.Queue()
                threading.Thread(target=lambda: responses.put(proc.stdout.readline()), daemon=True).start()
                try:
                    response = json.loads(responses.get(timeout=7))
                except (queue.Empty, ValueError) as exc:
                    proc.terminate()
                    raise ValueError("Не удалось открыть проекционное окно. Проверьте поддержку Qt/дисплея") from exc
                if not response.get("ready"):
                    proc.terminate()
                    raise ValueError(response.get("error", "Ошибка проекционного окна"))
            except OSError as exc:
                raise ValueError(f"Не удалось запустить проектор: {exc}") from exc
            self.proc = proc
            self.display = response["display"]
            self.windowed = windowed
            self.screen_id = screen_id
            self.virtual = False
            self.error = ""
            self._send({"action":"quad","points":self.quad})
            self._send({"action":"ledge",**self.ledge_geometry})
            self._send({"action":"mode","mode":self.mode})
            self._send({"action":"background","background":self.background})
            return self.status()

    def _send(self, payload: dict):
        if self.proc and self.proc.poll() is None and self.proc.stdin:
            try:
                self.proc.stdin.write(json.dumps(payload, ensure_ascii=False)+"\n")
                self.proc.stdin.flush()
            except (OSError, BrokenPipeError):
                self.error = "Проекционное окно отключилось"

    def set_mode(self, mode: str):
        if mode not in ("identify","calibrate","verify","ready","background","game","menu","ledge","alignment"):
            raise ValueError("Неизвестный режим проекции")
        with self.lock:
            self.mode=mode
            self._send({"action":"mode","mode":mode})

    def set_ledge_preview(self, geometry):
        with self.lock:
            self.ledge_geometry = dict(geometry) if isinstance(geometry,dict) else {"height":geometry,"slope":0.,"thickness":0.}
            self.ledge_height = self.ledge_geometry["height"]
            self._send({"action":"ledge",**self.ledge_geometry})

    def publish_alignment(self, objects):
        with self.lock:
            self._send({"action":"alignment_frame","objects":objects})

    def set_sample_light(self, colour):
        with self.lock:
            self.sample_light=colour
            self._send({"action":"sample_light","colour":colour})

    def set_background(self, background: str):
        if background not in ("black", "white"):
            raise ValueError("Некорректный цвет фона")
        with self.lock:
            self.background = background
            self._send({"action":"background","background":background})

    def set_quad(self, quad: list):
        with self.lock:
            self.quad=quad
            self._send({"action":"quad","points":quad})

    def highlight(self, point):
        with self.lock:
            self.active_point = point
            self._send({"action": "highlight", "point": point})

    def publish_menu(self, frame):
        with self.lock:
            if self.mode == "menu":
                self._send({"action": "menu_frame", "frame": frame})

    def publish_game(self, frame: dict):
        # Server owns physics; only lean immutable snapshots travel to the Qt display.
        with self.lock:
            if self.mode == "game" and not self.virtual:
                self._send({"action":"game_frame","frame":frame})

    def close(self):
        with self.lock:
            self._send({"action":"quit"})
            if self.proc:
                try:
                    self.proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    self.proc.terminate()
            self.proc=None
            self.display=None
            self.virtual=False
            self.screen_id=None

    def status(self):
        with self.lock:
            active=self.virtual or (self.proc is not None and self.proc.poll() is None)
            return {"active":active, "screen":self.screen_id if active else None, "virtual":self.virtual, "mode":self.mode, "quad":self.quad, "background":self.background, "sample_light":self.sample_light, "error":self.error, "display":self.display, "windowed":getattr(self, "windowed", False) if active and not self.virtual else False, "active_point":self.active_point, "ledge_height":self.ledge_height}
