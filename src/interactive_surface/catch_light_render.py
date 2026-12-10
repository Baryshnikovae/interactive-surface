"""Luminous woodland artwork drawn at wall resolution."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainterPath, QPen, QRadialGradient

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


def creature(p,x,y,state,t):
    p.save()
    p.translate(x,y+math.sin(t*3)*2)
    if state=="falling":
        p.rotate(16*math.sin(t*7))
    elif state=="riding":
        p.rotate(max(-16,min(16, 8*math.sin(t*6))))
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
    p.fillRect(QRectF(0,0,1600,1000),QColor("#000000"))
    for i in range(22):
        x=(i*173+91)%1550+25
        y=(i*113+180)%770+90
        alpha=int(50+35*(1+math.sin(t*1.1+i)))
        ellipse(p,x,y,3+i%3,3+i%3,QColor(255,215,140,alpha))
    # Place the upper path only when the physical ledge is enabled.
    if s["ledge"]["enabled"]:
        y=s["spawn_y"]*1000
        p.setPen(QPen(QColor("#9a7951"),5,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(130,y),QPointF(510,y))
        for x in (180,480):
            leaf(p,x,y,.20,-25,"#789864")
    house(p,s["home"][0]*1600,s["home"][1]*1000,snapshot.get("score",0))
    for x,y in ((180,880),(1510,900),(1060,895)):
        leaf(p,x,y,.25,-30,"#698958")
        leaf(p,x,y,.22,25,"#8ba16a")
    if t>6 and s["state"]!="delivered":
        x,y=s["hazard"][0]*1600,s["hazard"][1]*1000
        _glow(p,x,y,50,QColor("#c79859"),25)
        ellipse(p,x-14,y-10,28,20,"#7f633e")
        leaf(p,x-12,y,.26,-65+15*math.sin(t*15),"#d0b37c")
        leaf(p,x+12,y,.26,65-15*math.sin(t*15),"#d0b37c")
    if s["state"]!="delivered":
        creature(p,s["x"]*1600,s["y"]*1000,s["state"],t)
    else:
        creature(p,s["home"][0]*1600-80,s["home"][1]*1000,"happy",t)
    p.setPen(QColor("#f5d393"))
    p.setFont(QFont("Sans Serif",25))
    p.drawText(QRectF(80,45,1440,60),Qt.AlignmentFlag.AlignCenter,
               "Поймай и бережно доставь домой  ·  "+str(snapshot.get("score",0))+" / "+str(snapshot.get("target",5)))
    if snapshot.get("phase")=="won":
        p.setFont(QFont("Sans Serif",38,QFont.Weight.Bold))
        p.drawText(QRectF(300,820,1000,90),Qt.AlignmentFlag.AlignCenter,"Все дома!")
