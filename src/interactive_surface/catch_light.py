"""One-player transport game. Coordinates are physical wall units."""
from __future__ import annotations

import math

W, H = 1600., 1000.
RADIUS = 30.


class CatchLightRound:
    def __init__(self, settings, ledge=None, demo=False):
        self.settings = settings
        self.ledge = ledge or {"enabled": False, "height": .38}
        self.demo = demo
        self.elapsed = 0.
        self.score = 0
        self.finished = False
        self.state = "falling"
        ledge_bottom = (self.ledge["height"] + self.ledge.get("slope",0.)*(420./W-.5) + self.ledge.get("thickness",0.))*H
        self.spawn_y = max(0., min(H-180.,ledge_bottom)) if self.ledge["enabled"] else 270.
        self.spawn_offset = 145. if self.ledge["enabled"] else 35.
        self.x, self.y = 420., self.spawn_y + self.spawn_offset
        self.vx, self.vy = 0., 0.
        self.home = (1270., 770.)
        self.entry_time = 0.
        self.update_layout()
        if self.ledge["enabled"]:
            self.begin_entry()
        self.track = None
        self.carry_id = None
        self.previous_track = None
        self.last_motion_at = 0.
        self.slide = 0.
        self.invulnerable = 0.
        self.pickup_cooldown = 0.
        self.wait = 0.
        self.misses = 0

    def update_layout(self):
        self.home = (self.settings.light_home_x*W, self.settings.light_home_y*H)

    def ledge_top(self, x):
        return (self.ledge["height"]+self.ledge.get("slope",0.)*(x/W-.5))*H

    def begin_entry(self):
        self.state = "entering"
        self.entry_time = 0.
        self.x = -100.
        self.y = self.ledge_top(0)-RADIUS
        self.carry_id = None
        self.previous_track = None
        self.vx = self.vy = 0.

    def respawn(self):
        if self.ledge["enabled"]:
            self.begin_entry()
        else:
            self.x,self.y=420.,self.spawn_y+self.spawn_offset
            self.release()

    def set_obstacles(self, objects):
        tracks = []
        for obj in objects:
            try:
                if obj.get("eligible") is False:
                    continue
                corners = [(float(x)*W, float(y)*H) for x,y in obj["corners"]]
                if len(corners)!=4 or not all(math.isfinite(v) for p in corners for v in p):
                    continue
                # Use the long rectangle edge, ordered left-to-right.
                edges = sorted(((math.dist(corners[i],corners[(i+1)%4]), corners[i], corners[(i+1)%4])
                                for i in range(4)), key=lambda a:a[0], reverse=True)
                _, a, b = min(edges[:2], key=lambda edge:(edge[1][1]+edge[2][1])/2)
                if a[0]>b[0]:
                    a,b=b,a
                if math.dist(a,b)>35:
                    tracks.append((str(obj["id"]),a,b))
            except (KeyError,TypeError,ValueError,OverflowError):
                continue
        self.track = next((p for p in tracks if p[0]==self.carry_id),None) if self.carry_id else (tracks[0] if tracks else None)

    def platform(self):
        if not self.demo:
            return self.track
        x=420+700*(.5-.5*math.cos(self.elapsed*.3))
        return ("demo",(x-100,400),(x+100,400))

    def release(self, vx=0., vy=0.):
        self.state="falling"
        self.carry_id=None
        self.previous_track=None
        self.vx=vx
        self.vy=vy

    def step(self,dt):
        if self.finished:
            return
        self.elapsed += dt
        self.invulnerable=max(0.,self.invulnerable-dt)
        self.pickup_cooldown=max(0.,self.pickup_cooldown-dt)
        if self.state=="entering":
            self.entry_time += dt
            end = self.settings.light_path_end*W
            t = min(1., self.entry_time/2.0)
            self.x = -100.+(end+100.)*t
            self.y = self.ledge_top(self.x)-RADIUS-65*abs(math.sin(t*math.pi*3))
            if t >= 1.:
                self.state = "crossing"
                self.entry_time = 0.
            return
        if self.state=="crossing":
            self.entry_time += dt
            t = min(1.,self.entry_time/.55)
            self.x = self.settings.light_path_end*W+190*t
            self.y = self.ledge_top(self.x)-RADIUS+(self.ledge.get("thickness",0.)*H+175)*t
            if t >= 1.:
                self.release(70.,80.)
            return
        if self.state=="delivered":
            self.wait-=dt
            if self.wait<=0:
                if self.score>=self.settings.target_hits:
                    self.finished=True
                else:
                    self.respawn()
            return
        track=self.platform()
        if self.state=="riding":
            if track is None or track[0]!=self.carry_id:
                self.release(0,30)
                return
            _,a,b=track
            dx,dy=b[0]-a[0],b[1]-a[1]
            length=math.hypot(dx,dy)
            speed=0.
            cx,cy=(a[0]+b[0])/2,(a[1]+b[1])/2
            if self.previous_track:
                speed=(cx-self.previous_track[0])/max(self.elapsed-self.last_motion_at,.001)
            # Update speed only when a new position arrives; no repeated velocity impulses.
            if self.previous_track is None or math.dist((cx,cy),self.previous_track)>1:
                self.previous_track=(cx,cy)
                self.last_motion_at=self.elapsed
            self.slide += (dy/max(length,1)*190 - max(-350,min(350,speed))*.35)*dt
            self.slide *= math.exp(-1.7*dt)
            self.x=cx+self.slide*dx/length
            self.y=cy+self.slide*dy/length-RADIUS
            if abs(self.slide)>max(10,length/2-RADIUS*.55):
                self.release(self.slide*2,35)
            elif math.dist((self.x,self.y),self.home)<105:
                self.score+=1
                self.state="delivered"
                self.carry_id=None
                self.wait=1.5
            elif self.invulnerable==0 and self.elapsed>6 and math.dist((self.x,self.y),self.hazard())<43:
                direction = 1 if self.x >= self.hazard()[0] else -1
                self.release(direction * 150, -120)
                self.pickup_cooldown = .45
                self.invulnerable=2.
        else:
            previous_y=self.y
            self.vy=min(300.,self.vy+420*dt)
            self.x+=self.vx*dt
            self.y+=self.vy*dt
            self.vx*=math.exp(-.6*dt)
            if track and self.pickup_cooldown <= 0:
                _,a,b=track
                dx=b[0]-a[0]
                t=(self.x-a[0])/dx if abs(dx)>1 else -1
                if 0<=t<=1:
                    top=a[1]+t*(b[1]-a[1])-RADIUS
                    if previous_y<=top+12 and self.y>=top and self.vy>=0:
                        self.state="riding"
                        self.carry_id=track[0]
                        self.slide=(t-.5)*math.dist(a,b)
                        self.vx=self.vy=0
                        self.previous_track=None
            if self.y>930:
                self.misses+=1
                self.respawn()

        if self.ledge["enabled"] and self.state not in ("delivered","entering","crossing"):
            bottom=(self.ledge["height"] + self.ledge.get("slope",0.)*(self.x/W-.5)
                    + self.ledge.get("thickness",0.))*H
            minimum=bottom+133.
            if self.y<minimum:
                self.y=minimum
                if self.state=="riding":
                    self.release(0,0)
                self.vy=max(0.,self.vy)

    def hazard(self):
        return (self.settings.light_hazard_x*W+400*math.sin(self.elapsed*.58), self.settings.light_hazard_y*H+95*math.sin(self.elapsed*.93))

    def snapshot(self):
        hx,hy=self.hazard()
        return {"light":{"x":self.x/W,"y":self.y/H,"state":self.state,
                         "slide":self.slide,"elapsed":self.elapsed,"home":[self.home[0]/W,self.home[1]/H],
                         "hazard":[hx/W,hy/H],"ledge":self.ledge,"spawn_y":self.spawn_y/H,
                         "crossing_progress": min(1., self.entry_time/.55) if self.state == "crossing" else 0., "path_end":self.settings.light_path_end,"brightness":self.settings.light_brightness,
                         "misses":self.misses},
                "score":self.score,"target":self.settings.target_hits,"balls":[],"goal":[.8,.77,45],
                "culled":self.misses,"spawned":self.score+1,"obstacles":int(self.track is not None),"hits_fx":0}
