"""Texturas de barro generadas por código (no son fotos).

Uso: python3 texturas.py NOMBRE CARPETA
NOMBRE: quincha, adobe, revoque, estufa, pintura, techo, muro, muro_m u oscuro.
La semilla es fija: el mismo código da siempre la misma imagen.
Para dejarlas listas para la página, usar armar.py.
"""
import numpy as np, os, sys
from scipy.ndimage import gaussian_filter as G
from PIL import Image, ImageDraw
np.seterr(over='ignore')  # exp() satura lejos de los bordes; el resultado se recorta igual
R=np.random.default_rng(7)
def hexc(h): h=h.lstrip('#'); return np.array([int(h[i:i+2],16) for i in (0,2,4)],float)
def noise(h,w,sy,sx=None):
    sx=sx or sy; n=G(R.standard_normal((h,w)).astype(np.float32),(sy,sx),mode='wrap'); return n/n.std()
def fbm(h,w,base,oct=4,ax=1.0):
    o=0;a=1
    for i in range(oct): o=o+a*noise(h,w,max(base/2**i,.6),max(base*ax/2**i,.6)); a*=.55
    return o/o.std()
def light(H,k=1.0,lx=-.55,ly=-.8):
    gy,gx=np.gradient(H); s=1+k*(-(gx*lx+gy*ly)); return np.clip(s,.35,1.75)
def save(img,name,q=80):
    Image.fromarray(np.clip(img,0,255).astype(np.uint8)).save(os.path.join(sys.argv[2],name+'.webp'),quality=q,method=5); print(name)
def pebbles(h,w,n,rmin,rmax,ypdf=None):
    m=Image.new('L',(w,h),0); d=ImageDraw.Draw(m)
    for _ in range(n):
        r=rmin+(rmax-rmin)*R.random()**3; x=R.random()*w; y=(ypdf() if ypdf else R.random())*h
        e=.6+.4*R.random(); d.ellipse((x-r,y-r*e,x+r,y+r*e),fill=int(120+135*R.random()))
    return np.asarray(m,float)/255
def wall(name,w,h,layers,q=78):
    # layers: (color, peso de altura) de arriba hacia abajo
    X=np.arange(w); Y=np.arange(h)[:,None]
    tot=sum(l[1] for l in layers); img=np.zeros((h,w,3)); H=np.zeros((h,w))
    b=[np.full(w,-60.)]; acc=0
    for c,wt in layers:
        acc+=wt; base=acc/tot*h
        wob=G(R.standard_normal(w),110,mode='wrap'); wob/=wob.std(); w2=G(R.standard_normal(w),14,mode='wrap'); w2/=w2.std()
        b.append(base+wob*9+w2*2.2)
    b[-1][:]=h+60
    coarse=noise(h,w,2.2); fine=noise(h,w,.7); blot=fbm(h,w,70,4,2.2); streak=noise(h,w,3,60)
    peb=pebbles(h,w,int(w*h/1500),1.5,9); peb2=G(peb,.8)
    for i,(c,wt) in enumerate(layers):
        top,bot=b[i],b[i+1]; t=np.clip((Y-top)/(bot-top),0,1); m=((Y>=top)&(Y<bot))
        col=hexc(c); v=1+.07*blot+.045*streak+.05*coarse*(0.5+t)+.035*fine
        v=v*(1.07-.24*t**2.2)                       # fino arriba, grueso y oscuro abajo
        edge=np.exp(-(bot-Y)/3.2)*.42+np.exp(-(Y-top)/2.2)*.10; v=v*(1-edge)
        L=col[None,None,:]*v[...,None]
        gm=(peb2>.35)&(R.random((h,w))<1.1); k=(np.clip(t*1.5-.35,0,1)*peb2)[...,None]
        L=L*(1-.38*k)+(col*.55+np.array([205,180,150])*.6)*.38*k
        img=np.where(m[...,None],L,img)
        H=np.where(m,peb2*2.2*np.clip(t*1.5-.2,0,1)+coarse*.32*(.4+t)-6*np.exp(-(bot-Y)/3)+blot*1.2,H)
    pits=(noise(h,w,2.6)>2.7).astype(float); H-=G(pits,1.1)*3
    img*=light(H,.34)[...,None]; save(img,name,q)
def straw(h,w,n,L=(14,46)):
    m=Image.new('L',(w,h),0); d=ImageDraw.Draw(m)
    for _ in range(n):
        x,y=R.random()*w,R.random()*h; a=R.random()*np.pi; l=R.uniform(*L)
        d.line((x,y,x+np.cos(a)*l,y+np.sin(a)*l*.7),fill=int(R.uniform(110,255)),width=int(R.choice([1,2,2,3])))
    return np.asarray(m,float)/255
def mud(h,w,c,blob=40,amt=1.):
    H=fbm(h,w,blob,5)*3*amt+noise(h,w,1.4)*.35; col=hexc(c)*(1+.07*fbm(h,w,90,3)+.04*noise(h,w,.7))[...,None]; return col,H
W,Hh=1800,700
def quincha():
    h,w=Hh,W; yy,xx=np.mgrid[0:h,0:w].astype(float)
    img=np.ones((h,w,3))*hexc('#2a1710'); H=np.zeros((h,w))-22
    for k in range(9):                                 # parantes
        x0=60+k*215+R.uniform(-14,14); r=19+R.uniform(-3,3); c=x0+6*np.sin(yy/120+k); d=(xx-c)/r; m=abs(d)<1
        z=np.sqrt(np.clip(1-d*d,0,1))*r; col=hexc('#8a5a34')*(1+.16*noise(h,w,28,1.3))[...,None]
        img=np.where(m[...,None],col*(.45+.6*z/r)[...,None],img); H=np.where(m,z-20,H)
    for k in range(15):                                # cañas tejidas
        y0=24+k*48+R.uniform(-5,5); r=14+R.uniform(-2,2); c=y0+5*np.sin(xx/170+k*1.7); d=(yy-c)/r; m=abs(d)<1
        z=np.sqrt(np.clip(1-d*d,0,1))*r; over=np.sin((xx-60)/215*np.pi+k*np.pi)*9
        nodes=1-.35*np.exp(-(((xx+k*97)%150-75)/3.5)**2); base=[hexc('#cfa262'),hexc('#b98a4c'),hexc('#d9b578')][k%3]
        col=base*((1+.09*noise(h,w,1.2,40))*nodes)[...,None]; z2=z+over-8; mm=m&(z2>H)
        img=np.where(mm[...,None],col*(.42+.66*z/r)[...,None],img); H=np.where(mm,z2,H)
    mc,mh=mud(h,w,'#a4532f',26,1.6); edge=(xx/w-.60)*5.2+fbm(h,w,60,4)*.62; cover=edge<0
    th=np.clip(-edge*3,0,1)**.5; st=straw(h,w,2600); mc=mc*(1-.45*st[...,None])+hexc('#e0b877')*.45*st[...,None]
    sh=G((edge<0).astype(float),12); img=np.where(cover[...,None],mc*(.55+.5*th)[...,None],img*(1-.55*np.clip(sh*1.6,0,1))[...,None])
    H=np.where(cover,mh*1.3+26*th+st*1.5,H*.5); save(img*light(G(H,.8),.13)[...,None],'quincha')
def adobe():
    h,w=Hh,W; img=np.ones((h,w,3)); mc,mh=mud(h,w,'#6b4430',20); img=mc*.8; H=mh-12
    bh,bw,g=122,268,17; st=straw(h,w,5200); n1=noise(h,w,1.1); f=fbm(h,w,16,3); warpx=fbm(h,w,22,3)*3; warpy=fbm(h,w,22,3)*3
    yy,xx=np.mgrid[0:h,0:w].astype(float); X=xx+warpx; Y=yy+warpy+20
    row=np.floor(Y/bh); XX=X+(row%2)*bw/2+row*13; cx=np.floor(XX/bw); u=XX-cx*bw; v=Y-row*bh
    d=np.minimum(np.minimum(u,bw-u),np.minimum(v,bh-v))-g/2; m=d>0
    cols=[hexc(c) for c in('#c98a55','#b87446','#d59c66','#a9663d','#c47f52')]; idx=((row*7+cx*13)%5).astype(int)
    base=np.stack(cols)[idx]*(1+.06*f+.05*n1)[...,None]; base=base*(1-.5*st[...,None])+hexc('#efcf94')*.5*st[...,None]
    img=np.where(m[...,None],base,img*.72); H=np.where(m,np.clip(d,0,11)*1.7+f*2+st*1.6+n1*.4,H); save(img*light(G(H,.8),.19)[...,None],'adobe')
def revoque():
    h,w=Hh,W; yy,xx=np.mgrid[0:h,0:w].astype(float); H=np.zeros((h,w)); tone=np.zeros((h,w))
    for k in range(70):
        cx,cy=R.uniform(-100,w+100),R.uniform(100,h+420); r=R.uniform(170,430); ww=R.uniform(46,105); a0=R.uniform(-2.6,-1.2); sp=R.uniform(.5,1.1)
        rr=np.hypot(xx-cx,yy-cy); an=np.arctan2(yy-cy,xx-cx); m=(abs(rr-r)<ww)&(abs(an-a0)<sp); e=(rr-r)/ww
        rid=2.2*np.exp(-((e-.97)/.035)**2)+.35*np.sin(rr*.55+k)*.5; fade=np.clip((sp-abs(an-a0))*5,0,1); H=np.where(m,H*(1-fade)+fade*(rid+e*1.6),H); tone=np.where(m,tone*(1-fade)+fade*R.uniform(-1,1),tone)
    col=hexc('#dba56f')*(1+.045*tone+.04*fbm(h,w,60,4)+.03*noise(h,w,.8))[...,None]; st=straw(h,w,500,(8,22))[...,None]*.35; col=col*(1-st)+hexc('#f6dfb0')*st
    save(col*light(G(H,.9)*3+noise(h,w,1.2)*.35,.3)[...,None],'revoque')
def estufa():
    h,w=Hh,W; yy,xx=np.mgrid[0:h,0:w].astype(float); mc,mh=mud(h,w,'#8e4a30',34,1.5); st=straw(h,w,900)[...,None]*.25; mc=mc*(1-st)+hexc('#d9a86c')*st
    cx,cy,rx,ry=1290,470,265,300; q=np.hypot((xx-cx)/rx,np.minimum(yy-cy,0)/ry+np.maximum(yy-cy,0)*0); ins=(q<1)&(yy<640); d=(1-q)*rx
    H=mh+18*np.exp(-((q-1.12)/.10)**2); img=mc*light(H,.2)[...,None]
    glow=np.exp(-np.hypot((xx-cx)/520,(yy-560)/420)**2*1.6); img=img*(.42+.35*glow)[...,None]+glow[...,None]*np.array([150,58,12])*.75
    fl=np.zeros((h,w)); base=640
    for k in range(26):
        fx=cx+R.normal(0,95); hh=R.uniform(120,330)*np.exp(-((fx-cx)/190)**2); t=np.clip((base-yy)/hh,0,1); ctr=fx+R.uniform(10,26)*np.sin((base-yy)/R.uniform(28,50)+k)*t; wd=R.uniform(20,40)*np.sqrt(np.clip(1-t,0,1))*(.35+t**.35)+.1
        fl+=np.exp(-((xx-ctr)/wd)**2)*(t<1)*(yy<base)*(1-t*.75)
    fl=G(fl,2.2); f=np.clip(fl/2.1,0,1.6)
    fire=np.stack([np.clip(28+f*330,0,255),np.clip(10+f**1.5*190,0,250),np.clip(5+f**3*70,0,190)],-1); soot=np.clip(d/60,0,1)[...,None]
    inside=fire*(.35+.65*soot)+hexc('#3a1408')*(1-soot); img=np.where(ins[...,None],inside,img)
    for x1,y1,x2,y2,r in((1090,632,1480,600,25),(1110,596,1470,634,23),(1180,570,1400,585,18)):
        t=np.clip(((xx-x1)*(x2-x1)+(yy-y1)*(y2-y1))/((x2-x1)**2+(y2-y1)**2),0,1); dd=np.hypot(xx-x1-t*(x2-x1),yy-y1-t*(y2-y1))/r; m=(dd<1)&ins
        ember=np.clip(noise(h,w,5,9)*.6+.25,0,1)[...,None]; img=np.where(m[...,None],(hexc('#24100a')*(1.2-dd*.5)[...,None]*(1-ember)+ember*np.array([255,104,22])),img)
    save(img,'estufa')
def pintura():
    h,w=Hh,W; yy,xx=np.mgrid[0:h,0:w].astype(float); mc,mh=mud(h,w,'#ead6b4',50,.5); img=mc; H=mh
    cs=['#bd4a70','#cf5b46','#dc8440','#d9a84a','#7f9a68','#4a8c84']; n=len(cs); y0=-10; bh=(h+40)/n
    for i,c in enumerate(cs):
        cy=y0+bh*(i+.5); prof=G(R.standard_normal(w),40); prof/=prof.std(); br=noise(h,w,1.6,150); e=abs(yy-cy-prof*7)/(bh*.56)
        endL=R.uniform(-60,160); endR=w-R.uniform(-60,260); taper=np.clip((xx-endL+br*46)/60,0,1)*np.clip((endR-xx+br*70)/110,0,1)
        a=np.clip((1.02-e+br*.075)*11,0,1)*taper*np.clip(1.15+br*.22,0,1); col=hexc(c)*(1+.085*br+.03*noise(h,w,.8))[...,None]
        img=img*(1-a[...,None])+col*a[...,None]; H=H+a*(br*1.4+2)
    save(img*light(H,.2)[...,None],'pintura')
def techo():
    s=1; h,w=Hh,W; yy=np.arange(h)[:,None]/h; sky=hexc('#f4c98a')*(1-yy)[...,None]+hexc('#f0a063')*yy[...,None]; img=np.broadcast_to(sky,(h,w,3)).copy()
    im=Image.fromarray(np.clip(img,0,255).astype(np.uint8)).resize((w*2,h*2)); d=ImageDraw.Draw(im); W2,H2=w*2,h*2
    greens=['#5f7f3a','#4c6e34','#7d9a45','#3b5a2e','#a3b257','#2f4a28']
    line=lambda x:H2*.50+60*np.sin(x/900+.6)-30*np.sin(x/370)
    for lay in range(11):
        off=lay*95-10
        for _ in range(1500):
            x=R.random()*W2; y=line(x)+off+R.uniform(-10,50); l=R.uniform(90,300)*(1-.03*lay); lean=R.normal(26,48); wd=R.uniform(3,8); c=hexc(greens[(int(R.integers(0,3))+lay)%6])*(.98-.05*lay+R.uniform(-.1,.12))
            pts=[(x+lean*t**2,y-l*t) for t in np.linspace(0,1,7)]; ws=[wd*(1-t)+.5 for t in np.linspace(0,1,7)]
            d.polygon([(p[0]-q,p[1]) for p,q in zip(pts,ws)]+[(p[0]+q,p[1]) for p,q in list(zip(pts,ws))[::-1]],fill=tuple(int(np.clip(v,0,255)) for v in c))
        for _ in range(26):
            x=R.random()*W2; y=line(x)+off-R.uniform(110,270); c=hexc(['#d9487d','#e9b13f','#f6ead2','#e8604c'][int(R.integers(0,4))])*(1-.04*lay); r=R.uniform(8,17); d.line((x,y,x-14,y+240),fill=(70,96,46),width=4)
            for a in np.linspace(0,2*np.pi,7)[:-1]: d.ellipse((x+np.cos(a)*r-r*.62,y+np.sin(a)*r-r*.62,x+np.cos(a)*r+r*.62,y+np.sin(a)*r+r*.62),fill=tuple(int(v) for v in c))
            d.ellipse((x-r*.5,y-r*.5,x+r*.5,y+r*.5),fill=(120,70,30))
    a=np.asarray(im.resize((w,h),Image.LANCZOS),float); a*=(1+.03*noise(h,w,.8))[...,None]; save(a,'techo')
J={'quincha':quincha,'adobe':adobe,'revoque':revoque,'estufa':estufa,'pintura':pintura,'techo':techo,
'muro':lambda:wall('muro',2200,1500,[('#4a2a1e',4.4),('#56301f',2.4),('#4d2a1d',2.0),('#6a3a26',1.1),('#b8486a',.62),('#dd6650',.8),('#8a4a30',.35),('#e58d45',.85),('#e6b155',.55),('#b87a4a',.4),('#578d82',.75),('#3c6b62',.4),('#5a3222',1.0)]),
'muro_m':lambda:wall('muro_m',1000,1800,[('#4a2a1e',5),('#56301f',3),('#4d2a1d',3),('#6a3a26',1.2),('#b8486a',.6),('#dd6650',.75),('#8a4a30',.3),('#e58d45',.8),('#e6b155',.5),('#b87a4a',.35),('#578d82',.7),('#3c6b62',.35),('#5a3222',.9)]),
'oscuro':lambda:wall('oscuro',1600,1000,[('#4a2a1e',3),('#52301f',2),('#472819',3),('#50301f',2.4)],70)}
J[sys.argv[1]]()
