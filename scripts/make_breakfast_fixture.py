"""Build seven independent silent, fictional input clips. No editing, branding or mastering."""
import argparse
import json
import math
import random
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
W, H = 1920, 1080
INK, DARK, RED, GOLD, MILK, OAT, TEAL = "#301c1a", "#55342b", "#cf4934", "#ffb74e", "#ffefd6", "#f5cb96", "#234942"


def oval(d, x, y, rx, ry, fill, **kwargs):
    d.ellipse((x-rx, y-ry, x+rx, y+ry), fill, **kwargs)


def bean(d, x, y, r, a):
    for side, color in [(-1, DARK), (1, INK)]:
        points = []
        for i in range(61):
            t = math.pi*i/60
            u = r*math.cos(t)
            v = r*(side*(.04+.64*math.sin(t))+.12*math.sin(2*t))
            points.append((x+u*math.cos(a)-v*math.sin(a), y+v*math.cos(a)+u*math.sin(a)))
        for i in reversed(range(61)):
            t = math.pi*i/60
            u, v = r*math.cos(t), r*(side*.04+.12*math.sin(2*t))
            points.append((x+u*math.cos(a)-v*math.sin(a), y+v*math.cos(a)+u*math.sin(a)))
        d.polygon(points, color)


def cup(d, x, y, r, foam):
    oval(d, x+r*.22, y+r*.32, r*1.34, r*1.18, INK)
    oval(d, x, y, r*1.32, r*1.32, OAT)
    oval(d, x, y, r*1.28, r*1.28, MILK)
    oval(d, x, y, r*1.15, r*1.15, OAT)
    d.rounded_rectangle((x+r*.82, y-r*.21, x+r*1.4, y+r*.21), r*.15, MILK)
    oval(d, x, y, r, r, MILK)
    oval(d, x, y, r*.91, r*.91, "#c57234")
    oval(d, x, y, r*.82, r*.82, DARK)
    for i in range(5):
        coords = []
        for j in range(101):
            t = j/100*math.tau
            u = .63*math.sin(t)**3
            v = -(13*math.cos(t)-5*math.cos(2*t)-2*math.cos(3*t)-math.cos(4*t))/26
            k = r*max(0,foam-i*.075)*(1-i*.16)
            coords.append((x+u*k, y+v*k-i*.034*r))
        d.polygon(coords, MILK if i%2==0 else "#c57234")


def pastry(d, x, y, r):
    oval(d, x+r*.18, y+r*.25, r*1.2, r*1.13, INK)
    oval(d, x, y, r*1.22, r*1.22, MILK)
    oval(d, x, y, r*1.11, r*1.11, OAT)
    for i in (-4,4,-3,3,-2,2,-1,1,0):
        a = .45*i
        cx, cy = x+.68*r*math.sin(a), y+r*(.28-.66*math.cos(a))
        for scale, color, off in [(1, DARK,.03),(.94, RED,0),(.81,"#f9992e",-.04),(.53,GOLD,-.09)]:
            pts = []
            for j in range(60):
                t = math.tau*j/60
                u = r*(.32-.042*abs(i))*scale*math.cos(t)
                v = r*((.47-.085*abs(i))*scale*math.sin(t)+off)
                pts.append((cx+u*math.cos(a)-v*math.sin(a),cy+u*math.sin(a)+v*math.cos(a)))
            d.polygon(pts,color)


def frame(index, t, grain):
    im = Image.new("RGB", (W,H), [GOLD, MILK, RED, OAT, TEAL, GOLD, RED][index])
    d = ImageDraw.Draw(im)
    shift = int(240*t)
    for x in range(-1500, W+1200, 600):
        d.polygon([(x+shift,0),(x+shift+90,0),(x+shift-610,H),(x+shift-700,H)], [OAT, OAT, "#bf412e", "#ecbe87", "#20423b", OAT, "#bd3e2c"][index])
    if index==0:
        # Falling bean becomes the hub of the clock.
        for j in range(13):
            bean(d, (j*577)%W, (j*337+900*t)%1400-170, 60+j*4, j+t*4)
        bean(d, 960, 250+540*t, 295-220*t, t*5)
    elif index==1:
        x,y=960,540
        for radius,color in [(505,INK),(465,RED),(430,MILK)]:
            oval(d,x,y,radius,radius,color)
        for j in range(60):
            a=math.tau*j/60
            d.line([(x+r*math.cos(a),y+r*math.sin(a)) for r in [354 if j%5==0 else 385,408]],INK,14 if j%5==0 else 5)
        for a,r,c,w in [(3.7+t*.42,230,INK,40),(t*5+2,340,INK,22),(t*16,380,RED,10)]:
            d.line((x,y,x+r*math.cos(a),y+r*math.sin(a)),c,w)
        bean(d,x,y,76,t*2)
    elif index==2:
        for j in range(41):
            y=(j*129+1370*t)%1400-160
            bean(d,960+math.sin(j*55)*(690-.35*y),y,42+j%8*10,j+3*t)
        d.polygon([(250,740),(1670,740),(1310,1080),(610,1080)],TEAL)
        d.rounded_rectangle((205,698,1715,779),40,MILK)
        for i in range(6):
            d.rectangle((740+i*80,820,768+i*80,1080),INK)
    elif index==3:
        # Follow the extraction downward as the cup fills.
        d.rounded_rectangle((366,-150,1554,160),90,INK)
        d.rectangle((695,144,1225,244),DARK)
        for x in [798,1122]:
            d.rectangle((x-51,230,x+51,298),INK)
            for k in range(22):
                y=285+(k*26+t*800)%565
                r=24+7*math.sin(k*.6+t*17)
                oval(d,x,y,r,41,DARK)
                oval(d,x-12,y,5,24,"#bb6938")
        oval(d,990,1000,562,69,INK)
        oval(d,1370,792,171,152,None,outline=MILK,width=49)
        d.rounded_rectangle((540,630,1380,1005),210,MILK)
        d.rectangle((540,630,1380,794),MILK)
        oval(d,960,630,420,86,OAT)
        oval(d,960,630,392,42+t*30,DARK)
        for x in [798,1122]:
            for j in range(12):
                a=(j*0.23+t*4)%1
                oval(d,x+math.sin(7*j)*a*173,630-460*a*(1-a),10,13,DARK)
    elif index==4:
        cup(d,960,540,505-135*t,min(1,max(.02,(t-.05)*1.27)))
        v=max(0,1-t*1.3)
        if v:
            d.line((960,540-180*t,1260,-50),MILK,int(95*v)+2)
    elif index==5:
        pastry(d,960+950*max(0,1-t*1.4)**3,530,475-140*t)
        for i in range(18):
            oval(d,960+math.cos(i*5)*(420+370*t),540+math.sin(i*5)*(420+160*t),9,13,MILK)
    else:
        k=(1-t)**.9
        pastry(d,1320+480*k*k,560,305-85*t)
        cup(d,610-390*k*k,560,275-75*t,1)
        for i in range(5):
            a=-1.56+(i-2)*.35
            r=387-75*t+32*math.sin(t*8+i)
            d.line([(630+math.cos(a)*q,555+math.sin(a)*q) for q in (r,r+62)],GOLD,14)
    if index == 3:
        # Move from the portafilter to the liquid surface.
        zoom = 1.10 + t*.28
        x, y = W/2, H*(.46+.13*t)
        im=im.crop((x-W/zoom/2,y-H/zoom/2,x+W/zoom/2,y+H/zoom/2)).resize((W,H), Image.Resampling.BILINEAR)
    return Image.blend(im,grain,.078)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("out",type=Path)
    dest=p.parse_args().out.resolve()
    dest.mkdir(parents=True,exist_ok=False)
    rng=random.Random(94)
    grain=Image.frombytes("L",(W,H),rng.randbytes(W*H)).convert("RGB")
    brief=json.loads((ROOT/"examples/coffee_shop.json").read_text())
    brief.update(duration=15, voiceover_mode="music_only", images=[], aspect_ratios=["16:9"],
                 logo=str(ROOT/"examples/media/coffee-logo.png"), clips=[],
                 headlines=["Running late?", "Oat latte + pastry · $7"],
                 clip_actions=["A tumbling bean falls onto the clock axis.", "The hands race around the bean.",
                               "A shower of beans disappears into the grinder.", "Espresso streams fill the ivory cup.",
                               "An oat milk heart opens on the surface.", "A croissant arrives on its plate.",
                               "Cup and plate slide together under the morning sun."])
    for index in range(7):
        path=dest/f"input-{index+1}.mp4"
        brief["clips"].append(path.name)
        with subprocess.Popen(["ffmpeg","-v","error","-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}",
                               "-r","24","-i","-","-an","-c:v","libx264","-threads","3","-preset","veryfast",
                               "-crf","16","-pix_fmt","yuv420p",str(path)],stdin=subprocess.PIPE) as proc:
            for i in range(72):
                proc.stdin.write(frame(index,i/71,grain).tobytes())
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError(path.name)
    (dest/"brief.json").write_text(json.dumps(brief,indent=2)+"\n")


if __name__=="__main__":
    main()
