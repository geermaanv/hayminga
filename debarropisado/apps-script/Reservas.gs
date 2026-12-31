// Mirror del Apps Script que registra cada reserva del formulario de
// debarropisado/index.html en la pestaña "Reservas" de la hoja
// "Festival DeBarro Pisado - Parámetros" (id 1WPB7344tRYLT2XZ4VZ1Ow08n4ZtVfBrC3Sshfu9pNYU).
//
// Este archivo es un espejo: los cambios acá NO se aplican solos. Para que
// tomen efecto hay que pegarlos en el editor de Apps Script y volver a
// implementar (ver instrucciones al final de este comentario).
//
// Qué hace:
// - doPost: recibe el formulario, agrega una fila a "Reservas" y le manda a la
//   persona un email con el link de pago, el alias y el WhatsApp.
// - doGet: anota en esa fila cuándo tocó pagar y cuándo tocó mandar el comprobante.
// - onEdit: cuando alguien cambia el Estado a mano, anota la fecha de confirmación
//   o de cancelación. Google la ejecuta sola, no hay que instalar nada.
// No valida ni confirma pagos: eso lo hace Maxi cambiando el Estado a "Pagado".
//
// Las columnas de "Reservas" se buscan por su título: se pueden mover, pero no renombrar.
// El link, el alias y el WhatsApp del email se leen de la pestaña "Sheet1".

var CLAVES_MP = { general: 'LinkMP_General', acampe: 'LinkMP_ConAcampe', menor: 'LinkMP_Menor' };
var MEDIOS = { mp: 'Mercado Pago', transferencia: 'Transferencia' };
var CODIGO = /^DP-[A-Z2-9]{5}$/;

function doPost(e) {
  var datos = JSON.parse(e.postData.contents);
  var libro = SpreadsheetApp.getActiveSpreadsheet();
  var hoja = libro.getSheetByName('Reservas');
  if (!CODIGO.test(datos.codigo)) datos.codigo = '';
  var entrada = separarPrecio(datos.tipo);
  var cantidad = Math.max(1, Math.floor(Number(datos.cantidad)) || 1);
  var valores = {
    Fecha: new Date(),
    Nombre: texto(datos.nombre),
    Apellido: texto(datos.apellido),
    Email: texto(datos.email),
    Telefono: texto(datos.telefono),
    TipoEntrada: texto(entrada.tipo),
    Cantidad: cantidad,
    Estado: 'Pendiente de pago',
    Valor: entrada.valor,
    Total: entrada.valor === '' ? '' : entrada.valor * cantidad,
    Codigo: datos.codigo,
  };
  hoja.appendRow(titulos(hoja).map(function (t) { return t in valores ? valores[t] : ''; }));
  // Si el email falla (falta de permiso, cuota diaria), la fila ya quedó guardada y el motivo se anota en AvisoEmail.
  var aviso;
  try { mandarEmail(libro, datos); aviso = 'Enviado'; } catch (err) { aviso = 'Error: ' + err.message; }
  anotar(hoja, datos.codigo, { AvisoEmail: aviso });
  return responder(true);
}

function doGet(e) {
  var p = (e && e.parameter) || {};
  var hoja = SpreadsheetApp.getActiveSpreadsheet().getSheetByName('Reservas');
  var cambios = {};
  if (p.accion === 'pago' && MEDIOS[p.medio]) cambios = { MedioPago: MEDIOS[p.medio], FechaPago: new Date() };
  else if (p.accion === 'comprobante') cambios = { FechaComprobante: new Date() };
  else return responder(false);
  // Si la persona toca muy rápido, la fila puede no estar todavía.
  for (var i = 0; i < 4; i++) {
    if (i) Utilities.sleep(2500);
    if (anotar(hoja, p.codigo, cambios, true)) return responder(true);
  }
  return responder(false);
}

function onEdit(e) {
  var hoja = e.range.getSheet();
  if (hoja.getName() !== 'Reservas') return;
  var t = titulos(hoja), col = t.indexOf('Estado') + 1;
  if (!col || e.range.getColumn() > col || e.range.getLastColumn() < col) return;
  for (var fila = Math.max(2, e.range.getRow()); fila <= Math.min(e.range.getLastRow(), hoja.getLastRow()); fila++) {
    var estado = hoja.getRange(fila, col).getValue();
    if (estado === 'Pagado') escribir(hoja, t, fila, { FechaConfirmacion: new Date(), FechaCancelacion: '' });
    if (estado === 'Cancelado') escribir(hoja, t, fila, { FechaCancelacion: new Date() });
    if (estado === 'Pendiente de pago') escribir(hoja, t, fila, { FechaConfirmacion: '', FechaCancelacion: '' });
  }
}

function titulos(hoja) {
  return hoja.getRange(1, 1, 1, hoja.getLastColumn()).getValues()[0].map(function (t) { return String(t).trim(); });
}

function escribir(hoja, t, fila, cambios) {
  Object.keys(cambios).forEach(function (k) { if (t.indexOf(k) >= 0) hoja.getRange(fila, t.indexOf(k) + 1).setValue(cambios[k]); });
}

// Busca la compra por su código. Con soloPendiente no toca las que ya están pagadas o canceladas.
function anotar(hoja, codigo, cambios, soloPendiente) {
  if (!CODIGO.test(codigo)) return false;
  var filas = hoja.getDataRange().getValues();
  var t = filas[0].map(function (x) { return String(x).trim(); });
  for (var i = filas.length - 1; i > 0; i--) {
    if (filas[i][t.indexOf('Codigo')] !== codigo) continue;
    if (!soloPendiente || filas[i][t.indexOf('Estado')] === 'Pendiente de pago') escribir(hoja, t, i + 1, cambios);
    return true;
  }
  return false;
}

function responder(ok) {
  return ContentService.createTextOutput(JSON.stringify({ ok: ok })).setMimeType(ContentService.MimeType.JSON);
}

// La página manda "General ($80.000)": devuelve el tipo "General" y el valor 80000 como número, para poder sumar.
function separarPrecio(v) {
  var m = /^(.*?)\s*\(\$([\d.]+)\)$/.exec(String(v || '').trim());
  return m ? { tipo: m[1], valor: Number(m[2].replace(/\./g, '')) } : { tipo: v, valor: '' };
}

// Evita que la planilla lea como fórmula algo que empieza con = + - @ (por ejemplo, +54 11...).
function texto(v) {
  v = String(v || '').trim().slice(0, 120);
  return /^[=+\-@]/.test(v) ? "'" + v : v;
}

function mandarEmail(libro, datos) {
  var email = String(datos.email || '').trim();
  if (!/^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$/.test(email)) throw new Error('dirección de email inválida');
  var p = {};
  libro.getSheetByName('Sheet1').getDataRange().getValues().forEach(function (f) { p[String(f[0]).trim()] = String(f[1]).trim(); });
  var nombre = String(datos.nombre || '').trim().slice(0, 60);
  var completo = (nombre + ' ' + String(datos.apellido || '').trim().slice(0, 60)).trim();
  var cantidad = Number(datos.cantidad) || 1;
  var link = p[CLAVES_MP[datos.clave]];
  var pedido = cantidad + ' x ' + String(datos.tipo || '').slice(0, 60);
  var mensaje = 'Hola, soy ' + completo + '. Quería confirmar que haya llegado mi pago del Festival DeBarro Pisado (' + pedido + ').' + (datos.codigo ? ' Código de compra: ' + datos.codigo + '.' : '') + ' Te mando el comprobante.';
  var lineas = ['Hola ' + nombre + ',', '', 'Recibimos tus datos para el Festival DeBarro Pisado, sábado 6 de marzo de 11 a 23 hs en Las Tierras de Avalon, Canning.', '',
    'Tu pedido: ' + pedido + (datos.total ? '. Total: ' + String(datos.total).slice(0, 20) : ''), 'Código de compra: ' + (datos.codigo || '-'), '', 'Si todavía no pagaste:'];
  // Con los links de Mercado Pago vacíos en Sheet1, el email ofrece solo la transferencia.
  if (link) lineas.push('- Mercado Pago: ' + link + (cantidad > 1 ? ' (cobra una entrada por vez, repetí el pago ' + cantidad + ' veces)' : ''));
  lineas.push('- Transferencia al alias ' + p.Alias + ', a nombre de ' + p.Titular, '',
    'Para validar tu pago, mandanos el comprobante por WhatsApp:',
    'https://wa.me/' + p.WhatsApp.replace(/\D/g, '') + '?text=' + encodeURIComponent(mensaje), '',
    'Te confirmamos tu lugar en menos de 48 horas.', '', 'Festival DeBarro Pisado', 'https://hayminga.org/debarropisado/');
  MailApp.sendEmail({ to: email, subject: 'Tu entrada para el Festival DeBarro Pisado', body: lineas.join('\n'), name: 'Festival DeBarro Pisado' });
}

// Para autorizar el envío de emails: elegir esta función en el editor y tocar
// Ejecutar. Te manda un email de prueba a vos, sin agregar filas. El registro de
// ejecución dice a qué dirección salió, o el error.
function probarEmail() {
  var para = Session.getEffectiveUser().getEmail();
  mandarEmail(SpreadsheetApp.getActiveSpreadsheet(), { nombre: 'Prueba', apellido: 'Festival', email: para, clave: 'general', codigo: 'DP-PRUEB', tipo: 'General ($80.000)', cantidad: 1, total: '$80.000' });
  console.log('Email enviado a ' + para + '. Hoy se pueden mandar ' + MailApp.getRemainingDailyQuota() + ' más.');
}

// ====================== CÓMO ACTUALIZAR ======================
// 1. Abrir la hoja "Festival DeBarro Pisado - Parámetros" → Extensiones → Apps Script.
// 2. Reemplazar el código por este y guardar.
// 3. Elegir la función probarEmail, tocar Ejecutar y autorizar los permisos.
// 4. Implementar → Gestionar implementaciones → editar (lápiz) → Versión:
//    Nueva versión → Implementar. Así se conserva la misma URL. Con "Nueva
//    implementación" la URL cambia y hay que actualizar RESERVAS_URL en index.html.
//
// Aplicación web: ejecutar como "Yo", acceso "Cualquier usuario".
