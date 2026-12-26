/* Prueba la página: diseño en 5 tamaños, precios, formulario y paso de pago.

   Uso:  node probar.js                                        la copia local
         node probar.js https://hayminga.org/debarropisado/    la publicada
         node probar.js local CARPETA                          además guarda capturas

   Necesita Playwright. Termina con código 1 si algo falla.
   Nunca escribe reservas ni abre pagos: script.google.com, Mercado Pago y WhatsApp
   se interceptan. Los precios se prueban con una planilla simulada; al final se
   listan los links que hay hoy en la planilla real, para revisarlos a ojo. */
const http = require('http'), fs = require('fs'), path = require('path');
const { chromium } = require('playwright');

const RAIZ = path.join(__dirname, '..');
const TIPOS = { '.html': 'text/html; charset=utf-8', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.jpg': 'image/jpeg' };
const TAMANOS = [['minimo', 320, 640], ['celular', 390, 844], ['tablet', 800, 1100], ['compu', 1440, 900], ['grande', 1920, 1000]];
const CLAVES = { general: 'LinkMP_General', acampe: 'LinkMP_ConAcampe', menor: 'LinkMP_Menor' };
// Si cambian los PRECIOS de index.html, cambiarlos también acá.
const PRECIOS = { general: '$80.000', acampe: '$100.000', menor: '$50.000' };
const DOBLES = { general: '$160.000', acampe: '$200.000', menor: '$100.000' };
const NOMBRES = { general: 'General', acampe: 'Con acampe', menor: 'Menor de 12' };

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

function planilla(conLinks) {
  const filas = [['Alias', 'alias.prueba'], ['Titular', 'Prueba'], ['WhatsApp', '5491100000000']];
  if (conLinks) Object.values(CLAVES).forEach(function (k) { filas.push([k, 'https://mpago.la/' + k]); });
  const rows = filas.map(function (f) { return { c: f.map(function (v) { return { v: v }; }) }; });
  return 'google.visualization.Query.setResponse(' + JSON.stringify({ table: { rows: rows } }) + ');';
}

async function abrir(navegador, url, op) {
  const c = await navegador.newContext({ viewport: { width: op.ancho || 390, height: op.alto || 844 }, deviceScaleFactor: 2 });
  const posts = [], errores = [];
  await c.route(/script\.google\.com/, function (r) { posts.push(r.request().postData()); r.fulfill({ body: 'ok' }); });
  await c.route(/mpago|mercadopago|wa\.me/, function (r) { r.fulfill({ body: 'x' }); });
  if (op.planilla) await c.route(/docs\.google\.com/, function (r) { r.fulfill({ body: op.planilla, headers: { 'Access-Control-Allow-Origin': '*' } }); });
  const p = await c.newPage();
  p.on('pageerror', function (e) { errores.push(e.message); });
  p.on('requestfailed', function (r) { errores.push('no cargó ' + r.url()); });
  p.on('response', function (r) { if (r.status() > 399) errores.push(r.status() + ' ' + r.url()); });
  await p.goto(url, { waitUntil: 'load' });
  await p.waitForFunction(function () { return document.querySelector('.waLink').href.includes('wa.me'); }, null, { timeout: 10000 }).catch(function () { errores.push('no cargó la planilla'); });
  await p.evaluate(function () { return document.fonts.ready; });
  return { c: c, p: p, posts: posts, errores: errores };
}

async function comprar(x, tipo, cantidad) {
  await x.p.click('.elegir[data-tipo=' + tipo + ']');
  const datos = { nombre: 'Ana', apellido: 'Prueba', email: 'ana@example.com', telefono: '1100000000', cantidad: String(cantidad) };
  for (const k of Object.keys(datos)) await x.p.fill('#r_' + k, datos[k]);
  await x.p.click('#formReserva .btn');
  await x.p.waitForSelector('#pago', { state: 'visible' });
}

async function diseno(b, url, capturas, [n, ancho, alto]) {
  const x = await abrir(b, url, { ancho: ancho, alto: alto, planilla: planilla(true) });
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

async function compra(b, url, tipo, cantidad) {
  const x = await abrir(b, url, { planilla: planilla(true) }), mal = [];
  const total = (cantidad === 1 ? PRECIOS : DOBLES)[tipo];
  const precio = await x.p.textContent('[data-precio=' + tipo + ']');
  if (precio !== PRECIOS[tipo]) mal.push('muestra ' + precio);
  await comprar(x, tipo, cantidad);
  const post = JSON.parse(x.posts[0] || '{}');
  if (x.posts.length !== 1 || post.tipo !== NOMBRES[tipo] + ' (' + PRECIOS[tipo] + ')' || post.clave !== tipo || post.cantidad !== String(cantidad) || post.total !== total) mal.push('los datos se mandan mal: ' + x.posts);
  const mp = await x.p.getAttribute('#irMP', 'href');
  if (mp !== 'https://mpago.la/' + CLAVES[tipo] || !await x.p.isVisible('#irMP')) mal.push('Mercado Pago abre ' + mp);
  if (await x.p.isVisible('#avisoCantidad') !== cantidad > 1) mal.push('aviso de cantidad mal');
  if (!(await x.p.textContent('#tituloAlias')).includes(total)) mal.push('la transferencia no dice ' + total);
  const wa = decodeURIComponent(await x.p.getAttribute('#mandarComprobante', 'href'));
  if (!wa.startsWith('https://wa.me/5491100000000?text=Hola, soy Ana Prueba.') || !wa.includes('total ' + total)) mal.push('WhatsApp: ' + wa);
  await x.p.click('#otraEntrada');
  if (!await x.p.isVisible('#formReserva') || await x.p.isVisible('#pago') || await x.p.inputValue('#r_nombre') !== 'Ana') mal.push('no deja sumar otra entrada');
  mal.push(...x.errores);
  ver(!mal.length, 'compra ' + tipo + ' x' + cantidad + (mal.length ? ': ' + mal.join(', ') : ''));
  await x.c.close();
}

async function sinLinks(b, url) {
  const x = await abrir(b, url, { planilla: planilla(false) });
  await comprar(x, 'general', 1);
  ver(!await x.p.isVisible('#irMP') && await x.p.isVisible('#copiar'), 'sin link de Mercado Pago: ofrece solo la transferencia');
  await x.c.close();
}

async function planillaReal(b, url, capturas) {
  const x = await abrir(b, url, {}), lista = [];
  for (const t of Object.keys(CLAVES)) {
    await comprar(x, t, t === 'acampe' ? 2 : 1);
    lista.push('  ' + t + ' ' + PRECIOS[t] + ' -> ' + await x.p.getAttribute('#irMP', 'href'));
    if (capturas && t === 'acampe') { await x.p.waitForTimeout(1200); await x.p.locator('#reserva').screenshot({ path: path.join(capturas, 'pago.png') }); }
  }
  ver(!x.errores.length, 'planilla real' + (x.errores.length ? ': ' + x.errores.join(', ') : '') + '. Links de hoy:\n' + lista.join('\n'));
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
    await Promise.all(Object.keys(CLAVES).flatMap(function (t) { return [compra(b, url, t, 1), compra(b, url, t, 2)]; }));
    await Promise.all([sinLinks(b, url), planillaReal(b, url, capturas)]);
  } catch (e) { ver(false, e.message); }
  await b.close();
  if (servidor) servidor.close();
  console.log(fallas ? fallas + ' con fallas' : 'Todo bien');
  process.exit(fallas ? 1 : 0);
})();
