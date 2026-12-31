"""Vectoriza el título del flyer (Festival / DeBarro Pisado / En Las Tierras de Avalon).

Uso: python3 titulo.py CARPETA
Las coordenadas son recortes de flyer-titulo.jpg, el primer flyer: si cambia, hay que
volver a medirlas.
"""
import os, sys
import numpy as np, potrace
from PIL import Image
im=Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'flyer-titulo.jpg')).convert('RGB')
DEGRADE='<defs><linearGradient id="g"><stop offset="0" stop-color="#e0559b"/><stop offset=".3" stop-color="#ee6f6c"/><stop offset=".62" stop-color="#f0a04b"/><stop offset=".8" stop-color="#c9b25a"/><stop offset="1" stop-color="#4fa79c"/></linearGradient></defs>'
def trace(box,name,color,defs='',scale=3,thr=105):
    c=im.crop(box); c=c.resize((c.width*scale,c.height*scale),Image.LANCZOS)
    a=np.asarray(c).astype(float).max(axis=2)
    bm=potrace.Bitmap(a<=thr)
    pl=bm.trace(turdsize=26,alphamax=1.0,opttolerance=0.5)
    p=[]
    f=lambda q:f"{q.x/scale:.1f} {q.y/scale:.1f}"
    for cu in pl:
        p.append("M"+f(cu.start_point))
        for s in cu.segments:
            p.append(("L"+f(s.c)+"L"+f(s.end_point)) if s.is_corner else ("C"+f(s.c1)+" "+f(s.c2)+" "+f(s.end_point)))
        p.append("Z")
    d="".join(p); w,h=box[2]-box[0],box[3]-box[1]
    open(os.path.join(sys.argv[1],name+'.svg'),'w').write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">{defs}<path fill-rule="evenodd" fill="{color}" d="{d}"/></svg>')
    print(name,w,h,len(d))
trace((150,318,1052,482),'festival','#f6eee2')
trace((150,506,1052,606),'debarro','#dcc094')
trace((160,640,1040,706),'avalon','url(#g)',DEGRADE)
