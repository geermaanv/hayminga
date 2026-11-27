/**
 * hayminga.org — Carga manual de eventos (mail + formulario) y directorio
 * de personas con contacto por doble opt-in.
 *
 * 1) Por mail: revisarBandeja() busca en Gmail mails con el asunto
 *    etiquetado (SUBJECT_TAG) y un flyer adjunto, guarda la imagen en
 *    Drive, y anota una fila en "Cola_Manual" del mismo Google Sheet que
 *    usa el pipeline de Python (main.py -> src/email_intake.py la procesa
 *    después, con extracción por IA — el organizador escribe en texto
 *    libre).
 *
 * 2) Por formulario de evento: doPost() con accion="evento" (default,
 *    compatibilidad con el modal viejo que no manda accion) recibe
 *    campos ya estructurados y escribe la fila directo en "Eventos" —
 *    se publica de inmediato, sin esperar la corrida diaria de Python.
 *
 * 3) Directorio de personas: doPost() con accion="directorio_alta" suma
 *    una persona a la hoja "Directorio" (público en el sitio, pero SIN
 *    el email). accion="directorio_contacto" registra un pedido de
 *    contacto y le manda un mail a la persona pedida con un link de
 *    aceptación; doGet() atiende ese link — si acepta, les manda un mail
 *    de presentación a los dos. El email nunca se expone directo en el
 *    sitio, solo se comparte si la persona da el OK.
 *
 * 4) Reporte público de eventos: doPost() con accion="reportar_evento"
 *    (sin identificarse) suma un reporte a la fila del evento en
 *    "Eventos". Al tercer reporte de navegadores distintos el evento se
 *    suspende solo y entra a la cola de revisión de siempre
 *    (?pendientes) — ver reportarEvento_ para el detalle.
 *
 * IMPORTANTE sobre la casilla monitoreada / remitente: Apps Script
 * siempre usa la cuenta de Google dueña de este proyecto de script (para
 * leer Gmail Y para mandar mail con MailApp). Hoy corre bajo
 * germanv@gmail.com. Para cambiar a otra dirección (ej.
 * eventos@hayminga.org) más adelante, hay que crear/copiar este mismo
 * proyecto de Apps Script logueado con esa otra cuenta — no alcanza con
 * cambiar una constante acá.
 */

/**
 * Corré esta función UNA VEZ manualmente desde el editor (▶ Ejecutar,
 * eligiéndola del desplegable) para que aparezca el cartel de
 * autorización del permiso de envío de mail (MailApp). doGet/doPost no
 * sirven para esto: solo piden el permiso nuevo cuando el código
 * realmente llega a ejecutar una línea de MailApp, y con un token vacío
 * nunca llegan a esa línea.
 */
function autorizarEnvioDeMail() {
  MailApp.sendEmail(Session.getActiveUser().getEmail(), 'hayminga — autorización de mail OK', 'Si ves este mail, el permiso ya está concedido.');
}


// ---- Configuración (esto sí es lo fácil de cambiar) ----
// Mismo ID que GOOGLE_SPREADSHEET_ID en los secrets de GitHub. No es
// secreto (ya está público en index.html como SHEET_ID), así que va
// hardcodeado acá a propósito: si en algún momento hay que volver a pegar
// Code.gs entero en script.google.com, no hace falta acordarse de
// completar este valor de nuevo.
var SPREADSHEET_ID = '1-kOXgyySgIu2GFQLHuDZvjeDJVpMFbd8MMTsK3gkeXI';
// Cambio TEMPORAL: mientras esté en true, el formulario web tampoco publica
// solo — todo evento nuevo queda 'pendiente_confirmacion' hasta que se
// confirme desde ?pendientes en el sitio. Ver mismo flag en processor.py.
var REVISION_MANUAL = true;
var MAIL_REVISION = 'germanv@gmail.com';
// OJO: Gmail no busca "[Evento]" como texto literal con corchetes — los
// corchetes se ignoran y termina buscando la palabra "evento" en CUALQUIER
// lado del asunto, incluido años de mail viejo sin relación (así se coló
// mail de 2007-2018 la primera vez que se probó esto). Por eso el tag es
// una sola palabra rara, sin espacios ni símbolos.
var SUBJECT_TAG     = 'HME';     // el organizador debe poner esto en el asunto
var QUEUE_SHEET_NAME = 'Cola_Manual';
var DRIVE_FOLDER_NAME = 'hayminga - flyers manuales';
var GMAIL_LABEL_PROCESADO = 'hayminga-procesado';
var DIAS_ATRAS_MAX = 3; // red de seguridad extra: nunca mirar mail más viejo que esto

// Secreto compartido para la acción "subir_imagen" (usada por el pipeline
// de Python, no por el formulario público) — sin esto, cualquiera con la
// URL del Web App podría subir archivos arbitrarios usando el cupo de
// Drive de la cuenta. NO se hardcodea acá (el repo es público) — se lee
// de las Propiedades del Script. Configurarlo UNA VEZ desde el editor:
// Configuración del proyecto (⚙️) → Propiedades del script → Agregar
// propiedad → SUBIR_IMAGEN_SECRETO = (un valor random largo, el mismo
// que se carga como secret de GitHub Actions APPS_SCRIPT_SHARED_SECRET).

var QUEUE_HEADERS = ['Timestamp', 'Remitente', 'Asunto', 'CodigoReferencia', 'CuerpoTexto', 'ImagenDriveUrl', 'Procesado'];
var EVENTOS_SHEET_NAME = 'Eventos';
var MAX_IMAGEN_BYTES = 8 * 1024 * 1024; // 8MB
// Mismo orden que COLUMNS en import/src/sheets.py — las primeras 25 ya
// existen desde siempre; las últimas 3 son el mecanismo de reporte
// público (01/11, ver ROADMAP.md). Solo se usa para que
// getOrCreateSheetWithHeaders_ pueda completar el header si falta, igual
// que ya hace con Directorio/Tecnicas-AnioDesde (ver PATRONES.md) — el
// resto de las funciones de este archivo sigue usando índices de columna
// fijos porque la hoja ya existe de antes.
var EVENTOS_HEADERS = [
  'Activo', 'Nombre', 'Dirección', 'Periodo', 'Fecha_Inicio', 'Fecha_Fin',
  'Es_Virtual', 'Provincia', 'Descripción', 'Organizador',
  'Link_Promocion', 'Tipo_Evento', 'img', 'procesado',
  'Id', 'Contacto', 'Estado', 'Pais',
  'Confianza', 'Fuente', 'Fecha_Descubrimiento',
  'Latitud', 'Longitud', 'Hashtags_Post', 'Username',
  'Reportes_Cantidad', 'Reportes_Tokens', 'Reportes_Motivos',
];

var DIRECTORIO_SHEET_NAME = 'Directorio';
// El formulario dejo de pedir Tecnicas y AnioDesde (se simplifico a un
// campo de texto libre), pero las columnas se conservan: vacias no molestan
// y evitan una migracion si algun dia se vuelven a pedir.
// Tecnicas y AnioDesde se agregaron al final a proposito (misma regla que
// la hoja Eventos): las posiciones existentes son load-bearing para el
// frontend, que lee por GViz.
//
// Tecnicas guarda pares "tecnica:relacion/relacion" separados por ";" —
// ej: "quincha:hago/enseno; revoques:hago; adobe:estudio/propia".
// Relaciones posibles: hago (para terceros), enseno, estudio, propia
// (lo hizo en obra propia). Formato de texto plano a proposito: se lee a
// ojo desde la Sheet y no necesita escaping como seria con JSON.
// RecibeNovedades se guarda como texto "true"/"false" y no como booleano
// nativo: Apps Script escribiendo booleanos rompe el parseo de GViz del
// frontend (ver PATRONES.md).
// Activo/Estado/FechaRechazo (11/2026, ver ROADMAP.md): piloto "armamos tu
// perfil, confirmalo" — en vez de pedirle a cada organizador que llene el
// formulario desde cero, se arma un borrador (Activo=false, Estado=borrador)
// con datos ya disponibles y se le manda un link para que lo confirme,
// edite, o rechace. Filas de antes de esta columna (ya confirmadas a mano)
// se siguen mostrando: el frontend solo oculta un 'false' explícito, igual
// que ya hace con RecibeNovedades — no hace falta backfill.
var DIRECTORIO_HEADERS = ['Id', 'Nombre', 'Provincia', 'Intereses', 'Descripcion', 'Email', 'Whatsapp', 'Tecnicas', 'AnioDesde', 'RecibeNovedades', 'OfreceServicios', 'UltimoPedidoReferido', 'Activo', 'Estado', 'FechaRechazo'];
var SOLICITUDES_SHEET_NAME = 'SolicitudesContacto';
var SOLICITUDES_HEADERS = ['Id', 'DirectorioId', 'SolicitanteNombre', 'SolicitanteEmail', 'Mensaje', 'Token', 'Estado', 'Timestamp'];

// ---- Formulario web (POST desde hayminga.org) ----

function doPost(e) {
  var respuesta;
  try {
    var data = JSON.parse(e.postData.contents);

    // honeypot anti-spam: campo oculto que un humano nunca completa
    if (data.web) {
      respuesta = { success: true, id: null };
    } else if (data.accion === 'directorio_alta') {
      respuesta = { success: true, id: crearPersonaDirectorio_(data) };
    } else if (data.accion === 'directorio_contacto') {
      respuesta = { success: true, id: solicitarContacto_(data) };
    } else if (data.accion === 'directorio_confirmar') {
      respuesta = { success: true, id: confirmarPersonaDirectorio_(data) };
    } else if (data.accion === 'directorio_rechazar') {
      respuesta = { success: true, id: rechazarPersonaDirectorio_(data) };
    } else if (data.accion === 'directorio_crear_borrador') {
      respuesta = { success: true, id: crearBorradorDirectorio_(data) };
    } else if (data.accion === 'confirmar_evento') {
      respuesta = { success: true, id: confirmarEvento_(data) };
    } else if (data.accion === 'descartar_evento') {
      respuesta = { success: true, id: descartarEvento_(data) };
    } else if (data.accion === 'reportar_evento') {
      respuesta = { success: true, id: reportarEvento_(data) };
    } else if (data.accion === 'subir_imagen') {
      respuesta = { success: true, url: subirImagenADrive_(data) };
    } else if (data.accion === 'borrar_imagen_drive') {
      respuesta = { success: true, ok: borrarImagenDrive_(data) };
    } else if (data.accion === 'avisar_evento_publicado') {
      respuesta = { success: true, ok: avisarEventoPublicado_(data) };
    } else if (data.accion === 'enviar_resumen_directorio') {
      respuesta = { success: true, enviados: enviarResumenDirectorio_(data) };
    } else if (data.accion === 'pedir_referido_directorio') {
      respuesta = { success: true, enviados: pedirReferidoDirectorio_(data) };
    } else if (data.accion === 'enviar_mail_lista') {
      respuesta = { success: true, enviados: enviarMailLista_(data) };
    } else {
      // accion === 'evento' o sin especificar (compatibilidad con el form viejo)
      respuesta = { success: true, id: crearEventoManual_(data) };
    }
  } catch (err) {
    respuesta = { success: false, error: String(err) };
  }
  return ContentService.createTextOutput(JSON.stringify(respuesta))
    .setMimeType(ContentService.MimeType.JSON);
}


// ---- Directorio: alta, solicitud de contacto y aceptación ----

function crearPersonaDirectorio_(data) {
  if (!data.nombre || !data.email || !data.whatsapp) {
    throw new Error('Faltan campos requeridos (nombre, email, whatsapp)');
  }
  var sheet = getOrCreateSheetWithHeaders_(DIRECTORIO_SHEET_NAME, DIRECTORIO_HEADERS);
  var id = Utilities.getUuid().replace(/-/g, '').substring(0, 10);
  // Separador ";" y no ",": los valores de interes tienen comas adentro
  // ("Organizar mingas, talleres o eventos") y con coma el front los
  // partia al medio al renderizar los chips.
  var intereses = Array.isArray(data.intereses) ? data.intereses.join('; ') : (data.intereses || '');
  // El anio llega como texto libre desde el form; se guarda solo si es un
  // anio plausible, asi un "hace 10 años" mal tipeado no ensucia la columna.
  var anio = String(data.anioDesde || '').trim();
  if (!/^(19|20)\d{2}$/.test(anio)) anio = '';
  appendRowComoTexto_(sheet, [
    id,
    String(data.nombre).trim(),
    data.provincia || '',
    intereses,
    data.descripcion || '',
    String(data.email).trim(),
    data.whatsapp || '',
    String(data.tecnicas || '').trim(),
    anio,
    // Default true si el campo no viene: contempla altas del formulario
    // viejo o de cualquier cliente que todavia no mande el campo. Solo un
    // "false" explicito da de baja.
    data.recibeNovedades === false ? 'false' : 'true',
    data.ofreceServicios === true ? 'true' : 'false',
    '', // UltimoPedidoReferido
    'true', // Activo
    'confirmado', // Estado
    '', // FechaRechazo
  ]);

  return id;
}


/**
 * Crea un borrador de perfil (Activo=false, Estado=borrador) a partir de
 * datos ya disponibles (evento publicado + bio de Instagram) sin que la
 * persona haya hecho nada todavía — ver armar_perfiles_organizadores.py.
 * Invisible en el sitio hasta que confirme (vía doGet de un clic o el
 * formulario). Protegido con el mismo secreto que subirImagenADrive_/
 * avisarEventoPublicado_ porque lo llama Python, no el formulario público
 * (CLAUDE.md: Python nunca escribe el Directorio directamente).
 */
function crearBorradorDirectorio_(data) {
  var secreto = PropertiesService.getScriptProperties().getProperty('SUBIR_IMAGEN_SECRETO');
  if (!secreto || data.secreto !== secreto) {
    throw new Error('Secreto inválido');
  }
  if (!data.nombre || !data.email) {
    throw new Error('Faltan campos requeridos (nombre, email)');
  }
  var sheet = getOrCreateSheetWithHeaders_(DIRECTORIO_SHEET_NAME, DIRECTORIO_HEADERS);
  var id = Utilities.getUuid().replace(/-/g, '').substring(0, 10);
  appendRowComoTexto_(sheet, [
    id,
    String(data.nombre).trim(),
    data.provincia || '',
    '', // Intereses
    data.descripcion || '',
    String(data.email).trim(),
    '', // Whatsapp
    '', // Tecnicas
    '', // AnioDesde
    'true', // RecibeNovedades (default, igual que el alta normal)
    'false', // OfreceServicios
    '', // UltimoPedidoReferido
    'false', // Activo
    'borrador', // Estado
    '', // FechaRechazo
  ]);
  avisarBorradorDirectorio_(id, data);
  return id;
}


/**
 * Mail de aviso del borrador recién creado — texto revisado y aprobado
 * con el mantenedor (ver ROADMAP.md, 11/2026). Tres links de un clic:
 * confirmar tal cual (doGet ?confirmar_directorio), editar (abre el
 * formulario del sitio precargado) o rechazar (doGet ?rechazar_directorio).
 *
 * `data.evento_confirmado` (11/2026, pool ampliado a
 * pendiente_confirmacion): el asunto y la primera línea cambian para no
 * afirmar que algo "ya está publicado" cuando todavía se está revisando
 * — ver armar_perfiles_organizadores.py.
 */
function avisarBorradorDirectorio_(id, data) {
  var scriptUrl = ScriptApp.getService().getUrl();
  var linkConfirmar = scriptUrl + '?confirmar_directorio=' + id;
  var linkRechazar  = scriptUrl + '?rechazar_directorio=' + id;
  var linkEditar    = 'https://hayminga.org?directorio=1&id=' + id;

  var evento = data.evento || 'tu evento';
  var donde = data.provincia ? ' en ' + data.provincia : '';
  var confirmado = data.evento_confirmado !== false; // default true: no romper llamadas viejas sin el campo

  var asunto = confirmado
    ? 'Gracias: Tu "' + evento + '" fue parte de hayminga.org 2026 🌿'
    : 'Tu "' + evento + '" en hayminga.org 🌿';
  var primeraLinea = confirmado
    ? 'Durante 2026 vimos que organizaste "' + evento + '"' + donde + ', así que armamos tu ' +
      'perfil para poder sumarte al Directorio de profesionales — es gratis hoy y siempre:\n\n'
    : 'Durante 2026 vimos que compartiste "' + evento + '"' + donde + ' en Instagram — todavía ' +
      'lo estamos revisando para publicarlo, pero ya armamos tu perfil para poder sumarte al ' +
      'Directorio de profesionales — es gratis hoy y siempre:\n\n';

  MailApp.sendEmail({
    to: String(data.email).trim(),
    subject: asunto,
    body:
      'Hola! Somos Maxi y Germán, de hayminga.org.\n\n' +
      'Armamos hayminga como el nexo entre las personas, los saberes y las oportunidades ' +
      'de la bioconstrucción: juntamos en un solo lugar los eventos, mingas y profesionales ' +
      'de Argentina, que hoy están dispersos en cientos de perfiles de Instagram. No vendemos ' +
      'nada, solo conectamos.\n\n' +
      primeraLinea +
      '———\n' +
      data.nombre + (data.provincia ? ' · ' + data.provincia : '') + '\n' +
      (data.descripcion || '') + '\n' +
      '———\n\n' +
      '✅ Sí, así está bien:\n' + linkConfirmar + '\n\n' +
      '✏️ Quiero cambiar algo antes:\n' + linkEditar + '\n\n' +
      '❌ No, gracias:\n' + linkRechazar + '\n\n' +
      'Gracias por lo que hacés,\n' +
      'Maxi y Germán — hayminga.org',
  });
}


/**
 * Confirma (con o sin cambios) un borrador armado por
 * crearBorradorDirectorio_ — a diferencia de crearPersonaDirectorio_, que
 * siempre appendea una fila nueva, esto ACTUALIZA la fila existente por Id
 * y la activa. Mismo patrón de buscar-por-Id que confirmarEvento_/
 * descartarEvento_ en Eventos.
 */
function confirmarPersonaDirectorio_(data) {
  if (!data.id) throw new Error('Falta el id del perfil a confirmar');
  if (!data.nombre || !data.email || !data.whatsapp) {
    throw new Error('Faltan campos requeridos (nombre, email, whatsapp)');
  }

  var sheet = getOrCreateSheetWithHeaders_(DIRECTORIO_SHEET_NAME, DIRECTORIO_HEADERS);
  var filaEncontrada = _buscarFilaDirectorioPorId_(sheet, data.id);
  if (filaEncontrada === -1) throw new Error('No se encontró el perfil ' + data.id);

  var intereses = Array.isArray(data.intereses) ? data.intereses.join('; ') : (data.intereses || '');

  var valores = {
    Nombre: String(data.nombre).trim(),
    Provincia: data.provincia || '',
    Intereses: intereses,
    Descripcion: data.descripcion || '',
    Email: String(data.email).trim(),
    Whatsapp: data.whatsapp || '',
    RecibeNovedades: data.recibeNovedades === false ? 'false' : 'true',
    OfreceServicios: data.ofreceServicios === true ? 'true' : 'false',
    Activo: 'true',
    Estado: 'confirmado',
  };
  for (var campo in valores) {
    var idx = DIRECTORIO_HEADERS.indexOf(campo);
    if (idx === -1) continue;
    sheet.getRange(filaEncontrada, idx + 1).setNumberFormat('@').setValue(valores[campo]);
  }
  return data.id;
}


/**
 * La persona dijo explícitamente que no quiere publicar el borrador. Nunca
 * se borra la fila (PATRONES.md) — queda Activo=false y Estado=descartado
 * con la fecha, para no volver a ofrecérselo en una corrida futura.
 */
function rechazarPersonaDirectorio_(data) {
  if (!data.id) throw new Error('Falta el id del perfil a rechazar');

  var sheet = getOrCreateSheetWithHeaders_(DIRECTORIO_SHEET_NAME, DIRECTORIO_HEADERS);
  var filaEncontrada = _buscarFilaDirectorioPorId_(sheet, data.id);
  if (filaEncontrada === -1) throw new Error('No se encontró el perfil ' + data.id);

  var hoyStr = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd');
  sheet.getRange(filaEncontrada, DIRECTORIO_HEADERS.indexOf('Activo') + 1).setNumberFormat('@').setValue('false');
  sheet.getRange(filaEncontrada, DIRECTORIO_HEADERS.indexOf('Estado') + 1).setNumberFormat('@').setValue('descartado');
  sheet.getRange(filaEncontrada, DIRECTORIO_HEADERS.indexOf('FechaRechazo') + 1).setNumberFormat('@').setValue(hoyStr);
  return data.id;
}


function _buscarFilaDirectorioPorId_(sheet, id) {
  var ultimaFila = sheet.getLastRow();
  if (ultimaFila < 2) return -1;
  var idxId = DIRECTORIO_HEADERS.indexOf('Id');
  var ids = sheet.getRange(2, idxId + 1, ultimaFila - 1, 1).getValues();
  for (var i = 0; i < ids.length; i++) {
    if (String(ids[i][0]) === String(id)) return i + 2;
  }
  return -1;
}


function solicitarContacto_(data) {
  if (!data.directorioId || !data.solicitanteNombre || !data.solicitanteEmail) {
    throw new Error('Faltan campos requeridos (directorioId, solicitanteNombre, solicitanteEmail)');
  }

  var persona = buscarPersonaDirectorio_(data.directorioId);
  if (!persona) throw new Error('No se encontró esa persona en el directorio');

  var sheet = getOrCreateSheetWithHeaders_(SOLICITUDES_SHEET_NAME, SOLICITUDES_HEADERS);
  var id = Utilities.getUuid().replace(/-/g, '').substring(0, 10);
  var token = Utilities.getUuid().replace(/-/g, '');

  appendRowComoTexto_(sheet, [
    id, data.directorioId, String(data.solicitanteNombre).trim(),
    String(data.solicitanteEmail).trim(), data.mensaje || '', token, 'pendiente', new Date(),
  ], [8]); // columna 8 = Timestamp, es un Date de verdad

  var scriptUrl = ScriptApp.getService().getUrl();
  var linkAceptar = scriptUrl + '?token=' + token;

  MailApp.sendEmail({
    to: persona.email,
    subject: 'Alguien quiere contactarte a través de HayMinga',
    body:
      'Hola ' + persona.nombre + '!\n\n' +
      data.solicitanteNombre + ' (' + data.solicitanteEmail + ') te vio en el directorio ' +
      'de hayminga.org y quiere contactarte' + (data.mensaje ? ':\n\n"' + data.mensaje + '"\n\n' : '.\n\n') +
      'Si querés que los pongamos en contacto, hacé clic acá:\n' + linkAceptar + '\n\n' +
      'Si no te interesa, no hace falta que hagas nada — no se comparte tu email a menos que aceptes.\n\n' +
      '— hayminga.org',
  });

  return id;
}


function doGet(e) {
  // Confirmar/rechazar un borrador del Directorio en un clic desde el mail
  // (ver ROADMAP.md, 11/2026) — a diferencia de "Quiero editarlo", que
  // manda al sitio (?directorio=1&id=XXXX) a revisar el form, estos dos
  // actúan directo sin abrir ninguna página del sitio.
  if (e.parameter.confirmar_directorio) {
    var ok = confirmarBorradorDirectorioComoEsta_(e.parameter.confirmar_directorio);
    return paginaSimple_(ok
      ? '<h2>¡Listo!</h2><p>Ya estás en el Directorio de hayminga.org 🌿</p>'
      : '<h2>Este link ya no es válido</h2><p>Ya fue confirmado o rechazado antes, o no encontramos ese perfil.</p>');
  }
  if (e.parameter.rechazar_directorio) {
    var ok2 = false;
    try { rechazarPersonaDirectorio_({ id: e.parameter.rechazar_directorio }); ok2 = true; } catch (err) { ok2 = false; }
    return paginaSimple_(ok2
      ? '<h2>Listo</h2><p>No publicamos nada. Gracias por responder — hayminga.org</p>'
      : '<h2>Este link ya no es válido</h2><p>No encontramos ese perfil.</p>');
  }

  var token = e.parameter.token;
  if (!token) {
    return HtmlService.createHtmlOutput('<p>Falta el token.</p>');
  }

  var resultado = aceptarSolicitudContacto_(token);
  var mensaje = resultado
    ? '<h2>¡Listo!</h2><p>Les mandamos un mail a los dos presentándolos. Ya te podés cerrar esta pestaña 🌿</p>'
    : '<h2>Este link ya no es válido</h2><p>O ya fue usado, o la solicitud no existe.</p>';
  return paginaSimple_(mensaje);
}


function paginaSimple_(mensajeHtml) {
  return HtmlService.createHtmlOutput(
    '<body style="font-family:sans-serif;max-width:480px;margin:4rem auto;text-align:center;color:#2A1A0A;">' + mensajeHtml + '</body>'
  );
}


/**
 * Confirma un borrador TAL COMO ESTÁ (click directo desde el mail, sin
 * pasar por el formulario) — a diferencia de confirmarPersonaDirectorio_,
 * no recibe nombre/email/whatsapp nuevos, solo activa lo que ya se guardó
 * en crearBorradorDirectorio_. Exige Estado=borrador para evitar que un
 * link viejo reactive algo ya rechazado o ya confirmado antes.
 */
function confirmarBorradorDirectorioComoEsta_(id) {
  var sheet = getOrCreateSheetWithHeaders_(DIRECTORIO_SHEET_NAME, DIRECTORIO_HEADERS);
  var filaEncontrada = _buscarFilaDirectorioPorId_(sheet, id);
  if (filaEncontrada === -1) return false;

  var idxEstado = DIRECTORIO_HEADERS.indexOf('Estado');
  var estadoActual = String(sheet.getRange(filaEncontrada, idxEstado + 1).getValue() || '').trim();
  if (estadoActual !== 'borrador') return false;

  sheet.getRange(filaEncontrada, DIRECTORIO_HEADERS.indexOf('Activo') + 1).setNumberFormat('@').setValue('true');
  sheet.getRange(filaEncontrada, idxEstado + 1).setNumberFormat('@').setValue('confirmado');
  return true;
}


function aceptarSolicitudContacto_(token) {
  var sheet = getOrCreateSheetWithHeaders_(SOLICITUDES_SHEET_NAME, SOLICITUDES_HEADERS);
  var datos = sheet.getDataRange().getValues();

  for (var i = 1; i < datos.length; i++) {
    var fila = datos[i];
    if (fila[5] !== token) continue; // columna Token
    if (fila[6] === 'aceptado') return false; // ya usado

    var persona = buscarPersonaDirectorio_(fila[1]);
    if (!persona) return false;

    var solicitanteNombre = fila[2];
    var solicitanteEmail  = fila[3];
    var mensaje           = fila[4];

    sheet.getRange(i + 1, 7).setValue('aceptado'); // columna Estado

    var cuerpoComun =
      'Se conocieron a través del directorio de hayminga.org' +
      (mensaje ? '.\n\nMensaje original: "' + mensaje + '"' : '.') +
      '\n\nDe acá en más, escribanse directo — nosotros ya hicimos la presentación 🌿\n\n— hayminga.org';

    MailApp.sendEmail({
      to: solicitanteEmail,
      cc: persona.email,
      subject: 'Te presentamos a ' + persona.nombre + ' — hayminga.org',
      body: 'Hola ' + solicitanteNombre + ', te presentamos a ' + persona.nombre +
        ' (' + persona.email + ').\n\n' + cuerpoComun,
    });

    return true;
  }
  return false;
}


function buscarPersonaDirectorio_(id) {
  var sheet = getOrCreateSheetWithHeaders_(DIRECTORIO_SHEET_NAME, DIRECTORIO_HEADERS);
  var datos = sheet.getDataRange().getValues();
  for (var i = 1; i < datos.length; i++) {
    if (datos[i][0] === id) {
      return {
        id: datos[i][0], nombre: datos[i][1], provincia: datos[i][2],
        intereses: datos[i][3], descripcion: datos[i][4],
        email: datos[i][5], whatsapp: datos[i][6],
      };
    }
  }
  return null;
}


/**
 * appendRow()/setValues() coacciona valores según el mismo parser que la
 * UI de Sheets: "true"/"false" se vuelven booleanos, y cualquier texto
 * que empiece con "+", "=" o "-" (ej. un WhatsApp "+54 9...") se
 * interpreta como el inicio de una fórmula y puede terminar en #ERROR!.
 * Forzamos formato de texto plano en toda la fila ANTES de escribir,
 * igual que valueInputOption=RAW del lado de Python — así no hay que ir
 * descubriendo columna por columna cuáles rompen (ya pasó dos veces).
 * `columnasExcluir` (1-indexado) es para las pocas columnas que sí llevan
 * un objeto Date de verdad (ej. Timestamp), que si se fuerzan a texto se
 * ven como un número de serie en vez de una fecha legible.
 */
function appendRowComoTexto_(sheet, valores, columnasExcluir) {
  var fila = sheet.getLastRow() + 1;
  var excluir = columnasExcluir || [];
  for (var col = 1; col <= valores.length; col++) {
    if (excluir.indexOf(col) === -1) sheet.getRange(fila, col).setNumberFormat('@');
  }
  sheet.getRange(fila, 1, 1, valores.length).setValues([valores]);
  return fila;
}


function getOrCreateSheetWithHeaders_(nombre, headers) {
  var ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  var sheet = ss.getSheetByName(nombre);
  if (!sheet) {
    sheet = ss.insertSheet(nombre);
    sheet.appendRow(headers);
    return sheet;
  }

  // La hoja ya existe: puede tener MENOS columnas que headers si se sumaron
  // columnas nuevas al final despues de crearla (paso al agregar Tecnicas y
  // AnioDesde al Directorio). Sin esto los datos se escriben igual pero sin
  // encabezado, y GViz no puede nombrar la columna — el frontend lee
  // undefined y falla en silencio. Mismo manejo que get_or_create_sheet_with_headers
  // en src/sheets.py, que ya resolvia esto del lado de Python.
  var ancho = sheet.getLastColumn();
  var actuales = ancho ? sheet.getRange(1, 1, 1, ancho).getValues()[0] : [];
  if (actuales.length < headers.length) {
    var faltantes = headers.slice(actuales.length);
    sheet.getRange(1, actuales.length + 1, 1, faltantes.length).setValues([faltantes]);
  }
  return sheet;
}


// Usado por hiker_pipeline.py: la imagen de HikerAPI/Instagram viene de
// un link firmado y temporal (vence) — se sube acá para tener un link
// propio y estable, mismo mecanismo que ya usa crearEventoManual_.
function subirImagenADrive_(data) {
  var secreto = PropertiesService.getScriptProperties().getProperty('SUBIR_IMAGEN_SECRETO');
  if (!secreto || data.secreto !== secreto) {
    throw new Error('No autorizado');
  }
  if (!data.imagen_base64) {
    throw new Error('Falta imagen_base64');
  }
  var bytes = Utilities.base64Decode(data.imagen_base64);
  if (bytes.length > MAX_IMAGEN_BYTES) {
    throw new Error('Imagen demasiado grande (máx 8MB)');
  }
  var folder = getOrCreateFolder_('hayminga - imagenes de eventos');
  var blob = Utilities.newBlob(bytes, data.imagen_mime || 'image/jpeg', data.imagen_nombre || 'evento.jpg');
  var file = folder.createFile(blob);
  file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
  return 'https://drive.google.com/thumbnail?id=' + file.getId() + '&sz=w1000';
}


/**
 * Mueve a la papelera (recuperable 30 días, no borrado permanente) un
 * archivo de Drive por id — usado por limpiar_imagenes_descartadas.py
 * (ver ROADMAP.md, 11/2026) para las imágenes de eventos que terminaron
 * Estado=descartado: se suben antes de saber si son un repost/duplicado
 * de algo ya guardado, así que una parte termina sin usarse nunca.
 */
function borrarImagenDrive_(data) {
  var secreto = PropertiesService.getScriptProperties().getProperty('SUBIR_IMAGEN_SECRETO');
  if (!secreto || data.secreto !== secreto) {
    throw new Error('No autorizado');
  }
  if (!data.file_id) throw new Error('Falta file_id');
  try {
    DriveApp.getFileById(data.file_id).setTrashed(true);
    return true;
  } catch (e) {
    // Id inválido o archivo ya borrado a mano — no es fatal, el script
    // que llama solo lo reporta como "no se pudo" y sigue con el resto.
    return false;
  }
}


function crearEventoManual_(data) {
  if (!data.nombre || !data.fecha_inicio || !data.imagen_base64) {
    throw new Error('Faltan campos requeridos (nombre, fecha_inicio, imagen)');
  }

  var bytes = Utilities.base64Decode(data.imagen_base64);
  if (bytes.length > MAX_IMAGEN_BYTES) {
    throw new Error('Imagen demasiado grande (máx 8MB)');
  }

  var folder = getOrCreateFolder_(DRIVE_FOLDER_NAME);
  var blob = Utilities.newBlob(bytes, data.imagen_mime || 'image/jpeg', data.imagen_nombre || 'flyer.jpg');
  var file = folder.createFile(blob);
  file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
  var driveUrl = 'https://drive.google.com/thumbnail?id=' + file.getId() + '&sz=w1000';

  var ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  var sheet = ss.getSheetByName(EVENTOS_SHEET_NAME) || ss.getSheets()[0];

  var fechaInicioIso = normalizarFecha_(data.fecha_inicio);
  var fechaFinIso    = data.fecha_fin ? normalizarFecha_(data.fecha_fin) : '';
  var periodo        = fechaInicioIso ? fechaInicioIso.split('/').reverse().slice(0, 2).join('-') : '';
  var nombre         = String(data.nombre).trim();
  var id             = Utilities.getUuid().replace(/-/g, '').substring(0, 10);

  // mismo orden que COLUMNS en import/src/sheets.py — si se agrega una
  // columna ahí, hay que agregarla acá también en la misma posición
  var valores = [
    REVISION_MANUAL ? 'false' : 'true',
    nombre,
    data.direccion || '',
    periodo,
    fechaInicioIso,
    fechaFinIso,
    data.es_virtual ? 'true' : 'false',
    data.provincia || '',
    data.descripcion || '',
    data.organizador || '',
    data.link_promocional || '',
    data.tipo_evento || '',
    driveUrl,
    nombre.toLowerCase(),
    id,
    data.contacto || '',
    REVISION_MANUAL ? 'pendiente_confirmacion' : 'confirmado',
    'Argentina', // el form web es para eventos locales; no se pregunta país
    'alta',
    'formulario_web',
    new Date().toISOString(),
    data.latitud || '',
    data.longitud || '',
  ];

  appendRowComoTexto_(sheet, valores);

  return id;
}


// ---- Revisión manual (cambio temporal) ----

function confirmarEvento_(data) {
  if (!data.id) throw new Error('Falta el id del evento a confirmar');

  var ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  var sheet = ss.getSheetByName(EVENTOS_SHEET_NAME);
  var ultimaFila = sheet.getLastRow();
  var ids = sheet.getRange(2, 15, ultimaFila - 1, 1).getValues(); // columna O = Id
  var filaEncontrada = -1;
  for (var i = 0; i < ids.length; i++) {
    if (String(ids[i][0]) === String(data.id)) { filaEncontrada = i + 2; break; }
  }
  if (filaEncontrada === -1) throw new Error('No se encontró el evento ' + data.id);

  var fechaInicioIso = data.fecha_inicio ? normalizarFecha_(data.fecha_inicio) : '';
  var fechaFinIso    = data.fecha_fin ? normalizarFecha_(data.fecha_fin) : '';
  var periodo        = fechaInicioIso ? fechaInicioIso.split('/').reverse().slice(0, 2).join('-') : '';
  var nombre         = String(data.nombre || '').trim();

  var valores = [[
    'true',
    nombre,
    data.direccion || '',
    periodo,
    fechaInicioIso,
    fechaFinIso,
    data.es_virtual ? 'true' : 'false',
    data.provincia || '',
    data.descripcion || '',
    data.organizador || '',
    data.link_promocional || '',
    data.tipo_evento || '',
    data.img || '',
    nombre.toLowerCase(),
    data.id,
    data.contacto || '',
    'confirmado',
    data.pais || 'Argentina',
    data.confianza || '',
    data.fuente || '',
    data.fecha_descubrimiento || '',
    data.latitud || '',
    data.longitud || '',
  ]];
  var rango = sheet.getRange(filaEncontrada, 1, 1, valores[0].length);
  rango.setNumberFormat('@'); // texto plano, evita que Sheets convierta a booleano/fecha
  rango.setValues(valores);
  return data.id;
}


// Descarta un evento pendiente sin borrar la fila (columna 1 = Activo,
// columna 17 = Estado) — queda en la planilla por si hace falta revisarlo
// o revertirlo a mano, pero nunca se publica.
function descartarEvento_(data) {
  if (!data.id) throw new Error('Falta el id del evento a descartar');

  var ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  var sheet = ss.getSheetByName(EVENTOS_SHEET_NAME);
  var ultimaFila = sheet.getLastRow();
  var ids = sheet.getRange(2, 15, ultimaFila - 1, 1).getValues(); // columna O = Id
  var filaEncontrada = -1;
  for (var i = 0; i < ids.length; i++) {
    if (String(ids[i][0]) === String(data.id)) { filaEncontrada = i + 2; break; }
  }
  if (filaEncontrada === -1) throw new Error('No se encontró el evento ' + data.id);

  sheet.getRange(filaEncontrada, 1).setNumberFormat('@').setValue('false');
  sheet.getRange(filaEncontrada, 17).setNumberFormat('@').setValue('descartado');
  return data.id;
}


// ---- Reporte público de eventos ("publicar y que reporten", 01/11) ----
//
// Antes de esto, un evento con confianza alta/media se publicaba o
// quedaba en pendiente_confirmacion sin que nadie fuera de Germán
// pudiera corregirlo. Decisión del mantenedor: publicar todo lo que no
// sea confianza baja (eso lo decide el pipeline de Python, no esto) y
// dejar que cualquiera reporte si algo está mal, SIN identificarse — el
// reporte es la red de seguridad, no un filtro previo.
//
// No hay hoja nueva: se reutiliza Eventos/pendientes tal cual ya
// existen. Al tercer reporte de navegadores distintos, el evento se
// suspende (Activo=false, Estado=pendiente_confirmacion) y entra solo a
// la cola de revisión de siempre (?pendientes). Apps Script no expone la
// IP de quien llama (confirmado contra la documentación oficial de Web
// Apps: el objeto `e` de doPost/doGet solo trae queryString/parameter/
// parameters/pathInfo/postData, nada de IP) — como alternativa, el
// frontend genera un token random en el primer reporte y lo guarda en
// localStorage, así un solo click repetido no cuenta como 3 reportes.
var MOTIVOS_REPORTE_VALIDOS = [
  'No es de Argentina',
  'Es un evento duplicado',
  'La fecha está mal',
  'La ubicación está mal',
  'No es un evento de bioconstrucción',
  'Falta la foto o imagen',
  'Otro',
];
var UMBRAL_REPORTES_SUSPENSION = 3;

function reportarEvento_(data) {
  if (!data.id || !data.motivo || !data.token) {
    throw new Error('Faltan campos requeridos (id, motivo, token)');
  }
  if (MOTIVOS_REPORTE_VALIDOS.indexOf(data.motivo) === -1) {
    throw new Error('Motivo inválido');
  }

  var sheet = getOrCreateSheetWithHeaders_(EVENTOS_SHEET_NAME, EVENTOS_HEADERS);
  var ultimaFila = sheet.getLastRow();
  var ids = sheet.getRange(2, 15, ultimaFila - 1, 1).getValues(); // columna O = Id
  var filaEncontrada = -1;
  for (var i = 0; i < ids.length; i++) {
    if (String(ids[i][0]) === String(data.id)) { filaEncontrada = i + 2; break; }
  }
  if (filaEncontrada === -1) throw new Error('No se encontró el evento ' + data.id);

  var idxCantidad = EVENTOS_HEADERS.indexOf('Reportes_Cantidad') + 1;
  var idxTokens = EVENTOS_HEADERS.indexOf('Reportes_Tokens') + 1;
  var idxMotivos = EVENTOS_HEADERS.indexOf('Reportes_Motivos') + 1;
  var token = String(data.token).trim();

  var tokens = String(sheet.getRange(filaEncontrada, idxTokens).getValue() || '')
    .split(';').map(function(t) { return t.trim(); }).filter(function(t) { return t; });
  if (tokens.indexOf(token) !== -1) {
    return data.id; // ya contado desde este navegador, no es error
  }
  tokens.push(token);

  var motivoTexto = data.motivo;
  if (data.motivo === 'Otro' && data.comentario) {
    motivoTexto += ' (' + String(data.comentario).trim().substring(0, 300) + ')';
  }
  var motivos = String(sheet.getRange(filaEncontrada, idxMotivos).getValue() || '')
    .split(';').map(function(m) { return m.trim(); }).filter(function(m) { return m; });
  motivos.push(motivoTexto);

  sheet.getRange(filaEncontrada, idxCantidad).setNumberFormat('@').setValue(String(tokens.length));
  sheet.getRange(filaEncontrada, idxTokens).setNumberFormat('@').setValue(tokens.join('; '));
  sheet.getRange(filaEncontrada, idxMotivos).setNumberFormat('@').setValue(motivos.join('; '));

  // Suspender justo al llegar al umbral (no de nuevo en cada reporte
  // siguiente, por si se sigue acumulando sin que nadie lo revise aún).
  if (tokens.length === UMBRAL_REPORTES_SUSPENSION) {
    var descActual = String(sheet.getRange(filaEncontrada, 9).getValue() || ''); // columna I = Descripción
    var nombreEvento = String(sheet.getRange(filaEncontrada, 2).getValue() || '(sin nombre)');
    var nota = '⚠️ Reportado ' + tokens.length + ' veces — ' + motivos.join('; ') + '\n\n';
    sheet.getRange(filaEncontrada, 9).setNumberFormat('@').setValue(nota + descActual);
    sheet.getRange(filaEncontrada, 1).setNumberFormat('@').setValue('false'); // Activo
    sheet.getRange(filaEncontrada, 17).setNumberFormat('@').setValue('pendiente_confirmacion'); // Estado

    // notificarPendientes() solo mira filas nuevas desde la última corrida
    // (pensado para altas, no para un evento viejo que recién ahora pasa a
    // pendiente) — así que este aviso va directo, no por ese mecanismo.
    MailApp.sendEmail({
      to: MAIL_REVISION,
      subject: 'hayminga — evento reportado 3 veces: ' + nombreEvento,
      body: '"' + nombreEvento + '" recibió 3 reportes y se suspendió automáticamente.\n\n' +
        'Motivos:\n' + motivos.map(function(m) { return '• ' + m; }).join('\n') +
        '\n\nRevisalo acá: https://hayminga.org/?pendientes'
    });
  }

  return data.id;
}


// ---- Aviso de evento publicado al organizador (vía email) ----

// Llamada por src/hiker_pipeline.py cuando encuentra un email público en
// el perfil de Instagram que originó el evento — el evento ya se publicó
// directo (confianza suficiente: cuenta con email de contacto público),
// esto es solo el aviso + los dos CTA que importan (ver ROADMAP.md,
// 09/2026). No hay nada que confirmar/rechazar por click — si algo está
// mal, el organizador responde el mail y se corrige a mano; probamos así
// primero antes de construir un link de edición. Mismo secreto que
// "subir_imagen": es solo para el pipeline, no para el público.
function avisarEventoPublicado_(data) {
  var secreto = PropertiesService.getScriptProperties().getProperty('SUBIR_IMAGEN_SECRETO');
  if (!secreto || data.secreto !== secreto) {
    throw new Error('Secreto inválido');
  }
  if (!data.email) {
    throw new Error('Falta email');
  }

  var nombre = data.nombre || 'tu evento';
  var partes = [
    'Hola!\n\n' +
    'Vimos que organizás "' + nombre + '" y ya lo sumamos a hayminga.org, ' +
    'el portal de eventos de bioconstrucción en Argentina:\n\n' +
    'https://hayminga.org\n\n' +
    '¿Algún cambio? Respondé este mail y lo vemos.',
  ];

  // Si el email ya está en el Directorio no tiene sentido invitarlo de
  // nuevo (el pipeline lo resuelve antes de llamar acá, ver
  // cargar_emails_directorio en sheets.py — ROADMAP.md 14/09).
  if (!data.yaEnDirectorio) {
    partes.push(
      'Te invitamos a sumarte al Directorio de profesionales de hayminga.org. ' +
      'Te lleva menos de 90 segundos, es gratis, y es donde la gente busca a ' +
      'quién contratar para su próxima obra — quincheros, terminaciones, ' +
      'estufas, lo que hagas. Publicar un evento te suma visibilidad por una ' +
      'semana; el Directorio te deja encontrable todo el año.\n\n' +
      'Hacé clic para darte de alta:\n\n' +
      'https://hayminga.org?directorio=1'
    );
  }

  // Si el post ya taggeaba a @hayminga o #hayminga se lo agradecemos en vez
  // de pedírselo — pedir algo que ya hizo suena a que no lo vimos.
  partes.push(
    data.yaTaggeado
      ? 'Gracias por taggearnos — así lo encontramos solos, sin que tengas que avisarnos.'
      : 'Para tu próximo evento, no te olvides de usar @hayminga en el post — ' +
        'eso nos permite automatizar la importación y te asegura que lo ' +
        'publicamos rápidamente.'
  );

  partes.push('— hayminga.org');

  MailApp.sendEmail({
    to: data.email,
    subject: '"' + nombre + '" ya está en hayminga.org',
    body: partes.join('\n\n'),
  });

  return true;
}


/**
 * Corré esta función UNA VEZ desde el editor para instalar el trigger
 * periódico que manda el mail de "eventos pendientes de revisión". Se
 * puede volver a correr sin problema (borra el trigger viejo primero).
 */
function configurarTriggerNotificaciones() {
  ScriptApp.getProjectTriggers().forEach(function(t) {
    if (t.getHandlerFunction() === 'notificarPendientes') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('notificarPendientes').timeBased().everyMinutes(30).create();
}

function notificarPendientes() {
  if (!REVISION_MANUAL) return;
  var ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  var sheet = ss.getSheetByName(EVENTOS_SHEET_NAME);
  var props = PropertiesService.getScriptProperties();
  var desde = Number(props.getProperty('ultima_fila_notificada_pendientes') || 1) + 1;
  var ultimaFila = sheet.getLastRow();
  if (desde > ultimaFila) return;

  var filas = sheet.getRange(desde, 1, ultimaFila - desde + 1, 17).getValues(); // hasta columna Q = Estado
  var pendientes = [];
  filas.forEach(function(row) {
    if (row[16] === 'pendiente_confirmacion') pendientes.push(row[1]); // columna B = Nombre
  });
  props.setProperty('ultima_fila_notificada_pendientes', String(ultimaFila));
  if (pendientes.length === 0) return;

  var lista = pendientes.map(function(n) { return '• ' + (n || '(sin nombre)'); }).join('\n');
  MailApp.sendEmail({
    to: MAIL_REVISION,
    subject: 'hayminga — ' + pendientes.length + ' evento(s) para revisar',
    body: 'Nuevos eventos pendientes de confirmación:\n\n' + lista +
      '\n\nRevisalos acá: https://hayminga.org/?pendientes'
  });
}


/**
 * Relay del resumen semanal al Directorio por mail (07/10, ver
 * ROADMAP.md). Antes esta función recalculaba los próximos eventos y
 * parseaba Fecha_Inicio ella misma (`proximosEventosActivos_` +
 * `parsearFechaDDMMYYYY_`) — una segunda copia de la misma lógica que
 * `enviar_resumen_telegram.py`, y las dos copias se desincronizaron sin
 * que nadie lo notara: esta solo entendía fechas DD/MM/YYYY, pero Python
 * escribe Fecha_Inicio en ISO desde hace semanas, así que el mail del
 * Directorio venía vacío de eventos reales mientras Telegram los
 * mostraba bien. Ahora Python (única fuente de verdad del texto) llama
 * a esta acción con el mismo texto que ya mandó a Telegram — Code.gs
 * solo lee la lista de consentimiento y manda, no vuelve a calcular
 * nada. Ya no hace falta el trigger semanal propio (`configurarTrigger
 * ResumenSemanal`, borrado): el cron de GitHub Actions
 * (enviar-resumen.yml, martes 09:00 ARG) dispara los dos envíos juntos.
 * Mismo secreto que "subir_imagen"/"avisar_evento_publicado": es solo
 * para el pipeline, no para el público.
 */
function enviarResumenDirectorio_(data) {
  var secreto = PropertiesService.getScriptProperties().getProperty('SUBIR_IMAGEN_SECRETO');
  if (!secreto || data.secreto !== secreto) {
    throw new Error('Secreto inválido');
  }
  if (!data.texto) {
    throw new Error('Falta texto');
  }

  var ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  var dirSheet = ss.getSheetByName(DIRECTORIO_SHEET_NAME);
  if (!dirSheet || dirSheet.getLastRow() < 2) return 0;
  // Columnas F..J = Email .. RecibeNovedades. Se respeta la baja: solo un
  // "false" explicito excluye, asi las filas viejas (anteriores a que la
  // columna existiera, con la celda vacia) siguen recibiendo como antes.
  var emails = dirSheet.getRange(2, 6, dirSheet.getLastRow() - 1, 5).getValues()
    .filter(function(r) { return String(r[4] || '').trim().toLowerCase() !== 'false'; })
    .map(function(r) { return String(r[0] || '').trim(); })
    .filter(function(e) { return e; });
  if (emails.length === 0) return 0;

  var asunto = data.asunto || 'Novedades de hayminga.org';
  emails.forEach(function(email) {
    MailApp.sendEmail({ to: email, subject: asunto, body: data.texto });
  });
  return emails.length;
}


/**
 * Pide a cada persona del Directorio que ayude a sumar más gente —
 * "crecer en profesionales" (31/10/2026, ver ROADMAP.md). A diferencia
 * de enviarResumenDirectorio_, manda a TODOS sin filtrar por
 * RecibeNovedades: decisión explícita del mantenedor, esto no es
 * "novedades", es un pedido puntual de ayuda. Para no repetirle el
 * mismo pedido a la misma persona en corridas futuras, guarda la
 * fecha del envío en UltimoPedidoReferido y saltea a quien ya se le
 * pidió hace menos de MESES_COOLDOWN_REFERIDO. Un solo GET + como
 * mucho un SET para toda la columna (no uno por fila).
 */
var MESES_COOLDOWN_REFERIDO = 2;

function pedirReferidoDirectorio_(data) {
  var secreto = PropertiesService.getScriptProperties().getProperty('SUBIR_IMAGEN_SECRETO');
  if (!secreto || data.secreto !== secreto) {
    throw new Error('Secreto inválido');
  }
  if (!data.texto) {
    throw new Error('Falta texto');
  }

  var sheet = getOrCreateSheetWithHeaders_(DIRECTORIO_SHEET_NAME, DIRECTORIO_HEADERS);
  if (sheet.getLastRow() < 2) return 0;

  var idxEmail = DIRECTORIO_HEADERS.indexOf('Email');
  var idxUltimo = DIRECTORIO_HEADERS.indexOf('UltimoPedidoReferido');
  var nFilas = sheet.getLastRow() - 1;
  var filas = sheet.getRange(2, 1, nFilas, DIRECTORIO_HEADERS.length).getValues();

  var hoy = new Date();
  var limite = new Date(hoy.getFullYear(), hoy.getMonth() - MESES_COOLDOWN_REFERIDO, hoy.getDate());
  var hoyStr = Utilities.formatDate(hoy, Session.getScriptTimeZone(), 'yyyy-MM-dd');
  var asunto = data.asunto || 'hayminga.org';

  var columnaActualizada = filas.map(function(fila) { return [fila[idxUltimo]]; });
  var enviados = 0;

  for (var i = 0; i < filas.length; i++) {
    var email = String(filas[i][idxEmail] || '').trim();
    if (!email) continue;
    var ultimoStr = String(filas[i][idxUltimo] || '').trim();
    if (ultimoStr) {
      var ultimo = new Date(ultimoStr);
      if (!isNaN(ultimo.getTime()) && ultimo > limite) continue; // ya se le pidió hace poco
    }
    MailApp.sendEmail({ to: email, subject: asunto, body: data.texto });
    columnaActualizada[i] = [hoyStr];
    enviados++;
  }

  if (enviados > 0) {
    sheet.getRange(2, idxUltimo + 1, nFilas, 1).setValues(columnaActualizada);
  }
  return enviados;
}


/**
 * Relay puro: manda el mismo texto a una lista de emails que Python ya
 * calculó (filtrado, dedup contra el Directorio y registro de "ya se
 * le pidió" — ver pedir_referido_cuentas_instagram.py). A diferencia
 * de pedirReferidoDirectorio_/enviarResumenDirectorio_, esta acción no
 * lee ni escribe ninguna hoja: Python ya tiene todo lo que necesita
 * (CuentasIds es de Python, ver CLAUDE.md) y solo le pide a Code.gs
 * que mande, porque MailApp no existe del lado de Python. Mismo
 * secreto que el resto de las acciones del pipeline.
 */
function enviarMailLista_(data) {
  var secreto = PropertiesService.getScriptProperties().getProperty('SUBIR_IMAGEN_SECRETO');
  if (!secreto || data.secreto !== secreto) {
    throw new Error('Secreto inválido');
  }
  if (!data.texto || !data.emails || !data.emails.length) {
    throw new Error('Falta texto o emails');
  }

  var asunto = data.asunto || 'hayminga.org';
  var enviados = 0;
  data.emails.forEach(function(email) {
    email = String(email || '').trim();
    if (!email) return;
    MailApp.sendEmail({ to: email, subject: asunto, body: data.texto });
    enviados++;
  });
  return enviados;
}


function normalizarFecha_(fechaStr) {
  // el <input type="date"> del form manda YYYY-MM-DD; el resto del
  // pipeline (Python + frontend) usa DD/MM/YYYY para Fecha_Inicio/Fecha_Fin
  var m = String(fechaStr).match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return fechaStr;
  return m[3] + '/' + m[2] + '/' + m[1];
}


function revisarBandeja() {
  var label = getOrCreateLabel_(GMAIL_LABEL_PROCESADO);
  var query = 'subject:' + SUBJECT_TAG + ' newer_than:' + DIAS_ATRAS_MAX + 'd -label:' + GMAIL_LABEL_PROCESADO;
  var threads = GmailApp.search(query, 0, 20);

  if (threads.length === 0) {
    Logger.log('Sin mails nuevos de eventos.');
    return;
  }

  var folder = getOrCreateFolder_(DRIVE_FOLDER_NAME);
  var sheet  = getOrCreateSheetWithHeaders_(QUEUE_SHEET_NAME, QUEUE_HEADERS);

  threads.forEach(function (thread) {
    var messages = thread.getMessages();
    var msg = messages[messages.length - 1]; // el más reciente del hilo

    try {
      procesarMensaje_(msg, folder, sheet);
    } catch (e) {
      Logger.log('Error procesando mensaje "' + msg.getSubject() + '": ' + e);
    } finally {
      // se marca igual para no reintentar en loop si algo falla siempre
      thread.addLabel(label);
    }
  });
}


function procesarMensaje_(msg, folder, sheet) {
  var attachments = msg.getAttachments();
  var imagen = attachments.filter(function (a) {
    return a.getContentType().indexOf('image/') === 0;
  })[0];

  var remitente = msg.getFrom().replace(/.*<(.+)>.*/, '$1'); // "Nombre <mail>" -> "mail"
  var asunto    = msg.getSubject();
  var cuerpo    = msg.getPlainBody().substring(0, 2000);

  // Si no viene el flyer adjunto, alcanza con que el cuerpo tenga un link
  // (ej. alguien reenvía el post de Instagram): el pipeline de Python baja
  // la imagen del post automáticamente a partir de ese link.
  if (!imagen && !/https?:\/\/\S+/.test(cuerpo)) {
    Logger.log('Mail "' + asunto + '" sin imagen adjunta ni link, se ignora.');
    return;
  }

  var driveUrl = '';
  if (imagen) {
    var file = folder.createFile(imagen);
    file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
    driveUrl = 'https://drive.google.com/thumbnail?id=' + file.getId() + '&sz=w1000';
  }

  var codigo = extraerCodigo_(asunto + ' ' + cuerpo);

  appendRowComoTexto_(sheet, [
    new Date(),
    remitente,
    asunto,
    codigo,
    cuerpo,
    driveUrl,
    '', // Procesado — lo completa el pipeline de Python
  ], [1]); // columna 1 = Timestamp, es un Date de verdad

  Logger.log('Encolado: ' + asunto + ' (' + remitente + ')');
}


function extraerCodigo_(texto) {
  var m = texto.match(/c[oó]digo[:\s]+([a-zA-Z0-9]+)/i);
  return m ? m[1] : '';
}


function getOrCreateFolder_(name) {
  var folders = DriveApp.getFoldersByName(name);
  return folders.hasNext() ? folders.next() : DriveApp.createFolder(name);
}


function getOrCreateLabel_(name) {
  return GmailApp.getUserLabelByName(name) || GmailApp.createLabel(name);
}
