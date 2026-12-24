"""Genera todas las imágenes de la página y las compara con las publicadas.

Uso, desde esta carpeta:
  pip install -r requirements.txt
  python3 armar.py                    genera todo en una carpeta temporal y compara
  python3 armar.py noche estufa       solo esas
  python3 armar.py noche --escribir   además las copia a ../assets/img
"""
import os, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image

AQUI = os.path.dirname(os.path.abspath(__file__))
IMG = os.path.join(AQUI, '..', 'assets', 'img')
TECNICAS = ['quincha', 'adobe', 'revoque', 'estufa', 'pintura', 'techo']
# imagen final: (textura de origen, recorte, calidad)
FONDOS = {'capas': ('muro', (0, 840, 2200, 1500), 74), 'capas-m': ('muro_m', (0, 1130, 1000, 1800), 74), 'tierra': ('oscuro', None, 62)}
TODAS = TECNICAS + list(FONDOS) + ['noche', 'titulo']


def correr(script, *args):
    env = dict(os.environ, OMP_NUM_THREADS='1')
    subprocess.run([sys.executable, os.path.join(AQUI, script), *args], check=True, env=env, stdout=subprocess.DEVNULL)


def generar(nombre, crudo, final):
    if nombre == 'titulo':
        correr('titulo.py', final)
        return ['festival.svg', 'debarro.svg', 'avalon.svg']
    archivo = nombre + '.webp'
    destino = os.path.join(final, archivo)
    if nombre == 'noche':
        correr('noche.py', final)
    elif nombre in TECNICAS:
        correr('texturas.py', nombre, crudo)
        Image.open(os.path.join(crudo, archivo)).resize((1600, 622), Image.LANCZOS).save(destino, quality=68, method=6)
    else:
        origen, recorte, calidad = FONDOS[nombre]
        correr('texturas.py', origen, crudo)
        im = Image.open(os.path.join(crudo, origen + '.webp'))
        (im.crop(recorte) if recorte else im).save(destino, quality=calidad, method=6)
    return [archivo]


def comparar(nuevo, actual):
    if not os.path.exists(actual):
        return 'nueva'
    if open(nuevo, 'rb').read() == open(actual, 'rb').read():
        return 'idéntica a la publicada'
    if nuevo.endswith('.svg'):
        return 'distinta'
    a, b = Image.open(nuevo).convert('RGB'), Image.open(actual).convert('RGB')
    if a.size != b.size:
        return 'distinta (cambió el tamaño)'
    dif = np.abs(np.asarray(a, float) - np.asarray(b, float)).mean()
    return f'distinta (diferencia media {dif:.1f} de 255)'


if __name__ == '__main__':
    escribir = '--escribir' in sys.argv
    pedidas = [a for a in sys.argv[1:] if a != '--escribir'] or TODAS
    malas = [p for p in pedidas if p not in TODAS]
    if malas:
        sys.exit('No existe: ' + ', '.join(malas) + '. Opciones: ' + ', '.join(TODAS))
    base = tempfile.mkdtemp(prefix='festival_')
    crudo, final = os.path.join(base, 'crudo'), os.path.join(base, 'final')
    os.mkdir(crudo)
    os.mkdir(final)
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as ex:
        listas = list(ex.map(lambda n: generar(n, crudo, final), pedidas))
    for archivo in [a for l in listas for a in l]:
        print(f'{archivo:14}', comparar(os.path.join(final, archivo), os.path.join(IMG, archivo)))
        if escribir:
            shutil.copy(os.path.join(final, archivo), os.path.join(IMG, archivo))
    print('Copiadas a assets/img.' if escribir else 'Quedaron en ' + final)
