// Mirror del Apps Script que registra cada reserva del formulario de
// debarropisado/index.html en la pestaña "Reservas" de la hoja
// "Festival DeBarro Pisado - Parámetros" (id 1WPB7344tRYLT2XZ4VZ1Ow08n4ZtVfBrC3Sshfu9pNYU).
//
// Este archivo es un espejo: los cambios acá NO se aplican solos. Para que
// tomen efecto hay que pegarlos en el editor de Apps Script y volver a
// implementar (ver instrucciones al final de este comentario).
//
// Qué hace: recibe por POST los datos del formulario (nombre, apellido, email,
// teléfono, tipo de entrada, cantidad), agrega una fila a "Reservas" con
// Estado="Pendiente de pago" y le manda a la persona un email con el link de
// pago, el alias y el WhatsApp para enviar el comprobante. No valida ni
// confirma pagos: eso lo hace Maxi a mano mirando esta planilla.
// El link, el alias y el WhatsApp se leen de la pestaña "Sheet1".

var CLAVES_MP = { general: 'LinkMP_General', acampe: 'LinkMP_ConAcampe', menor: 'LinkMP_Menor' };

function doPost(e) {
  var datos = JSON.parse(e.postData.contents);
  var libro = SpreadsheetApp.getActiveSpreadsheet();
  var entrada = separarPrecio(datos.tipo);
  var cantidad = Math.max(1, Math.floor(Number(datos.cantidad)) || 1);
  // Columnas: Fecha, Nombre, Apellido, Email, Telefono, TipoEntrada, Cantidad, Estado, Valor, Total, AvisoEmail.
  var hoja = libro.getSheetByName('Reservas');
  // El turno evita que dos compras simultáneas anoten el aviso en la fila de la otra.
  var turno = LockService.getScriptLock();
  turno.tryLock(10000);
  hoja.appendRow([
    new Date(),
    texto(datos.nombre),
    texto(datos.apellido),
    texto(datos.email),
    texto(datos.telefono),
    texto(entrada.tipo),
    cantidad,
    'Pendiente de pago',
    entrada.valor,
    entrada.valor === '' ? '' : entrada.valor * cantidad,
  ]);
  var fila = hoja.getLastRow();
  // Si el email falla (falta de permiso, cuota diaria), la fila ya quedó guardada y el motivo se anota en AvisoEmail.
  var aviso;
  try { mandarEmail(libro, datos); aviso = 'Enviado'; } catch (err) { aviso = 'Error: ' + err.message; }
  hoja.getRange(fila, 11).setValue(aviso);
  turno.releaseLock();
  return ContentService.createTextOutput(JSON.stringify({ ok: true }))
    .setMimeType(ContentService.MimeType.JSON);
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
  var mensaje = 'Hola, soy ' + completo + '. Quería confirmar que haya llegado mi pago del Festival DeBarro Pisado (' + pedido + '). Te mando el comprobante.';
  var lineas = ['Hola ' + nombre + ',', '', 'Recibimos tus datos para el Festival DeBarro Pisado, 6 y 7 de marzo en Las Tierras de Avalon, Canning.', '',
    'Tu pedido: ' + pedido + (datos.total ? '. Total: ' + String(datos.total).slice(0, 20) : ''), '', 'Si todavía no pagaste:'];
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
  mandarEmail(SpreadsheetApp.getActiveSpreadsheet(), { nombre: 'Prueba', apellido: 'Festival', email: para, clave: 'general', tipo: 'General ($80.000)', cantidad: 1, total: '$80.000' });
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
