# Festival DeBarro Pisado

Página de venta de entradas del festival del sábado 6 de marzo de 2027, de 11 a 23 hs, en Las Tierras de Avalon, Canning. En vivo en https://hayminga.org/debarropisado/. Es independiente del resto de hayminga: no usa el importador ni la planilla de eventos.

**Objetivo:** vender 400 entradas.

Hasta el 31/12/2026 el festival era de dos días. Maxi lo pasó a uno: el domingo 7 queda solo para quienes compran la entrada Extendida con acampe (desayuno, clase de yoga y vivencia en Avalon, hasta el mediodía).

## Archivos

| Archivo | Qué es |
|---|---|
| `index.html` | Toda la página: HTML, CSS y JS a mano, sin build |
| `assets/flyer.jpg` | Flyer oficial, el del 31/12/2026. El título y los colores salen del primero, `herramientas/flyer-titulo.jpg` |
| `assets/img/` | Imágenes generadas por código, ninguna es foto |
| `assets/fotos/` | Fotos reales del predio, enviadas el 31/12/2026. Cada una tiene su versión chica (`-m`) para la galería. Al sumar una, reexportarla a WebP para achicarla y sacarle la ubicación |
| `apps-script/Reservas.gs` | Espejo del script que guarda las reservas. Los cambios se implementan a mano en script.google.com |
| `herramientas/` | Generadores de imágenes y pruebas |

## Reglas

- Mostrar capturas antes de publicar. Se publica llevando el cambio a `main`, solo con el OK del mantenedor cada vez. Los scripts y la documentación, que no cambian la página, se suben a `main` sin preguntar, para que el repo esté siempre al día.
- No inventar datos: artistas, instructores, horarios, servicios del predio, política de lluvia. Si falta, se pregunta. Nada de fotos de stock.
- **Tono de festival, no de capacitación.** La noche de música y fogón va antes que el detalle de los talleres. La lista de actividades de colores sigue el orden que pidió Maxi, con Talleres primero. Una versión anterior abría con "aprender a construir" y dedicaba tres pantallas de celular a las técnicas: el organizador la leyó como un curso.
- Pedidos del organizador: "Primera edición" chico arriba del título; estacionamiento gratis bien visible; compra directa, sin hablar de reservas; los botones dicen "Quiero mi entrada"; sin precio en la portada; `Organizan` al pie con las tres cuentas. Sin cantidad de seguidores, sin "cupos limitados", sin párrafo largo en la portada, sin logo de debarro.com.
- Sin emojis. Botones terracota `#c8432b` con texto blanco (contraste 4,9:1); el naranja queda para la franja de la oferta.

## Precios y pagos

Hay un solo precio, el de la primera preventa (definido por Maxi): General $80.000, Extendida con acampe $100.000 (Maxi la bajó de $120.000 el 2/1/2027), menores de 12 $50.000, acampen o no. No tiene fecha de cierre ni precio siguiente definidos. Se reemplazó la escalera de enero, febrero y marzo: no volver a mostrar precios tachados, ahorro ni aumentos futuros.

**Se cobra solo por transferencia**, decidido el 31/12/2026: los links de Mercado Pago tienen mucha comisión. Se sacaron de la página y de la planilla. Talo queda como opción para automatizar más adelante.

Los montos (`PRECIOS`) y el alias, titular y WhatsApp (`CONFIG`) están al final de `index.html`. Cambiarlos requiere publicar. El script del email usa otra copia, en la pestaña `Sheet1` de la planilla (`Alias`, `Titular`, `WhatsApp`): **hay que cambiar los dos lados**.

La página no lee la planilla. Antes la leía y por eso estaba compartida con cualquiera que tuviera el link, con lo que los datos de los compradores quedaban a la vista. La planilla va restringida a los organizadores: no volver a leerla desde la página.

**Circuito:** la persona completa el formulario, los datos quedan en la pestaña `Reservas`, aparece el alias con el total a transferir y después el botón que manda el comprobante a Maxi por WhatsApp. El formulario va primero para no perder los datos de quien paga. La página no puede saber si alguien pagó. El email automático lo manda `Reservas.gs`.

**Pestaña `Reservas`:** una fila por compra, con la fecha y hora de cada paso. Es el registro del proceso: las compras se cancelan, no se borran. El script busca las columnas por su título, así que se pueden mover pero no renombrar.

| Columna | Qué guarda | Quién la llena |
|---|---|---|
| `Fecha` a `Telefono` | Cuándo completó el formulario y sus datos | Script |
| `TipoEntrada`, `Cantidad`, `Valor`, `Total` | La página manda `General ($80.000)` y el script lo separa. `Valor` y `Total` son números | Script |
| `Estado` | Lista: `Pendiente de pago`, `Pagado`, `Cancelado` | Maxi |
| `AvisoEmail` | `Enviado` o el error. Si falta permiso, ejecutar `probarEmail` con la cuenta que implementó el script | Script |
| `Codigo` | `DP-` y 5 caracteres. Lo genera la página y va en el WhatsApp y el email | Script |
| `MedioPago`, `FechaPago` | Cuándo copió el alias. No prueba que haya pagado | Script |
| `FechaComprobante` | Cuándo tocó "Mandar comprobante" | Script |
| `FechaConfirmacion`, `FechaCancelacion` | Cuándo se cambió el `Estado`. Si vuelve a pendiente, se vacían | Script (`onEdit`) |
| `Notas` | Libre | Maxi |

Cada fecha es la última. El detalle de las correcciones queda en el historial de versiones de Google Sheets. `onEdit` solo se dispara con ediciones a mano, no con cambios hechos por API.

Total cobrado: `=SUMIF(Reservas!H:H,"Pagado",Reservas!J:J)`.

**Actualizar el script:** pegar `Reservas.gs` en Apps Script y después Implementar → Gestionar implementaciones → editar → Nueva versión, que conserva la URL. Puede tardar cerca de un minuto en activarse. Para saber qué versión responde sin crear filas ni mandar emails, abrir `RESERVAS_URL` en el navegador: la versión del 26/12/2026 en adelante responde `{"ok":false}`; las anteriores, que falta `doGet`.

## Probar

```bash
node herramientas/probar.js                                       # copia local
node herramientas/probar.js https://hayminga.org/debarropisado/   # publicada
node herramientas/probar.js local /tmp/capturas                   # además guarda capturas
```

Revisa el diseño en 5 tamaños, los precios, el formulario, los links y el paso de pago. Intercepta los envíos, así que no escribe reservas ni abre pagos. **No probar el formulario a mano en la página publicada: escribe una fila real.** Si cambian los precios, hay que actualizar también los datos de `probar.js`.

## Imágenes

```bash
cd herramientas && pip install -r requirements.txt
python3 armar.py                    # genera todo y lo compara con lo publicado
python3 armar.py noche              # solo una
python3 armar.py noche --escribir   # además la copia a assets/img
```

La semilla es fija: sin cambios en el código, las 13 imágenes salen idénticas a las publicadas (con otras versiones de las librerías puede variar algún byte).

- `texturas.py`: las seis técnicas y los muros de tierra (`tierra.webp`, `capas.webp`, `capas-m.webp`).
- `noche.py`: la escena del fogón.
- `titulo.py`: vectoriza el título desde el flyer.
