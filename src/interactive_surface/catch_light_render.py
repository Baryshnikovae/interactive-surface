"""Luminous woodland artwork drawn at wall resolution."""
import math
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from .game_render import _glow


def ellipse(p, x,y,w,h, color):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QRectF(x,y,w,h))


def leaf(p, x,y, scale, angle, color):
    p.save()
    p.translate(x,y)
    p.rotate(angle)
    path=QPainterPath(QPointF(0,0))
    path.cubicTo(QPointF(-20*scale,-50*scale),QPointF(12*scale,-78*scale),QPointF(24*scale,-92*scale))
    path.cubicTo(QPointF(31*scale,-52*scale),QPointF(24*scale,-18*scale),QPointF(0,0))
    p.setPen(QPen(QColor("#c1cc8b"),1.4*scale))
    p.setBrush(QColor(color))
    p.drawPath(path)
    p.restore()


@lru_cache(maxsize=4)
def sprite(name):
    """Decode the artwork once; rendering never performs image I/O per frame."""
    image = QImage(str(Path(__file__).parent / "static" / f"catch-light-{name}.png"))
    if image.isNull():
        return image
    # Cache a 2x artwork resolution in the format Qt composites most efficiently.
    # Full source files remain in the installation for future, larger layouts.
    width = {"creature": 400, "house": 700, "moth": 400, "flora": 550}[name]
    return image.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation).convertToFormat(
        QImage.Format.Format_ARGB32_Premultiplied
    )


@lru_cache(maxsize=32)
def bright_sprite(name, gain):
    image = sprite(name).convertToFormat(QImage.Format.Format_RGBA8888)
    if image.isNull() or gain == 1:
        return image
    # Preserve alpha; lift the RGB channels only, once per brightness setting.
    import numpy as np
    pixels = np.frombuffer(image.bits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())
    rgba = pixels[:, :image.width()*4].reshape(image.height(), image.width(), 4)
    rgba[:,:,:3] = np.minimum(255, rgba[:,:,:3].astype(np.float32)*gain).astype(np.uint8)
    return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def draw_sprite(p, name, rect):
    image = bright_sprite(name, round(getattr(p,"_light_gain",1.35),1))
    if image.isNull():
        return False
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    p.drawImage(rect, image)
    return True


def creature(p,x,y,state,t):
    p.save()
    p.translate(x,y+math.sin(t*3)*2)
    if state=="falling":
        p.rotate(16*math.sin(t*7))
    elif state=="riding":
        p.rotate(max(-16,min(16, 8*math.sin(t*6))))
    if draw_sprite(p, "creature", QRectF(-79, -133, 158, 163)):
        p.restore()
        return
    _glow(p,0,-12,78,QColor("#ffd27e"),65)
    leaf(p,-28,3,.48,-64,"#879c67")
    leaf(p,-10,-48,.52,-30,"#ffd994")
    leaf(p,3,-50,.57,9,"#ffe5ae")
    ellipse(p,-24,-23,48,54,"#f8dca6")
    ellipse(p,-33,-65,66,54,"#ffeac2")
    ellipse(p,-20,17,17,15,"#f5d298")
    ellipse(p,3,17,17,15,"#f5d298")
    p.setPen(QPen(QColor("#73532d"),2.6,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
    if state=="falling":
        p.drawLine(QPointF(-14,-42),QPointF(-8,-38))
        p.drawLine(QPointF(-14,-38),QPointF(-8,-42))
        p.drawLine(QPointF(8,-42),QPointF(14,-38))
        p.drawLine(QPointF(8,-38),QPointF(14,-42))
    else:
        p.drawArc(QRectF(-18,-45,10,9),0,180*16)
        p.drawArc(QRectF(8,-45,10,9),0,180*16)
    p.drawArc(QRectF(-4,-35,8,7),180*16,180*16)
    p.setPen(QPen(QColor("#ffcf76"),3))
    p.drawLine(QPointF(0,-5),QPointF(0,6))
    p.drawLine(QPointF(-5,0),QPointF(5,0))
    p.restore()


def house(p,x,y,score):
    p.save();p.translate(x,y)
    if draw_sprite(p, "house", QRectF(-145, -212, 290, 290)):
        p.restore()
        return
    _glow(p,0,-30,155,QColor("#ffbe55"),35)
    p.setPen(QPen(QColor("#ddbc80"),2))
    p.setBrush(QColor("#51442f"))
    p.drawRoundedRect(QRectF(-70,-120,140,145),38,38)
    roof=QPainterPath(QPointF(-92,-105))
    roof.cubicTo(QPointF(-62,-170),QPointF(-20,-180),QPointF(0,-170))
    roof.cubicTo(QPointF(45,-180),QPointF(67,-145),QPointF(91,-105))
    roof.cubicTo(QPointF(35,-115),QPointF(12,-134),QPointF(0,-150))
    roof.cubicTo(QPointF(-18,-122),QPointF(-47,-110),QPointF(-92,-105))
    p.setBrush(QColor("#758354"));p.setPen(QPen(QColor("#b1c28a"),2));p.drawPath(roof)
    gradient=QLinearGradient(0,-88,0,20)
    gradient.setColorAt(0,QColor("#fff5c3"));gradient.setColorAt(1,QColor("#f9b94e"))
    p.setPen(Qt.PenStyle.NoPen);p.setBrush(gradient)
    p.drawRoundedRect(QRectF(-22,-81,44,106),22,22)
    ellipse(p,32,-83,18,18,"#ffe7a0")
    leaf(p,64,18,.35,22,"#6e9055")
    p.restore()


def paint_light(p,snapshot):
    s=snapshot.get("light")
    if not s:
        return
    t=s["elapsed"]
    p._light_gain=s.get("brightness",1.35)
    p.fillRect(QRectF(0,0,1600,1000),QColor("#000000"))
    for i in range(22):
        x=(i*173+91)%1550+25
        y=(i*113+180)%770+90
        alpha=int(50+35*(1+math.sin(t*1.1+i)))
        ellipse(p,x,y,3+i%3,3+i%3,QColor(255,215,140,alpha))
    # Place the upper path only when the physical ledge is enabled.
    if s["ledge"]["enabled"]:
        ledge=s["ledge"]
        y=lambda x: (ledge["height"] + ledge.get("slope",0.)*(x/1600-.5))*1000
        p.setPen(QPen(QColor("#9a7951"),5,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        end=s.get("path_end",.26)*1600
        p.drawLine(QPointF(0,y(0)),QPointF(end,y(end)))
        for x in (end*.25,end*.85):
            leaf(p,x,y(x),.20,-25,"#789864")
    house(p,s["home"][0]*1600,s["home"][1]*1000,snapshot.get("score",0))
    for x,y,w in ((180,920,220),(1510,925,190),(1030,920,150)):
        if not draw_sprite(p, "flora", QRectF(x-w/2, y-w*.65, w, w*.67)):
            leaf(p,x,y,.25,-30,"#698958")
            leaf(p,x,y,.22,25,"#8ba16a")
    if t>6 and s["state"]!="delivered":
        x,y=s["hazard"][0]*1600,s["hazard"][1]*1000
        p.save()
        p.translate(x, y + 3*math.sin(t*5))
        p.rotate(5*math.sin(t*4))
        p.scale(1 + .04*math.sin(t*13), 1)
        if not draw_sprite(p, "moth", QRectF(-70, -48, 140, 96)):
            _glow(p,0,0,50,QColor("#c79859"),25)
            ellipse(p,-14,-10,28,20,"#7f633e")
        p.restore()
    hx,hy=s["home"][0]*1600,s["home"][1]*1000
    count=snapshot.get("score",0)
    for i in range(min(count,12)):
        p.save(); p.translate(hx-84+(i%4)*56,hy-70-(i//4)*47); p.scale(.31,.31)
        creature(p,0,0,"happy",0.); p.restore()
    if count>12:
        p.setPen(QColor("#fff2bd")); p.setFont(QFont("Sans Serif",20)); p.drawText(QPointF(hx+65,hy-15),str(count))
    if s["state"]!="delivered":
        p.save()
        if s["state"]=="crossing" and s["ledge"].get("enabled"):
            from PySide6.QtGui import QPolygonF
            l=s["ledge"]; y=l["height"]*1000; slope=l.get("slope",0.)*1000; thick=l.get("thickness",0.)*1000
            # Only show the upper half before the transition and the lower half after it.
            # Nothing is projected onto the physical face of the ledge.
            top = s.get("crossing_progress",0.) < .5
            edge0=y-slope/2+(0 if top else thick); edge1=y+slope/2+(0 if top else thick)
            limit=-1000 if top else 2000
            clip=QPainterPath(); clip.addPolygon(QPolygonF([QPointF(0,limit),QPointF(1600,limit),QPointF(1600,edge1),QPointF(0,edge0)])); p.setClipPath(clip)
        creature(p,s["x"]*1600,s["y"]*1000,s["state"],t)
        p.restore()
    if snapshot.get("phase")=="won":
        p.setFont(QFont("Sans Serif",38,QFont.Weight.Bold))
        p.drawText(QRectF(300,820,1000,90),Qt.AlignmentFlag.AlignCenter,"Все дома!")
