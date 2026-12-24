// Mirror del Apps Script que registra cada reserva del formulario de
// debarropisado/index.html en la pestaña "Reservas" de la hoja
// "Festival DeBarro Pisado - Parámetros" (id 1WPB7344tRYLT2XZ4VZ1Ow08n4ZtVfBrC3Sshfu9pNYU).
//
// Este archivo es un espejo: los cambios acá NO se aplican solos. Para que
// tomen efecto hay que pegarlos en el editor de Apps Script y volver a
// implementar (ver instrucciones al final de este comentario).
//
// Qué hace: recibe por POST los datos del formulario de reserva (nombre,
// apellido, email, teléfono, tipo de entrada, cantidad) y agrega una fila
// a "Reservas", con fecha y Estado="Pendiente de pago". No valida ni
// confirma pagos — eso lo sigue haciendo Maxi a mano mirando esta planilla.

function doPost(e) {
  var datos = JSON.parse(e.postData.contents);
  var hoja = SpreadsheetApp.getActiveSpreadsheet().getSheetByName('Reservas');
  hoja.appendRow([
    new Date(),
    datos.nombre || '',
    datos.apellido || '',
    datos.email || '',
    datos.telefono || '',
    datos.tipo || '',
    datos.cantidad || '',
    'Pendiente de pago',
  ]);
  return ContentService.createTextOutput(JSON.stringify({ ok: true }))
    .setMimeType(ContentService.MimeType.JSON);
}

// ====================== CÓMO DEPLOYAR (una sola vez) ======================
// 1. Abrir la hoja "Festival DeBarro Pisado - Parámetros" en Google Sheets.
// 2. Extensiones → Apps Script.
// 3. Pegar este código en Code.gs del proyecto (reemplazando lo que haya).
// 4. Implementar → Nueva implementación → tipo "Aplicación web".
//    - Ejecutar como: Yo (tu cuenta).
//    - Quién tiene acceso: Cualquier usuario.
// 5. Autorizar permisos cuando lo pida.
// 6. Copiar la URL de la aplicación web que te da (termina en /exec) y
//    pasarla para cargarla en APPS_SCRIPT_RESERVAS_URL de debarropisado/index.html.
//
// Si después se edita este código, hay que repetir el paso 4 como
// "Nueva implementación" (o gestionar implementaciones → editar) para que
// el cambio se refleje — no alcanza con guardar.
