# Festival DeBarro Pisado

Página de venta de entradas del festival del 6 y 7 de marzo de 2027 en Las Tierras de Avalon, Canning. En vivo en https://hayminga.org/debarropisado/. Es independiente del resto de hayminga: no usa el importador ni la planilla de eventos.

**Objetivo:** vender entradas para los dos días.

## Archivos

| Archivo | Qué es |
|---|---|
| `index.html` | Toda la página: HTML, CSS y JS a mano, sin build |
| `assets/flyer.jpg` | Flyer oficial. De ahí salen el título y los colores |
| `assets/img/` | Imágenes generadas por código, ninguna es foto |
| `apps-script/Reservas.gs` | Espejo del script que guarda las reservas. Los cambios se implementan a mano en script.google.com |
| `herramientas/` | Generadores de imágenes y pruebas |

## Reglas

- Mostrar capturas antes de publicar. Se publica llevando el cambio a `main`, solo con el OK del mantenedor cada vez. Los scripts y la documentación, que no cambian la página, se suben a `main` sin preguntar, para que el repo esté siempre al día.
- No inventar datos: artistas, instructores, horarios, servicios del predio, política de lluvia. Si falta, se pregunta. Nada de fotos de stock.
- **Tono de festival, no de capacitación.** La noche de música y fogón va antes que el detalle de los talleres. La lista de actividades de colores sigue el orden que pidió Maxi, con Talleres primero. Una versión anterior abría con "aprender a construir" y dedicaba tres pantallas de celular a las técnicas: el organizador la leyó como un curso.
- Pedidos del organizador: "Primera edición" chico arriba del título; estacionamiento gratis bien visible; compra directa, sin hablar de reservas; los botones dicen "Quiero mi entrada"; sin precio en la portada; `Organizan` al pie con las tres cuentas. Sin cantidad de seguidores, sin "cupos limitados", sin párrafo largo en la portada, sin logo de debarro.com.
- Sin emojis. Botones terracota `#c8432b` con texto blanco (contraste 4,9:1); el naranja queda para la franja de la oferta.

## Precios y pagos

Hay un solo precio, el de la primera preventa (definido por Maxi el 25/12/2026): General $80.000, con acampe $100.000, menores de 12 $50.000. No tiene fecha de cierre ni precio siguiente definidos. Se reemplazó la escalera de enero, febrero y marzo: no volver a mostrar precios tachados, ahorro ni aumentos futuros.

Los montos están en `PRECIOS`, dentro de `index.html`. Alias, titular, WhatsApp y links (`LinkMP_General`, `LinkMP_ConAcampe`, `LinkMP_Menor`) salen de la pestaña `Sheet1` de la planilla de parámetros (`PARAMS_URL`): se cambian ahí y la página los toma sin volver a publicar. Cada link cobra un monto fijo: precio y link se cambian juntos.

**Circuito:** la persona completa el formulario, los datos quedan en la pestaña `Reservas`, aparece el paso de pago (Mercado Pago o transferencia) y después el botón que manda el comprobante a Maxi por WhatsApp. El formulario va primero para no perder los datos de quien paga. La página no puede saber si alguien pagó. Como el link cobra una sola entrada, con más de una se avisa que hay que repetir el pago o transferir el total. El email automático lo manda `Reservas.gs`.

**Pestaña `Reservas`** (el orden de columnas importa, el script agrega filas por posición; las columnas nuevas van al final):

`Fecha, Nombre, Apellido, Email, Telefono, TipoEntrada, Cantidad, Estado, Valor, Total, AvisoEmail`

- La página manda el tipo con el precio, `General ($80.000)`, y el script lo separa: `TipoEntrada` queda en `General`, `Valor` es el precio de una entrada y `Total` es valor por cantidad, los dos como número para poder sumar.
- `Estado` entra como `Pendiente de pago`. Maxi lo pasa a mano a `Pagado`, escrito siempre igual, porque los totales se calculan con ese texto: `=SUMIF(Reservas!H:H,"Pagado",Reservas!J:J)`.

- `AvisoEmail` dice `Enviado` o el error. Si falta el permiso de envío, se arregla ejecutando `probarEmail` desde el editor con la cuenta que implementó el script. Está vacío en las filas anteriores al 26/12/2026.

**Actualizar el script:** pegar `Reservas.gs` en Apps Script y después Implementar → Gestionar implementaciones → editar → Nueva versión, que conserva la URL. Puede tardar cerca de un minuto en activarse. Para saber qué versión responde sin crear filas ni mandar emails, mandar un POST con el cuerpo `null` a `RESERVAS_URL`: el error dice en qué línea falló y se compara con el archivo.

## Probar

```bash
node herramientas/probar.js                                       # copia local
node herramientas/probar.js https://hayminga.org/debarropisado/   # publicada
node herramientas/probar.js local /tmp/capturas                   # además guarda capturas
```

Revisa el diseño en 5 tamaños, los precios, el formulario, los links y el paso de pago. Intercepta los envíos, así que no escribe reservas ni abre pagos. **No probar el formulario a mano en la página publicada: escribe una fila real.** Si cambian los precios, hay que actualizar también `PRECIOS` en `probar.js`.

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
