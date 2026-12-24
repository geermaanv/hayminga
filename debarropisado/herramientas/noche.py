"""Ilustración de la noche: fogón, ronda, baile, carpas y guirnaldas de luces.

Uso: python3 noche.py CARPETA
Cada bloque comentado dibuja una capa, de atrás hacia adelante. Las personas
se agregan o mueven en las listas de persona() (sentadas) y parado() (de pie).
"""
import os, sys
import numpy as np
from scipy.ndimage import gaussian_filter as G
from PIL import Image, ImageDraw
R=np.random.default_rng(11)
W,H=2000,1000; FX,FY=1400,820
def hx(h): h=h.lstrip('#'); return np.array([int(h[i:i+2],16) for i in (0,2,4)],float)
def nz(h,w,s,sx=None): n=G(R.standard_normal((h,w)),(s,sx or s),mode='wrap'); return n/n.std()
yy,xx=np.mgrid[0:H,0:W].astype(float)
def lienzo(): return Image.new('L',(W*2,H*2),0)
def baja(m): return np.asarray(m.resize((W,H),Image.LANCZOS),float)/255
# cielo
st=[(0,'#170d2b'),(.3,'#2c1638'),(.5,'#5d2844'),(.63,'#a9484a'),(.72,'#e0834c')]
t=np.arange(H)/H; img=np.stack([np.interp(t,[a for a,_ in st],[hx(c)[k] for _,c in st]) for k in range(3)],-1)[:,None,:].repeat(W,1)
img*=(1+.05*nz(H,W,30,200))[...,None]
s=np.zeros((H,W))
for _ in range(420):
    x,y=int(R.random()*W),int(R.random()**1.5*H*.5); s[y,x]=R.uniform(.4,1)*(1-y/(H*.6))
img+=(G(s,.8)*620+G(s,2.4)*500)[...,None]*np.array([1,.94,.82])
# arboles
m=lienzo(); d=ImageDraw.Draw(m); hor=700
d.rectangle((0,hor*2-50,W*2,H*2),fill=255)
for x in range(-40,W+80,34):
    alto=30+55*abs(np.sin(x/310+1))+R.uniform(0,40)
    for _ in range(26):
        r=R.uniform(8,24); cx=x+R.normal(0,26); cy=hor+12-R.random()**.7*alto; d.ellipse((2*(cx-r),2*(cy-r),2*(cx+r),2*(cy+r)),fill=255)
a=baja(m)[...,None]; img=img*(1-a)+hx('#1c0f1d')*a
# suelo
g=np.clip((yy-718)/30,0,1)[...,None]; suelo=hx('#23120f')*(1+.16*nz(H,W,3,26)+.08*nz(H,W,1))[...,None]; img=img*(1-g)+suelo*g
# carpas
for cx,cy,w,h,c in((985,748,150,82,'#f0a04b'),(1130,738,105,60,'#e0559b'),(1835,752,165,90,'#4fa79c')):
    m=lienzo(); d=ImageDraw.Draw(m); p=[(cx-w/2,cy),(cx-w*.06,cy-h),(cx+w/2,cy)]; d.polygon([(2*x,2*y) for x,y in p],fill=255); a=baja(m)
    luz=np.exp(-(((xx-cx)/(w*.36))**2+((yy-cy)/(h*.8))**2)); col=hx(c)[None,None]*(.30+.85*luz)[...,None]
    m2=lienzo(); d=ImageDraw.Draw(m2); d.polygon([(2*x,2*y) for x,y in((cx-w*.06,cy-h),(cx-w*.17,cy),(cx+w*.10,cy))],fill=255); pu=baja(m2)[...,None]; col=col*(1-.45*pu)+np.array([255,214,140])*.45*pu
    img+= (G(a,26)*.35)[...,None]*hx(c)*.5; img=img*(1-a[...,None])+col*a[...,None]
# guirnaldas de luces
m=lienzo(); d=ImageDraw.Draw(m); foc=np.zeros((H,W));
def guirnalda(x0,y0,x1,y1,caida,n):
    ts=np.linspace(0,1,90); P=[(x0+(x1-x0)*q,y0+(y1-y0)*q+caida*4*q*(1-q)) for q in ts]; d.line([(2*x,2*y) for x,y in P],fill=255,width=4)
    for q in np.linspace(.04,.96,n):
        x=x0+(x1-x0)*q; y=y0+(y1-y0)*q+caida*4*q*(1-q)+9
        if 0<=x<W and 0<=y<H: B.append((x,y))
B=[]; guirnalda(880,330,1560,200,120,13); guirnalda(1560,200,2060,300,130,14); guirnalda(1560,200,2080,90,110,13); guirnalda(780,120,1560,200,90,14)
d.line((3120,396,3120,1500),fill=255,width=13)
a=baja(m)[...,None]; img=img*(1-a)+hx('#170b12')*a
for x,y in B: foc[int(y),int(x)]=1
def n1(q): return q/q.max()
nuc=np.clip(n1(G(foc,4))*1.9,0,1); img=img*(1-nuc[...,None])+np.array([255,226,160])*nuc[...,None]; img+=(n1(G(foc,17))*115)[...,None]*np.array([1,.62,.25])
# resplandor
def halo(sx,sy,k): return np.exp(-(((xx-FX)/sx)**2+((yy-FY)/sy)**2))*k
img+=halo(520,150,1)[...,None]*np.array([190,78,20])*np.clip((yy-712)/40,0,1)[...,None]; img+=halo(330,330,1)[...,None]*np.array([120,44,12])
# personas
def persona(d,x,base,e,tipo,inc=0):
    q=lambda *v:tuple(2*z for z in v); r=25*e; hy=base-150*e; hx_=x+inc*e
    d.polygon([q(x-54*e,base),q(x-57*e,base-46*e),q(x-49*e+inc*.5*e,base-92*e),q(x-30*e+inc*.7*e,base-114*e),q(x-11*e+inc*.8*e,base-121*e),q(x+11*e+inc*.8*e,base-121*e),q(x+30*e+inc*.7*e,base-114*e),q(x+49*e+inc*.5*e,base-92*e),q(x+57*e,base-46*e),q(x+54*e,base)],fill=255)
    d.ellipse(q(x-66*e,base-34*e,x+66*e,base+16*e),fill=255)
    d.rectangle(q(hx_-9*e,hy,hx_+9*e,base-108*e),fill=255); d.ellipse(q(hx_-r*.86,hy-r*1.08,hx_+r*.86,hy+r*1.08),fill=255)
    if tipo=='largo': d.ellipse(q(hx_-r*1.12,hy-r*1.2,hx_+r*1.12,hy+r*.9),fill=255); d.polygon([q(hx_-r*1.1,hy),q(hx_+r*1.1,hy),q(hx_+r*1.0,hy+r*2.5),q(hx_-r*1.0,hy+r*2.5)],fill=255)
    if tipo=='rodete': d.ellipse(q(hx_-r*.5,hy-r*1.95,hx_+r*.5,hy-r*.95),fill=255)
    if tipo=='sombrero': d.ellipse(q(hx_-r*1.95,hy-r*.75,hx_+r*1.95,hy-r*.2),fill=255); d.ellipse(q(hx_-r*.92,hy-r*1.5,hx_+r*.92,hy-r*.2),fill=255)
    if tipo=='rulos':
        for an in np.linspace(0,2*np.pi,13): d.ellipse(q(hx_+np.cos(an)*r*.85-r*.5,hy-r*.25+np.sin(an)*r*.85-r*.5,hx_+np.cos(an)*r*.85+r*.5,hy-r*.25+np.sin(an)*r*.85+r*.5),fill=255)
def parado(d,x,base,e,brazos,falda=False):
    q=lambda *v:tuple(2*z for z in v); r=20*e; L=lambda pts,w:(d.line([q(*p) for p in pts],fill=255,width=int(2*w*e),joint='curve'),[d.ellipse(q(p[0]-w*e/2,p[1]-w*e/2,p[0]+w*e/2,p[1]+w*e/2),fill=255) for p in pts])
    L([(x-11*e,base-92*e),(x-19*e,base-47*e),(x-13*e,base),(x-22*e,base+2*e)],21); L([(x+11*e,base-92*e),(x+30*e,base-56*e),(x+19*e,base-10*e),(x+30*e,base-8*e)],21)
    d.polygon([q(x-30*e,base-154*e),q(x+30*e,base-154*e),q(x+25*e,base-108*e),q(x+27*e,base-78*e),q(x-27*e,base-78*e),q(x-25*e,base-108*e)],fill=255)
    if falda: d.polygon([q(x-16*e,base-108*e),q(x+16*e,base-108*e),q(x+56*e,base-34*e),q(x-46*e,base-30*e)],fill=255)
    L([(x,base-150*e),(x,base-168*e)],15); d.ellipse(q(x-r*.85,base-180*e-r,x+r*.85,base-180*e+r),fill=255)
    if falda: d.polygon([q(x-r*.95,base-180*e),q(x+r*.95,base-180*e),q(x+r*1.9,base-136*e),q(x-r*.5,base-138*e)],fill=255)
    for lado,b in zip((-1,1),brazos): L([(x+lado*23*e,base-145*e)]+[(x+lado*p*e,base-v*e) for p,v in b],15)
def capa(m,cuerpo,k,delante):
    global img
    a=np.clip((G(baja(m),5 if delante else 2.6)-.5)*(3.5 if delante else 2.4)+.5,0,1); fy,fx=FY-70-yy,FX-xx; n=np.hypot(fx,fy)+1; gy,gx=np.gradient(G(a,2.6)); cara=np.clip(-(gx*fx+gy*fy)/n,0,None); cara=cara/cara.max()
    luz=np.exp(-(np.hypot(fx,fy*1.2)/430)**2); col=hx(cuerpo)+(cara*luz*k)[...,None]*np.array([255,150,60])
    if not delante: col=col+(luz*26)[...,None]*np.array([1,.5,.2])
    sombra=G(a,10); img=img*(1-.25*np.clip(sombra,0,1)[...,None]); img=img*(1-a[...,None])+col*a[...,None]
# atras: bailan y tocan
m=lienzo(); d=ImageDraw.Draw(m)
parado(d,1105,802,.80,[[(44,172),(38,212)],[(46,150),(66,182)]]); parado(d,1178,796,.76,[[(42,168),(54,206)],[(44,176),(34,214)]],True)
parado(d,1628,798,.78,[[(46,160),(62,196)],[(40,120),(46,92)]]); parado(d,1702,806,.82,[[(42,172),(30,214)],[(46,170),(60,208)]],True); parado(d,1262,790,.62,[[(40,172),(46,212)],[(40,172),(48,208)]])
capa(m,'#260e10',1.5,False)
# fuego
fl=np.zeros((H,W)); base=FY+6
for k in range(46):
    fx=FX+R.normal(0,40); hh=R.uniform(90,310)*np.exp(-((fx-FX)/78)**2); q=np.clip((base-yy)/hh,0,1); c=fx+R.uniform(6,20)*np.sin((base-yy)/R.uniform(24,46)+k)*q; wd=R.uniform(9,21)*np.sqrt(np.clip(1-q,0,1))*(.35+q**.35)+.1
    fl+=np.exp(-((xx-c)/wd)**2)*(q<1)*(yy<base)*(1-q*.72)
f=np.clip(G(fl,1.8)/2.3,0,1.7); fuego=np.stack([np.clip(f*340,0,255),np.clip(f**1.45*190,0,246),np.clip(f**3*75,0,185)],-1); al=np.clip(f*1.9,0,1)[...,None]; img=img*(1-al)+fuego*al
img+=(G(f,34)*95)[...,None]*np.array([1,.42,.12])
m=lienzo(); d=ImageDraw.Draw(m)
for x1,y1,x2,y2,w in((1310,842,1480,812,22),(1322,812,1494,844,22),(1352,852,1450,850,20)): d.line((2*x1,2*y1,2*x2,2*y2),fill=255,width=w*2); [d.ellipse((2*x-w,2*y-w,2*x+w,2*y+w),fill=255) for x,y in((x1,y1),(x2,y2))]
a=baja(m); br=np.clip(nz(H,W,3,6)*.5+.2,0,1)*np.exp(-((xx-FX)/70)**2); img=img*(1-a[...,None])+(hx('#1d0c08')+br[...,None]*np.array([250,95,20]))*a[...,None]
s=np.zeros((H,W))
for _ in range(120):
    al_=R.random()**1.3*560; x=FX+R.normal(0,28+al_*.22); y=FY-150-al_
    if 0<y<H and 0<=x<W: s[int(y),int(x)]=R.uniform(.4,1)*(1-al_/680)
img+=(G(s,1.3)*1500+G(s,4)*900)[...,None]*np.array([1,.56,.18])
# adelante: la ronda sentada, de espaldas
m=lienzo(); d=ImageDraw.Draw(m)
for a_ in((965,934,1.02,'sombrero',8),(1088,962,1.12,'largo',10),(1206,975,1.12,'',-6),(1296,985,.72,'rodete',4),(1535,980,1.14,'rulos',-6),(1652,966,1.10,'largo',-12),(1768,948,1.04,'',-6),(1868,926,.98,'sombrero',-8)): persona(d,*a_)
capa(m,'#150908',1.7,True)
img*=(1-.42*np.clip((yy-930)/90,0,1))[...,None]; img*=(1+.022*nz(H,W,.7))[...,None]
Image.fromarray(np.clip(img,0,255).astype(np.uint8)).save(os.path.join(sys.argv[1],'noche.webp'),quality=82,method=5)
