/* Prueba la página: diseño en 5 tamaños, precios, formulario y paso de pago.

   Uso:  node probar.js                                        la copia local
         node probar.js https://hayminga.org/debarropisado/    la publicada
         node probar.js local CARPETA                          además guarda capturas

   Necesita Playwright. Termina con código 1 si algo falla.
   Nunca escribe reservas ni abre pagos: script.google.com, Mercado Pago y WhatsApp
   se interceptan. */
const http = require('http'), fs = require('fs'), path = require('path');
const { chromium } = require('playwright');

const RAIZ = path.join(__dirname, '..');
const TIPOS = { '.html': 'text/html; charset=utf-8', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.jpg': 'image/jpeg' };
const TAMANOS = [['minimo', 320, 640], ['celular', 390, 844], ['tablet', 800, 1100], ['compu', 1440, 900], ['grande', 1920, 1000]];
const TIPOS_ENTRADA = ['general', 'acampe', 'menor'];
const WHATSAPP = '5491135812983';
// Si cambian CONFIG o PRECIOS en index.html, cambiarlos también acá.
const PRECIOS = { general: '$80.000', acampe: '$100.000', menor: '$50.000' };
const DOBLES = { general: '$160.000', acampe: '$200.000', menor: '$100.000' };
const NOMBRES = { general: 'General', acampe: 'Extendida con acampe', menor: 'Menor de 12' };

let fallas = 0;
function ver(ok, texto) { if (!ok) fallas++; console.log((ok ? 'bien   ' : 'FALLA  ') + texto); }

function servir() {
  return new Promise(function (listo) {
    const s = http.createServer(function (q, r) {
      let ruta = decodeURIComponent(q.url.split('?')[0]);
      if (ruta.endsWith('/')) ruta += 'index.html';
      const archivo = path.join(RAIZ, ruta);
      if (!archivo.startsWith(RAIZ) || !fs.existsSync(archivo)) { r.writeHead(404); return r.end(); }
      r.writeHead(200, { 'Content-Type': TIPOS[path.extname(archivo)] || 'application/octet-stream' });
      fs.createReadStream(archivo).pipe(r);
    }).listen(0, '127.0.0.1', function () { listo([s, 'http://127.0.0.1:' + s.address().port + '/']); });
  });
}

async function abrir(navegador, url, op) {
  const c = await navegador.newContext({ viewport: { width: op.ancho || 390, height: op.alto || 844 }, deviceScaleFactor: 2 });
  const posts = [], avisos = [], errores = [];
  await c.route(/script\.google\.com/, function (r) { if (r.request().method() === 'POST') posts.push(r.request().postData()); else avisos.push(r.request().url().split('?')[1]); r.fulfill({ body: 'ok' }); });
  await c.route(/mpago|mercadopago|wa\.me/, function (r) { r.fulfill({ body: 'x' }); });
  await c.route(/docs\.google\.com/, function (r) { errores.push('lee la planilla'); r.abort(); });
  const p = await c.newPage();
  p.on('pageerror', function (e) { errores.push(e.message); });
  p.on('requestfailed', function (r) { errores.push('no cargó ' + r.url()); });
  p.on('response', function (r) { if (r.status() > 399) errores.push(r.status() + ' ' + r.url()); });
  await p.goto(url, { waitUntil: 'load' });
  await p.evaluate(function () { return document.fonts.ready; });
  return { c: c, p: p, posts: posts, avisos: avisos, errores: errores };
}

async function comprar(x, tipo, cantidad) {
  await x.p.click('.elegir[data-tipo=' + tipo + ']');
  const datos = { nombre: 'Ana', apellido: 'Prueba', email: 'ana@example.com', telefono: '1100000000', cantidad: String(cantidad) };
  for (const k of Object.keys(datos)) await x.p.fill('#r_' + k, datos[k]);
  await x.p.click('#formReserva .btn');
  await x.p.waitForSelector('#pago', { state: 'visible' });
}

async function diseno(b, url, capturas, [n, ancho, alto]) {
  const x = await abrir(b, url, { ancho: ancho, alto: alto });
  await x.p.evaluate(async function () {
    document.querySelectorAll('img').forEach(function (i) { i.loading = 'eager'; });
    await Promise.all([...document.images].map(function (i) { return i.decode().catch(function () {}); }));
  });
  const m = await x.p.evaluate(function () {
    return { sobra: document.documentElement.scrollWidth - innerWidth,
      rotas: [...document.querySelectorAll('a[href^="#"]')].filter(function (a) { return a.hash.length > 1 && !document.querySelector(a.hash); }).map(function (a) { return a.hash; }),
      sinImagen: [...document.images].filter(function (i) { return !i.naturalWidth; }).map(function (i) { return i.src; }) };
  });
  const problemas = x.errores.concat(m.rotas, m.sinImagen, m.sobra > 0 ? ['desborda ' + m.sobra + 'px'] : []);
  ver(!problemas.length, 'diseño ' + n + ' (' + ancho + 'px)' + (problemas.length ? ': ' + problemas.join(', ') : ''));
  if (capturas) {
    await x.p.waitForTimeout(1500);
    await x.p.screenshot({ path: path.join(capturas, n + '_portada.png') });
    await x.p.addStyleTag({ content: '.barra,.fija{display:none!important}' });
    await x.p.screenshot({ path: path.join(capturas, n + '_completa.png'), fullPage: true });
  }
  await x.c.close();
}

async function compra(b, url, capturas, tipo, cantidad) {
  const x = await abrir(b, url, {}), mal = [];
  const total = (cantidad === 1 ? PRECIOS : DOBLES)[tipo];
  const precio = await x.p.textContent('[data-precio=' + tipo + ']');
  if (precio !== PRECIOS[tipo]) mal.push('muestra ' + precio);
  await comprar(x, tipo, cantidad);
  if (capturas && tipo === 'acampe' && cantidad === 2) { await x.p.waitForTimeout(1200); await x.p.screenshot({ path: path.join(capturas, 'pago.png') }); }
  const post = JSON.parse(x.posts[0] || '{}');
  if (x.posts.length !== 1 || post.tipo !== NOMBRES[tipo] + ' (' + PRECIOS[tipo] + ')' || post.clave !== tipo || post.cantidad !== String(cantidad) || post.total !== total) mal.push('los datos se mandan mal: ' + x.posts);
  if (/mercado ?pago|mpago/i.test(await x.p.content())) mal.push('menciona Mercado Pago');
  if (!(await x.p.textContent('#tituloAlias')).includes(total)) mal.push('la transferencia no dice ' + total);
  const wa = decodeURIComponent(await x.p.getAttribute('#mandarComprobante', 'href'));
  if (!wa.startsWith('https://wa.me/' + WHATSAPP + '?text=Hola, soy Ana Prueba.') || !wa.includes('total ' + total)) mal.push('WhatsApp: ' + wa);
  const codigo = post.codigo || '';
  if (!/^DP-[A-Z2-9]{5}$/.test(codigo) || !wa.includes(codigo) || !(await x.p.textContent('#resumen')).includes(codigo)) mal.push('código de compra: ' + codigo);
  for (const id of ['#copiar', '#mandarComprobante']) { await x.p.click(id); await x.p.waitForTimeout(300); }
  const esperados = ['accion=pago&codigo=' + codigo + '&medio=transferencia', 'accion=comprobante&codigo=' + codigo];
  if (!/^(Alias copiado|Copialo a mano)/.test(await x.p.textContent('#copiar'))) mal.push('el botón de copiar no avisa');
  if (x.avisos.join() !== esperados.join()) mal.push('avisos: ' + x.avisos);
  await x.p.click('#otraEntrada');
  if (!await x.p.isVisible('#formReserva') || await x.p.isVisible('#pago') || await x.p.inputValue('#r_nombre') !== 'Ana') mal.push('no deja sumar otra entrada');
  mal.push(...x.errores);
  ver(!mal.length, 'compra ' + tipo + ' x' + cantidad + (mal.length ? ': ' + mal.join(', ') : ''));
  await x.c.close();
}

async function galeria(b, url, capturas) {
  const x = await abrir(b, url, {}), mal = [];
  await x.p.click('#fotos a');
  const src = function () { return x.p.getAttribute('#visor img', 'src'); };
  const primera = await src(), total = await x.p.locator('#fotos a').count();
  for (let i = 0; i < total; i++) {
    await x.p.waitForFunction(function () { const f = document.querySelector('#visor img'); return f.complete && f.naturalWidth; }, null, { timeout: 8000 }).catch(function () { mal.push('no carga una foto'); });
    if (capturas && !i) await x.p.screenshot({ path: path.join(capturas, 'visor.png') });
    await x.p.click('#fotoDespues');
  }
  if (await src() !== primera) mal.push('no da la vuelta');
  await x.p.click('#fotoCerrar');
  if (await x.p.isVisible('#visor')) mal.push('no cierra');
  mal.push(...x.errores);
  ver(!mal.length, 'galería, ' + total + ' fotos' + (mal.length ? ': ' + mal.join(', ') : ''));
  await x.c.close();
}

(async function () {
  const [, , destino, capturas] = process.argv;
  let servidor = null, url = destino;
  if (!destino || destino === 'local') [servidor, url] = await servir();
  if (capturas) fs.mkdirSync(capturas, { recursive: true });
  const b = await chromium.launch();
  try {
    await Promise.all(TAMANOS.map(function (t) { return diseno(b, url, capturas, t); }));
    await galeria(b, url, capturas);
    await Promise.all(TIPOS_ENTRADA.flatMap(function (t) { return [compra(b, url, capturas, t, 1), compra(b, url, capturas, t, 2)]; }));
  } catch (e) { ver(false, e.message); }
  await b.close();
  if (servidor) servidor.close();
  console.log(fallas ? fallas + ' con fallas' : 'Todo bien');
  process.exit(fallas ? 1 : 0);
})();
