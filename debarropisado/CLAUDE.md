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

- Mostrar capturas antes de publicar. Se publica llevando el cambio a `main`, solo con el OK del mantenedor cada vez.
- No inventar datos: artistas, instructores, horarios, servicios del predio, política de lluvia. Si falta, se pregunta. Nada de fotos de stock.
- **Tono de festival, no de capacitación.** Primero lo que se vive (música, fogón, feria), después los talleres. Una versión anterior abría con "aprender a construir" y dedicaba tres pantallas de celular a las técnicas: el organizador la leyó como un curso.
- Pedidos del organizador: "Primera edición" chico arriba del título; estacionamiento gratis bien visible; compra directa, sin hablar de reservas; `Organizan` al pie con las tres cuentas. Sin cantidad de seguidores, sin "cupos limitados", sin párrafo largo en la portada, sin logo de debarro.com.
- Sin emojis. Botones terracota `#c8432b` con texto blanco (contraste 4,9:1); el naranja queda para la franja de la oferta.

## Precios y pagos

Los precios y las fechas de cambio están en `ETAPAS`, dentro de `index.html`. Cambian solos según la fecha:

| Etapa | General | Con acampe | Menor de 12 | Links en la planilla |
|---|---|---|---|---|
| Hasta el 31 de enero | $70.000 | $90.000 | $45.000 | `LinkMP_*_Enero` |
| Febrero | $80.000 | $100.000 | $50.000 | `LinkMP_*` (sin sufijo) |
| Marzo | $90.000 | $110.000 | $55.000 | `LinkMP_*_Marzo` |

`*` es `General`, `ConAcampe` o `Menor`. Alias, titular, WhatsApp y links salen de la pestaña `Sheet1` de la planilla de parámetros (`PARAMS_URL` en `index.html`): se cambian ahí y la página los toma sin volver a publicar.

Cada link de Mercado Pago cobra un monto fijo, por eso cada etapa necesita los suyos. Si faltan los de enero, se usan los de febrero, cada botón dice cuánto cobra y un aviso aclara que el precio de enero es por transferencia. Si faltan los de marzo, el botón lleva al formulario de transferencia.

Se eligió una sola franja de "compra anticipada" en vez de una escalera con los tres precios: con las tres tarjetas de entradas al lado, era demasiado.

## Probar

```bash
node herramientas/probar.js                                       # copia local
node herramientas/probar.js https://hayminga.org/debarropisado/   # publicada
node herramientas/probar.js local /tmp/capturas                   # además guarda capturas
```

Revisa el diseño en 5 tamaños, los precios a cada lado de los cambios de fecha, los links y el formulario. Intercepta los envíos, así que no escribe reservas ni abre pagos. **No probar el formulario a mano en la página publicada: escribe una fila real.** Si cambian los precios, hay que actualizar también `ETAPAS` en `probar.js`.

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
