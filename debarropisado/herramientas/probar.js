/* Prueba la página: diseño en 5 tamaños, precios por fecha, botones de pago y formulario.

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
// Si cambian los precios o las fechas en ETAPAS (index.html), cambiarlos también acá.
const ETAPAS = [
  { n: 'enero', fechas: ['2027-01-02T12:00:00-03:00', '2027-01-31T23:59:00-03:00'], sufijo: '_Enero', precios: { general: '$70.000', acampe: '$90.000', menor: '$45.000' }, doble: '$180.000' },
  { n: 'febrero', fechas: ['2027-02-01T00:01:00-03:00', '2027-02-28T23:59:00-03:00'], sufijo: '', precios: { general: '$80.000', acampe: '$100.000', menor: '$50.000' }, doble: '$200.000' },
  { n: 'marzo', fechas: ['2027-03-01T00:01:00-03:00'], sufijo: '_Marzo', precios: { general: '$90.000', acampe: '$110.000', menor: '$55.000' }, doble: '$220.000' },
];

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

function planilla(sufijos) {
  const filas = [['Alias', 'alias.prueba'], ['Titular', 'Prueba'], ['WhatsApp', '5491100000000']];
  sufijos.forEach(function (s) { Object.values(CLAVES).forEach(function (k) { filas.push([k + s, 'https://mpago.la/' + k + s]); }); });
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
  if (op.fecha) await p.clock.setFixedTime(new Date(op.fecha));
  await p.goto(url, { waitUntil: 'load' });
  await p.waitForFunction(function () { return !document.getElementById('copiar').hidden; }, null, { timeout: 10000 }).catch(function () { errores.push('no cargó la planilla'); });
  await p.evaluate(function () { return document.fonts.ready; });
  return { c: c, p: p, posts: posts, errores: errores };
}

async function tocar(x, tipo) {
  const espera = x.c.waitForEvent('page', { timeout: 1500 }).catch(function () { return null; });
  await x.p.click('.elegir[data-tipo=' + tipo + ']');
  const nueva = await espera;
  if (!nueva) return 'formulario';
  await nueva.waitForURL(/^https/).catch(function () {});
  const u = nueva.url(); await nueva.close(); return u;
}

async function diseno(b, url, capturas, [n, ancho, alto]) {
  const x = await abrir(b, url, { ancho: ancho, alto: alto, planilla: planilla(['']) });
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

async function etapa(b, url, e, fecha) {
  const x = await abrir(b, url, { fecha: fecha, planilla: planilla(['', '_Enero', '_Marzo']) }), mal = [];
  for (const t of Object.keys(CLAVES)) {
    const precio = await x.p.textContent('[data-precio=' + t + ']');
    if (precio !== e.precios[t]) mal.push(t + ' muestra ' + precio);
    const destino = await tocar(x, t);
    if (destino !== 'https://mpago.la/' + CLAVES[t] + e.sufijo) mal.push(t + ' abre ' + destino);
  }
  if (await x.p.isVisible('#soloTransferencia')) mal.push('aparece el aviso de solo transferencia');
  const datos = { nombre: 'Ana', apellido: 'Prueba', email: 'ana@example.com', telefono: '1100000000', cantidad: '2' };
  for (const k of Object.keys(datos)) await x.p.fill('#r_' + k, datos[k]);
  await x.p.selectOption('#r_tipo', 'acampe');
  const espera = x.c.waitForEvent('page', { timeout: 3000 }).catch(function () { return null; });
  await x.p.click('#formReserva .btn');
  const wa = await espera;
  if (wa) await wa.waitForURL(/wa\.me/).catch(function () {});
  const mensaje = wa ? decodeURIComponent(wa.url()) : '';
  if (!mensaje.includes('Monto a transferir: ' + e.doble)) mal.push('WhatsApp no dice ' + e.doble);
  const post = JSON.parse(x.posts[0] || '{}');
  if (x.posts.length !== 1 || post.tipo !== 'Con acampe (' + e.precios.acampe + ')' || post.cantidad !== '2') mal.push('la reserva se manda mal: ' + x.posts);
  mal.push(...x.errores);
  ver(!mal.length, e.n + ' (' + fecha.slice(0, 16) + '): precios, links y formulario' + (mal.length ? ': ' + mal.join(', ') : ''));
  await x.c.close();
}

// Sin los links propios de la etapa nadie tiene que pagar un monto distinto sin saberlo.
async function sinLinks(b, url) {
  const [x, y] = await Promise.all([ETAPAS[0], ETAPAS[2]].map(function (e) { return abrir(b, url, { fecha: e.fechas[0], planilla: planilla(['']) }); }));
  ver(await x.p.isVisible('#soloTransferencia') && (await x.p.textContent('.elegir[data-tipo=general]')) === 'Mercado Pago: $80.000' && (await x.p.textContent('.otra[data-tipo=general]')) === 'Transferencia: $70.000',
    'enero sin links propios: avisa y cada botón dice cuánto cobra');
  ver(await tocar(y, 'general') === 'formulario', 'marzo sin links propios: manda al formulario');
  await Promise.all([x.c.close(), y.c.close()]);
}

async function planillaReal(b, url) {
  const x = await abrir(b, url, {}), lista = [];
  for (const t of Object.keys(CLAVES)) lista.push('  ' + (await x.p.textContent('.elegir[data-tipo=' + t + ']')) + ' -> ' + await tocar(x, t));
  ver(!x.errores.length, 'planilla real' + (x.errores.length ? ': ' + x.errores.join(', ') : '') + '. Botones de hoy:\n' + lista.join('\n'));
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
    await Promise.all(ETAPAS.flatMap(function (e) { return e.fechas.map(function (f) { return etapa(b, url, e, f); }); }));
    await Promise.all([sinLinks(b, url), planillaReal(b, url)]);
  } catch (e) { ver(false, e.message); }
  await b.close();
  if (servidor) servidor.close();
  console.log(fallas ? fallas + ' con fallas' : 'Todo bien');
  process.exit(fallas ? 1 : 0);
})();
