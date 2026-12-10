"""Visitor selection using the same wall coordinates as the games."""
from __future__ import annotations

import math
from time import monotonic

DEFAULT_CARDS = [
    {"label": "Шарики и лунка", "game": "hole", "theme": "classic"},
    {"label": "Креатех", "game": "hole", "theme": "createch"},
]


def menu_settings(data, games):
    seconds = float(data.get("seconds", 2))
    if not math.isfinite(seconds) or not .5 <= seconds <= 8:
        raise ValueError("Удержание должно занимать от 0,5 до 8 секунд")
    cards = data.get("cards", DEFAULT_CARDS)
    if not isinstance(cards, list) or not 1 <= len(cards) <= 4:
        raise ValueError("Добавьте от одной до четырёх карточек")
    result = []
    for card in cards:
        if not isinstance(card, dict):
            raise ValueError("Неверная карточка")
        label = str(card.get("label", "")).strip()
        game, theme = card.get("game"), card.get("theme")
        if not 1 <= len(label) <= 36 or game not in games or theme not in ("classic", "createch"):
            raise ValueError("Проверьте название, игру и оформление карточки")
        result.append({"label": label, "game": game, "theme": theme})
    return {"enabled": bool(data.get("enabled")), "seconds": seconds, "cards": result}


class VisitorSelection:
    def __init__(self):
        self.target = None
        self.since = 0.
        self.last_observation = None
        self.frame = {"cards": []}

    def update(self, cards, objects, seconds):
        width = .80 / len(cards)
        boxes = [[.10 + i*width, .37, width-.02, .27] for i in range(len(cards))]
        hits = {}
        for obj in objects:
            if obj.get("state") != "tracked" or len(obj.get("corners", ())) != 4:
                continue
            x, y = obj.get("selector") or [sum(point[axis] for point in obj["corners"]) / 4 for axis in (0, 1)]
            for i, (left, top, w, h) in enumerate(boxes):
                if left <= x <= left+w and top <= y <= top+h:
                    hits[(i,obj["id"],obj.get("config_revision"))] = obj.get("captured_at")
        current = next(iter(hits)) if len(hits) == 1 else None
        observation=hits.get(current) if current else None
        now = observation if observation is not None else monotonic()
        if (current != self.target or (observation is not None and self.last_observation is not None
                                      and observation-self.last_observation>.10)):
            self.target, self.since = current, now
        self.last_observation = observation
        progress = min(1., (now-self.since)/seconds) if current else 0.
        self.frame = {"cards": [{**card, "box": box} for card, box in zip(cards, boxes)],
                      "selected": current[0] if current else None, "progress": progress}
        return cards[current[0]] if progress >= 1. else None
