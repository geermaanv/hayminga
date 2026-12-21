import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from google.genai import types

os.environ.setdefault("GOOGLE_SPREADSHEET_ID", "test-sheet")

from src import email_intake, processor, sheets


class ProcessorTests(unittest.TestCase):
    def test_source_match_requires_specific_name_and_corroboration(self):
        event = {
            "nombre": "Taller de Permacultura y Sustentación en Crotto",
            "fecha_inicio_iso": "2026-07-25",
            "direccion": "Museo Comunitario Municipal Crotto",
            "provincia": "Buenos Aires",
            "organizador": "Proyecto Sierra Morena",
        }

        self.assertTrue(processor.source_matches_event(
            event,
            "Taller de Permacultura y Sustentación en Crotto. "
            "25 de julio, Museo Comunitario Municipal Crotto.",
        ))
        self.assertFalse(processor.source_matches_event(
            event,
            "Instalación y manejo de sistema de agromonte en La Pituca, "
            "22 de julio.",
        ))

    def test_parse_json_recovers_object_surrounded_by_claude_explanation(self):
        raw = (
            "# Análisis del flyer\n"
            "```json\n"
            '{"es_evento": true, "nombre": "Taller de barro"}'
            "\n```\nLa fecha fue leída de la imagen."
        )

        parsed = processor._parse_json_evento(raw, Path("flyer.jpg"))

        self.assertEqual(parsed["nombre"], "Taller de barro")

    def test_parse_json_does_not_accept_truncated_object(self):
        processor._batch_state["last_failure_reason"] = ""

        parsed = processor._parse_json_evento(
            '{"es_evento": true, "nombre": "Taller"',
            Path("flyer.jpg"),
        )

        self.assertIsNone(parsed)
        self.assertEqual(
            processor._batch_state["last_failure_reason"],
            "json_invalido",
        )

    def setUp(self):
        processor._batch_state.update({
            "gemini_exhausted": False,
            "claude_exhausted": False,
            "claude_calls": 0,
            "last_failure_reason": "",
        })

    def test_event_schema_is_accepted_by_installed_google_sdk(self):
        schema = types.Schema.model_validate(processor.EVENT_SCHEMA)
        self.assertEqual(schema.type, types.Type.OBJECT)
        serialized = schema.model_dump(by_alias=True, exclude_none=True)
        self.assertNotIn("additionalProperties", serialized)
        self.assertNotIn("additional_properties", serialized)

    def test_read_image_detects_real_mime_instead_of_file_extension(self):
        with tempfile.NamedTemporaryFile(suffix=".jpg") as image:
            Path(image.name).write_bytes(b"\x89PNG\r\n\x1a\nfake")
            _, media_type = processor.read_image(Path(image.name))
        self.assertEqual(media_type, "image/png")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("src.processor.genai.Client")
    def test_gemini_uses_stable_low_cost_model_with_minimal_thinking(self, client_class):
        response = Mock()
        response.text = '{"es_evento":false}'
        response.candidates = []
        client_class.return_value.models.generate_content.return_value = response

        raw = processor._call_gemini(b"image", "image/jpeg", "extraer")

        self.assertEqual(raw, '{"es_evento":false}')
        call = client_class.return_value.models.generate_content.call_args
        self.assertEqual(call.kwargs["model"], "gemini-3.5-flash-lite")
        config = call.kwargs["config"]
        self.assertEqual(config.thinking_config.thinking_level.value, "MINIMAL")
        self.assertIsNone(config.temperature)
        self.assertEqual(config.max_output_tokens, 2048)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("src.processor.genai.Client")
    def test_gemini_records_max_tokens_truncation(self, client_class):
        response = Mock()
        response.text = '{"es_evento":true'
        candidate = Mock()
        candidate.finish_reason.value = "MAX_TOKENS"
        response.candidates = [candidate]
        client_class.return_value.models.generate_content.return_value = response

        processor._call_gemini(b"image", "image/jpeg", "extraer")

        self.assertEqual(
            processor._batch_state["last_failure_reason"],
            "json_truncado",
        )

    @patch("src.processor._get_raw_json", return_value='{"es_evento":true')
    def test_invalid_json_is_queued_with_specific_reason(self, get_raw_json):
        store = Mock()
        metadata = {
            "_candidate_row": 2,
            "_candidate_attempts": 0,
            "hash": "hash",
        }
        with tempfile.NamedTemporaryFile(suffix=".jpg") as image:
            Path(image.name).write_bytes(b"fake-image")
            events = processor.process_batch(
                [(Path(image.name), metadata)],
                candidate_store=store,
            )

        self.assertEqual(events, [])
        retry_call = store.update.call_args_list[-1]
        self.assertEqual(retry_call.kwargs["status"], "reintentar")
        self.assertEqual(retry_call.kwargs["reason"], "json_invalido")

    @patch.dict(os.environ, {"MAX_CLAUDE_CALLS_PER_RUN": "1"})
    @patch("src.processor._call_claude")
    def test_claude_call_limit_prevents_unbounded_fallback_cost(self, call_claude):
        processor._batch_state.update({
            "gemini_exhausted": True,
            "claude_exhausted": False,
            "claude_calls": 1,
        })

        raw = processor._get_raw_json(
            Path("image.jpg"),
            b"image",
            "image/jpeg",
            "extraer",
        )

        self.assertIsNone(raw)
        self.assertTrue(processor._batch_state["claude_exhausted"])
        call_claude.assert_not_called()

    def test_validate_event_calculates_active_and_normalizes_province(self):
        event = processor.validate_event_data(
            {
                "nombre": "Taller de adobe",
                "fecha_inicio": "27/07/2026",
                "fecha_fin": None,
                "provincia": "cordoba",
                "pais": None,
                "confianza": "alta",
            },
            today=date(2026, 7, 27),
        )

        self.assertTrue(event["activo"])
        self.assertEqual(event["provincia"], "Córdoba")
        self.assertEqual(event["pais"], "Argentina")
        self.assertEqual(event["fecha_inicio_iso"], "2026-07-27")

    def test_validate_event_detects_foreign_country_when_model_left_it_empty(self):
        # Caso real: un evento en CDMX con `pais` vacío (el modelo no lo
        # infirió) pasaba el filtro de hiker_pipeline.py que solo descarta
        # cuando `pais` está explícitamente seteado y no es Argentina.
        event = processor.validate_event_data(
            {
                "nombre": "Taller de bioconstrucción",
                "fecha_inicio": "27/07/2026",
                "provincia": None,
                "direccion": "Barrio de Coyoacán, Ciudad de México",
                "pais": None,
                "confianza": "alta",
            },
            today=date(2026, 7, 20),
        )

        self.assertEqual(event["pais"], "México")
        self.assertFalse(event["activo"])

    def test_validate_event_detects_country_name_in_direccion(self):
        event = processor.validate_event_data(
            {"nombre": "Curso", "fecha_inicio": "10/08/2026",
             "provincia": None, "direccion": "Finca rural, Colombia", "pais": None},
            today=date(2026, 7, 20),
        )
        self.assertEqual(event["pais"], "Colombia")

    def test_validate_event_does_not_flag_argentina_events_as_foreign(self):
        # El caso que más importa no romper: un evento real de Argentina no
        # debe quedar marcado como extranjero por una coincidencia de texto.
        # Santiago del Estero es justamente el caso adversarial (contiene
        # "Santiago", una de las ciudades ambiguas que la heurística evita
        # a propósito por esto mismo).
        event = processor.validate_event_data(
            {
                "nombre": "Minga de adobe",
                "fecha_inicio": "15/08/2026",
                "provincia": "Santiago del Estero",
                "direccion": "Ruta 9, Santiago del Estero",
                "pais": None,
                "confianza": "alta",
            },
            today=date(2026, 7, 20),
        )
        self.assertEqual(event["pais"], "Argentina")
        self.assertEqual(event["provincia"], "Santiago del Estero")

    def test_validate_event_does_not_override_explicit_pais(self):
        # Si el modelo ya dijo Argentina (aunque la provincia no matcheara,
        # ej. un typo), la heurística de texto no debe pisarlo.
        event = processor.validate_event_data(
            {"nombre": "Evento", "fecha_inicio": "10/08/2026",
             "provincia": "Buenos Aires (typo raro)", "direccion": "Chile 890",
             "pais": "Argentina"},
            today=date(2026, 7, 20),
        )
        self.assertEqual(event["pais"], "Argentina")

    def test_validate_event_does_not_flag_street_address_as_foreign_country(self):
        # Perú, Chile, México, Venezuela son calles reales del microcentro
        # porteño (San Telmo/Monserrat) — un evento en "Perú 1234" no puede
        # tratarse como si fuera de Perú. La guarda: si la palabra va
        # seguida de un número (patrón de dirección), no cuenta como país.
        event = processor.validate_event_data(
            {"nombre": "Feria de bioconstrucción", "fecha_inicio": "10/08/2026",
             "provincia": None, "direccion": "Perú 1234, San Telmo", "pais": None},
            today=date(2026, 7, 20),
        )
        self.assertFalse(event.get("pais"))

    def test_validate_event_detects_country_from_phone_prefix(self):
        event = processor.validate_event_data(
            {"nombre": "Taller de bioconstrucción", "fecha_inicio": "10/08/2026",
             "provincia": None, "direccion": None,
             "contacto": "+52 55 1234 5678", "pais": None},
            today=date(2026, 7, 20),
        )
        self.assertEqual(event["pais"], "México")

    def test_validate_event_accepts_00_prefix_for_phone_country(self):
        event = processor.validate_event_data(
            {"nombre": "Taller", "fecha_inicio": "10/08/2026",
             "provincia": None, "direccion": None,
             "contacto": "0051 987 654 321", "pais": None},
            today=date(2026, 7, 20),
        )
        self.assertEqual(event["pais"], "Perú")

    def test_validate_event_does_not_flag_argentina_phone_prefix(self):
        # +549... es el formato de celular argentino (9 = móvil), no un
        # código de país distinto.
        event = processor.validate_event_data(
            {"nombre": "Taller", "fecha_inicio": "10/08/2026",
             "provincia": None, "direccion": None,
             "contacto": "+54 9 11 1234-5678", "pais": None},
            today=date(2026, 7, 20),
        )
        self.assertFalse(event.get("pais"))

    def test_validate_event_ignores_phone_without_international_prefix(self):
        # Sin "+" ni "00" no hay forma de saber el país desde el número —
        # un teléfono local argentino ("11 4444-5555") no dice nada, y no
        # se adivina para evitar falsos positivos.
        event = processor.validate_event_data(
            {"nombre": "Taller", "fecha_inicio": "10/08/2026",
             "provincia": None, "direccion": None,
             "contacto": "11 4444-5555", "pais": None},
            today=date(2026, 7, 20),
        )
        self.assertFalse(event.get("pais"))

    def test_validate_event_rejects_invalid_or_past_date(self):
        invalid = processor.validate_event_data(
            {"nombre": "Evento", "fecha_inicio": "32/13/2026", "pais": "Argentina"},
            today=date(2026, 7, 27),
        )
        past = processor.validate_event_data(
            {"nombre": "Evento", "fecha_inicio": "01/01/2026", "pais": "Argentina"},
            today=date(2026, 7, 27),
        )

        self.assertFalse(invalid["activo"])
        self.assertEqual(invalid["fecha_inicio_iso"], "")
        self.assertFalse(past["activo"])

    def test_validate_event_rejects_inferred_year(self):
        event = processor.validate_event_data(
            {
                "nombre": "Taller sin año visible",
                "fecha_inicio": "24/11/2026",
                "pais": "Argentina",
                "provincia": "Córdoba",
                "anio_confirmado": False,
            },
            today=date(2026, 7, 28),
        )

        self.assertFalse(event["activo"])

    def test_validate_event_keeps_ongoing_event_active(self):
        event = processor.validate_event_data(
            {
                "nombre": "Formación anual",
                "fecha_inicio": "01/07/2026",
                "fecha_fin": "30/07/2026",
                "pais": "Argentina",
            },
            today=date(2026, 7, 27),
        )

        self.assertTrue(event["activo"])

    def test_activo_salvo_pais_true_cuando_solo_falta_el_pais(self):
        """Regresión del 31/10/2026 (ver ROADMAP.md, "publicar y que
        reporten"): activo_salvo_pais debe dar True cuando todo lo demás
        (nombre, fecha, rango, no vencido) está resuelto y lo único que
        falta es el país — el llamador usa esto para publicar igual
        cuando la confianza es alta/media."""
        event = processor.validate_event_data(
            {"nombre": "Taller de Bambú", "fecha_inicio": "10/08/2026", "pais": None},
            today=date(2026, 7, 20),
        )
        self.assertFalse(event["activo"])
        self.assertTrue(event["activo_salvo_pais"])

    def test_activo_salvo_pais_false_cuando_falta_otra_cosa(self):
        """No se "rescata" un evento al que directamente le falta el
        nombre o la fecha — activo_salvo_pais solo es True si país es lo
        único que falta."""
        sin_nombre = processor.validate_event_data(
            {"nombre": "", "fecha_inicio": "10/08/2026", "pais": "Argentina"},
            today=date(2026, 7, 20),
        )
        self.assertFalse(sin_nombre["activo_salvo_pais"])

        sin_fecha = processor.validate_event_data(
            {"nombre": "Taller", "fecha_inicio": None, "pais": "Argentina"},
            today=date(2026, 7, 20),
        )
        self.assertFalse(sin_fecha["activo_salvo_pais"])

    def test_virtual_event_without_date_gets_import_date(self):
        event = processor.validate_event_data(
            {
                "nombre": "Curso online de inscripción continua",
                "fecha_inicio": None,
                "fecha_fin": None,
                "es_virtual": True,
                "pais": "Argentina",
                "anio_confirmado": False,
            },
            today=date(2026, 8, 15),
        )

        self.assertEqual(event["fecha_inicio_iso"], "2026-08-15")
        self.assertEqual(event["periodo"], "2026-08")
        self.assertTrue(event["activo"])

    @patch("src.processor._get_raw_json")
    def test_supplied_email_body_is_included_in_initial_prompt(self, get_raw_json):
        get_raw_json.return_value = (
            '{"es_evento":true,"nombre":"Minga","fecha_inicio":"30/07/2026",'
            '"fecha_fin":null,"es_virtual":false,"provincia":"Mendoza",'
            '"pais":"Argentina","confianza":"alta"}'
        )
        with tempfile.NamedTemporaryFile(suffix=".jpg") as image:
            Path(image.name).write_bytes(b"fake-image")
            processor.extract_event_data(
                Path(image.name),
                {
                    "caption": "El encuentro comienza a las 9",
                    "source": "email",
                    "discovered_at": "2026-07-27",
                },
            )

        prompt = get_raw_json.call_args.args[3]
        self.assertIn("El encuentro comienza a las 9", prompt)

    @patch(
        "src.processor.fetch_caption",
        return_value=(
            "Fecha de publicación indexada: hace 9 meses\n"
            "Taller del 24 al 30 de noviembre"
        ),
    )
    @patch("src.processor._get_raw_json")
    def test_missing_year_uses_indexed_publication_context(
        self,
        get_raw_json,
        fetch_caption,
    ):
        get_raw_json.side_effect = [
            (
                '{"es_evento":true,"nombre":"Taller","fecha_inicio":null,'
                '"fecha_fin":null,"anio_confirmado":false,'
                '"es_virtual":false,"provincia":"Córdoba",'
                '"pais":"Argentina","confianza":"media"}'
            ),
            (
                '{"es_evento":true,"nombre":"Taller","fecha_inicio":"24/11/2025",'
                '"fecha_fin":"30/11/2025","anio_confirmado":true,'
                '"es_virtual":false,"provincia":"Córdoba",'
                '"pais":"Argentina","confianza":"alta"}'
            ),
        ]
        with tempfile.NamedTemporaryFile(suffix=".jpg") as image:
            Path(image.name).write_bytes(b"fake-image")
            event = processor.extract_event_data(
                Path(image.name),
                {
                    "caption": "Fecha: 24 al 30 de noviembre",
                    "link": "https://instagram.com/p/evento",
                },
            )

        fetch_caption.assert_called_once()
        second_prompt = get_raw_json.call_args_list[1].args[3]
        self.assertIn("Fecha: 24 al 30 de noviembre", second_prompt)
        self.assertIn("hace 9 meses", second_prompt)
        self.assertEqual(event["fecha_inicio_iso"], "2025-11-24")
        self.assertFalse(event["activo"])

    @patch("src.processor._get_raw_json")
    def test_confianza_media_publica_directo_sin_revision_manual(self, get_raw_json):
        """Ver ROADMAP.md, 22/09: REVISION_MANUAL se sacó de acá — el
        criterio de publicación es CONFIANZA_PUBLICABLE (alta y media),
        el mismo que usa hiker_pipeline.py."""
        get_raw_json.return_value = (
            '{"es_evento":true,"nombre":"Taller de Quincha",'
            '"fecha_inicio":"10/12/2026","fecha_fin":null,'
            '"anio_confirmado":true,"es_virtual":false,'
            '"provincia":"Córdoba","pais":"Argentina","confianza":"media"}'
        )
        with tempfile.NamedTemporaryFile(suffix=".jpg") as image:
            Path(image.name).write_bytes(b"fake-image")
            event = processor.extract_event_data(
                Path(image.name),
                {"source": "email", "discovered_at": "2026-09-01"},
                today=date(2026, 9, 1),
            )

        self.assertTrue(event["activo"])
        self.assertNotEqual(event.get("estado"), "pendiente_confirmacion")

    @patch("src.processor._get_raw_json")
    def test_confianza_baja_va_a_pendientes(self, get_raw_json):
        get_raw_json.return_value = (
            '{"es_evento":true,"nombre":"Taller de Quincha",'
            '"fecha_inicio":"10/12/2026","fecha_fin":null,'
            '"anio_confirmado":true,"es_virtual":false,'
            '"provincia":"Córdoba","pais":"Argentina","confianza":"baja"}'
        )
        with tempfile.NamedTemporaryFile(suffix=".jpg") as image:
            Path(image.name).write_bytes(b"fake-image")
            event = processor.extract_event_data(
                Path(image.name),
                {"source": "email", "discovered_at": "2026-09-01"},
                today=date(2026, 9, 1),
            )

        self.assertFalse(event["activo"])
        self.assertEqual(event["estado"], "pendiente_confirmacion")

    @patch("src.processor._get_raw_json")
    def test_confianza_alta_publica_aunque_falte_el_pais(self, get_raw_json):
        """"Publicar y que reporten" (31/10/2026, ver ROADMAP.md): con
        nombre/fecha resueltos y confianza alta, no se frena solo porque
        no se pudo determinar el país — se publica, con el botón de
        reportar como red de seguridad en vez de revisión manual."""
        get_raw_json.return_value = (
            '{"es_evento":true,"nombre":"Taller de Bambú",'
            '"fecha_inicio":"10/12/2026","fecha_fin":null,'
            '"anio_confirmado":true,"es_virtual":false,'
            '"provincia":null,"pais":null,"confianza":"alta"}'
        )
        with tempfile.NamedTemporaryFile(suffix=".jpg") as image:
            Path(image.name).write_bytes(b"fake-image")
            event = processor.extract_event_data(
                Path(image.name),
                {"source": "email", "discovered_at": "2026-09-01"},
                today=date(2026, 9, 1),
            )

        self.assertTrue(event["activo"])
        self.assertEqual(event["estado"], "confirmado")


class CuentasPaisTests(unittest.TestCase):
    """PaisTelefono en CuentasIds: señal de país del perfil de Instagram
    (public_phone_country_code), cacheada junto al user_id."""

    @patch("src.sheets.get_or_create_sheet_with_headers")
    def test_cargar_cuentas_pais_ignora_filas_sin_pais(self, get_or_create):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": [
                ["cuenta_ar", "111", ""],
                ["cuenta_mx", "222", "México"],
                ["cuenta_sin_pais"],
            ]
        }
        out = sheets.cargar_cuentas_pais(service)
        self.assertEqual(out, {"cuenta_mx": "México"})

    def test_guardar_cuentas_ids_incluye_pais_cuando_se_pasa(self):
        service = Mock()
        sheets.guardar_cuentas_ids(service, {"cuenta_mx": 222}, {"cuenta_mx": "México"})
        body = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]
        self.assertEqual(body["values"], [["cuenta_mx", "222", "México", ""]])

    def test_guardar_cuentas_ids_sin_pais_deja_columna_vacia(self):
        service = Mock()
        sheets.guardar_cuentas_ids(service, {"cuenta_ar": 111})
        body = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]
        self.assertEqual(body["values"], [["cuenta_ar", "111", "", ""]])


class CuentasEmailTests(unittest.TestCase):
    """EmailPublico en CuentasIds: public_email del perfil de Instagram,
    usado para pedirle validación del evento al organizador por mail."""

    @patch("src.sheets.get_or_create_sheet_with_headers")
    def test_cargar_cuentas_email_ignora_filas_sin_email(self, get_or_create):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": [
                ["cuenta_sin_email", "111", "México", ""],
                ["cuenta_con_email", "222", "", "org@ejemplo.com"],
                ["cuenta_incompleta"],
            ]
        }
        out = sheets.cargar_cuentas_email(service)
        self.assertEqual(out, {"cuenta_con_email": "org@ejemplo.com"})

    def test_guardar_cuentas_ids_incluye_email_cuando_se_pasa(self):
        service = Mock()
        sheets.guardar_cuentas_ids(
            service, {"cuenta_ar": 111}, email_por_cuenta={"cuenta_ar": "org@ejemplo.com"}
        )
        body = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]
        self.assertEqual(body["values"], [["cuenta_ar", "111", "", "org@ejemplo.com"]])

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    def test_resolver_user_id_pais_y_email_detecta_pais_no_argentina(self, get):
        from src import hiker_pipeline

        get.return_value = Mock(status_code=200, json=lambda: {
            "pk": 999, "public_phone_country_code": "52",
        })

        user_id, pais, email = hiker_pipeline.resolver_user_id_pais_y_email("cuenta_mx")

        self.assertEqual(user_id, 999)
        self.assertEqual(pais, "México")
        self.assertEqual(email, "")

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    def test_resolver_user_id_pais_y_email_no_marca_argentina(self, get):
        from src import hiker_pipeline

        get.return_value = Mock(status_code=200, json=lambda: {
            "pk": 111, "public_phone_country_code": "54",
        })

        user_id, pais, email = hiker_pipeline.resolver_user_id_pais_y_email("cuenta_ar")

        self.assertEqual(user_id, 111)
        self.assertEqual(pais, "")
        self.assertEqual(email, "")

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    def test_resolver_user_id_pais_y_email_extrae_email_publico(self, get):
        from src import hiker_pipeline

        get.return_value = Mock(status_code=200, json=lambda: {
            "pk": 42, "public_email": "org@ejemplo.com",
        })

        user_id, pais, email = hiker_pipeline.resolver_user_id_pais_y_email("cuenta_con_email")

        self.assertEqual(email, "org@ejemplo.com")

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_procesar_post_usa_pais_de_cuenta_como_ultimo_recurso(
        self, extraer_evento, download_image, subir_imagen,
    ):
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Taller de Bioconstrucción",
            "fecha_inicio": "10/12/2026", "provincia": None,
            "direccion": None, "contacto": None, "pais": None,
            "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/AAA111/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de bioconstrucción con barro", "username": "cuenta_mx"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="México", today=date(2026, 12, 10))

        self.assertIsNone(evento)  # se descarta por no-argentino, pero no explota

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_procesar_post_no_pisa_pais_ya_detectado_por_el_flyer(
        self, extraer_evento, download_image, subir_imagen,
    ):
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Taller de Bioconstrucción",
            "fecha_inicio": "10/12/2026", "provincia": "Córdoba",
            "direccion": None, "contacto": None, "pais": None,
            "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/BBB222/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de bioconstrucción con barro en Córdoba", "username": "cuenta_mx"}

        # pais_cuenta dice México, pero la provincia del flyer (Córdoba,
        # Argentina) ya resolvió el país — la cuenta no debe pisarlo.
        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="México", today=date(2026, 12, 10))

        self.assertIsNotNone(evento)
        self.assertEqual(evento["pais"], "Argentina")

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_procesar_post_detecta_tag_a_hayminga(
        self, extraer_evento, download_image, subir_imagen,
    ):
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Taller de Bioconstrucción",
            "fecha_inicio": "10/12/2026", "provincia": "Córdoba",
            "direccion": None, "contacto": None, "pais": "Argentina",
            "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/CCC333/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de barro en Córdoba, gracias @hayminga por difundir!",
                "username": "cuenta_ar"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="", today=date(2026, 12, 10))

        self.assertTrue(evento["ya_taggeado_hayminga"])

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_procesar_post_sin_tag_a_hayminga(
        self, extraer_evento, download_image, subir_imagen,
    ):
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Taller de Bioconstrucción",
            "fecha_inicio": "10/12/2026", "provincia": "Córdoba",
            "direccion": None, "contacto": None, "pais": "Argentina",
            "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/DDD444/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de barro en Córdoba", "username": "cuenta_ar"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="", today=date(2026, 12, 10))

        self.assertFalse(evento["ya_taggeado_hayminga"])

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_virtual_sin_pais_en_ningun_lado_se_descarta(
        self, extraer_evento, download_image, subir_imagen,
    ):
        """Ver ROADMAP.md, 22/09: antes un evento virtual sin país
        determinado (ni flyer ni cuenta) quedaba en pendientes para
        siempre sin activarse — ahora se descarta directo."""
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Curso Online de Permacultura",
            "es_virtual": True, "fecha_inicio": "10/12/2026",
            "provincia": None, "direccion": None, "contacto": None,
            "pais": None, "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/EEE555/", "image_url": "https://x.test/i.jpg",
                "caption": "Curso online de permacultura, empezá cuando quieras",
                "username": "cuenta_sin_pais"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="", today=date(2026, 12, 10))

        self.assertIsNone(evento)

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_virtual_con_pais_de_cuenta_no_se_descarta(
        self, extraer_evento, download_image, subir_imagen,
    ):
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Curso Online de Permacultura",
            "es_virtual": True, "fecha_inicio": "10/12/2026",
            "provincia": None, "direccion": None, "contacto": None,
            "pais": None, "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/FFF666/", "image_url": "https://x.test/i.jpg",
                "caption": "Curso online de permacultura, empezá cuando quieras",
                "username": "cuenta_ar"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="Argentina", today=date(2026, 12, 10))

        self.assertIsNotNone(evento)

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_idioma_extraido_distinto_de_espanol_se_descarta(
        self, extraer_evento, download_image, subir_imagen,
    ):
        """Defensa en profundidad además de _parece_extranjero(): si la IA
        (que también ve la imagen) extrae un idioma explícito no-español,
        se descarta — antes esto estaba documentado pero no implementado."""
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Bamboo Workshop",
            "fecha_inicio": "10/12/2026", "provincia": "Córdoba",
            "direccion": None, "contacto": None, "pais": "Argentina",
            "idioma": "en", "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/GGG777/", "image_url": "https://x.test/i.jpg",
                "caption": "Bamboo Anatomy Workshop", "username": "cuenta_ar"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="", today=date(2026, 12, 10))

        self.assertIsNone(evento)

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_confianza_media_publica_directo(
        self, extraer_evento, download_image, subir_imagen,
    ):
        """Ver ROADMAP.md, 22/09: alta Y media publican directo — antes
        solo alta lo hacía."""
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Taller de Quincha",
            "fecha_inicio": "10/12/2026", "provincia": "Córdoba",
            "direccion": None, "contacto": None, "pais": "Argentina",
            "confianza": "media",
        }
        post = {"link": "https://www.instagram.com/p/HHH888/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de quincha en Córdoba", "username": "cuenta_ar"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="", today=date(2026, 12, 10))

        self.assertTrue(evento["activo"])
        self.assertNotEqual(evento.get("estado"), "pendiente_confirmacion")

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_confianza_baja_va_a_pendientes(
        self, extraer_evento, download_image, subir_imagen,
    ):
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Taller de Quincha",
            "fecha_inicio": "10/12/2026", "provincia": "Córdoba",
            "direccion": None, "contacto": None, "pais": "Argentina",
            "confianza": "baja",
        }
        post = {"link": "https://www.instagram.com/p/III999/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de quincha en Córdoba", "username": "cuenta_ar"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="", today=date(2026, 12, 10))

        self.assertFalse(evento["activo"])
        self.assertEqual(evento["estado"], "pendiente_confirmacion")

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_confianza_alta_publica_aunque_falte_el_pais(
        self, extraer_evento, download_image, subir_imagen,
    ):
        """"Publicar y que reporten" (31/10/2026, ver ROADMAP.md): con
        confianza alta y todo lo demás resuelto, no se frena solo porque
        no se pudo determinar el país."""
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Taller de Bambú",
            "fecha_inicio": "10/12/2026", "provincia": None,
            "direccion": None, "contacto": None, "pais": None,
            "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/JJJ000/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de bambú", "username": "cuenta_ar"}

        evento = hiker_pipeline.procesar_post(post, set(), pais_cuenta="", today=date(2026, 12, 10))

        self.assertTrue(evento["activo"])
        self.assertEqual(evento["estado"], "confirmado")


class ParaceExtranjeroTests(unittest.TestCase):
    """_parece_extranjero(): filtro barato pre-IA que descarta inglés y
    portugués. Con poco texto para juzgar deja pasar a propósito — ver
    ROADMAP.md, 22/09."""

    def test_espanol_no_se_marca_como_extranjero(self):
        from src import hiker_pipeline

        texto = "Taller de bioconstrucción con barro y quincha, inscripción por DM, cupos limitados"
        self.assertFalse(hiker_pipeline._parece_extranjero(texto))

    def test_ingles_se_detecta(self):
        from src import hiker_pipeline

        texto = "Join our workshop and learn with the best course for your natural building journey"
        self.assertTrue(hiker_pipeline._parece_extranjero(texto))

    def test_portugues_se_detecta(self):
        from src import hiker_pipeline

        texto = "Você não pode perder essa oficina, vagas limitadas, confira as informações aqui"
        self.assertTrue(hiker_pipeline._parece_extranjero(texto))

    def test_texto_corto_deja_pasar_aunque_sea_ambiguo(self):
        from src import hiker_pipeline

        # Menos de 6 palabras: no hay suficiente texto para juzgar con
        # confianza, así que se deja pasar (ante la duda, no descartar acá
        # — no hay revisión humana después si nos equivocamos).
        self.assertFalse(hiker_pipeline._parece_extranjero("Workshop info"))


class DirectorioEmailsTests(unittest.TestCase):
    """Lectura de solo lectura de la columna Email del Directorio — para no
    invitar de nuevo a alguien ya inscripto al avisarle que su evento se
    publicó (ver ROADMAP.md, 14/09)."""

    def test_cargar_emails_directorio_normaliza_a_minuscula(self):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": [["Org@Ejemplo.com"], [""], ["otra@ejemplo.com"]]
        }
        out = sheets.cargar_emails_directorio(service)
        self.assertEqual(out, {"org@ejemplo.com", "otra@ejemplo.com"})

    def test_cargar_emails_directorio_si_falla_devuelve_vacio(self):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.side_effect = RuntimeError("nope")
        out = sheets.cargar_emails_directorio(service)
        self.assertEqual(out, set())


class ActualizarCuentasIdsTests(unittest.TestCase):
    """actualizar_cuentas_ids: a diferencia de guardar_cuentas_ids (que solo
    agrega filas nuevas), esto backfillea País/Email en filas existentes —
    lo usa backfill_cuentas_email.py (ver ROADMAP.md, 14/09)."""

    def test_actualiza_solo_las_columnas_con_dato_nuevo(self):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": [["cuenta_a"], ["cuenta_b"]]
        }
        sheets.actualizar_cuentas_ids(
            service,
            pais_por_cuenta={"cuenta_a": "Argentina"},
            email_por_cuenta={"cuenta_b": "org@ejemplo.com"},
        )
        data = service.spreadsheets.return_value.values.return_value.batchUpdate.call_args.kwargs["body"]["data"]
        self.assertIn({"range": "CuentasIds!C2", "values": [["Argentina"]]}, data)
        self.assertIn({"range": "CuentasIds!D3", "values": [["org@ejemplo.com"]]}, data)

    def test_sin_datos_no_llama_a_batch_update(self):
        service = Mock()
        sheets.actualizar_cuentas_ids(service, {}, {})
        service.spreadsheets.return_value.values.return_value.batchUpdate.assert_not_called()

    def test_cuenta_desconocida_se_ignora(self):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": [["cuenta_a"]]
        }
        sheets.actualizar_cuentas_ids(service, email_por_cuenta={"cuenta_fantasma": "org@ejemplo.com"})
        service.spreadsheets.return_value.values.return_value.batchUpdate.assert_not_called()


class SheetsTests(unittest.TestCase):
    def test_dedupe_key_allows_same_title_on_different_dates(self):
        first = sheets.event_dedupe_key(
            {"nombre": "Taller de Barro", "fecha_inicio_iso": "2026-08-01", "provincia": "Córdoba"}
        )
        second = sheets.event_dedupe_key(
            {"nombre": "taller de barro", "fecha_inicio_iso": "2026-09-01", "provincia": "Cordoba"}
        )

        self.assertNotEqual(first, second)

    def test_find_probable_duplicate_detects_repost_with_different_wording(self):
        # Caso real que motiva esto: mismo curso, dos posteos de Instagram
        # distintos, título reformulado en cada uno.
        existentes = [{
            "key": sheets.event_dedupe_key({
                "nombre": "Formación Práctica en Arquitectura Biológica",
                "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            }),
            "id": "abc123",
            "nombre": "Formación Práctica en Arquitectura Biológica",
            "provincia": "Córdoba",
            "fecha_inicio_iso": "2026-09-05",
        }]
        nuevo = {
            "nombre": "Formación en Arquitectura Biológica y Bioconstrucción",
            "fecha_inicio_iso": "2026-09-08",
            "provincia": "Córdoba",
        }

        probable = sheets.find_probable_duplicate(nuevo, existentes)

        self.assertIsNotNone(probable)
        existente_encontrado, es_certero = probable
        self.assertEqual(existente_encontrado["id"], "abc123")
        self.assertTrue(es_certero)  # ratio 1.0 ("formacion"+"biologica" compartidos), por encima de _RATIO_CERTEZA_DESCARTE

    def test_find_probable_duplicate_requires_same_provincia(self):
        existentes = [{
            "key": "x", "id": "1", "nombre": "Taller Intensivo de Superadobe",
            "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        nuevo = {
            "nombre": "Taller Intensivo de Superadobe",
            "fecha_inicio_iso": "2026-09-06",
            "provincia": "Mendoza",
        }

        self.assertIsNone(sheets.find_probable_duplicate(nuevo, existentes))

    def test_find_probable_duplicate_requires_date_within_window(self):
        # Mismo nombre/provincia pero separados por meses: más probable que
        # sea una edición anual repetida que un repost del mismo evento.
        existentes = [{
            "key": "x", "id": "1", "nombre": "Encuentro de Bioconstructores",
            "provincia": "Córdoba", "fecha_inicio_iso": "2026-03-05",
        }]
        nuevo = {
            "nombre": "Encuentro de Bioconstructores",
            "fecha_inicio_iso": "2026-09-05",
            "provincia": "Córdoba",
        }

        self.assertIsNone(sheets.find_probable_duplicate(nuevo, existentes))

    def test_find_probable_duplicate_ignores_generic_shared_words(self):
        # Dos talleres reales, distintos, que solo comparten vocabulario
        # genérico del rubro no deben flaggearse como duplicados.
        existentes = [{
            "key": "x", "id": "1", "nombre": "Taller de Bioconstrucción Natural",
            "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        nuevo = {
            "nombre": "Taller de Bioconstrucción con Adobe",
            "fecha_inicio_iso": "2026-09-07",
            "provincia": "Córdoba",
        }

        self.assertIsNone(sheets.find_probable_duplicate(nuevo, existentes))

    def test_find_probable_duplicate_known_limitation_shared_venue_name(self):
        # Límite conocido y ACEPTADO, no un bug: dos eventos DISTINTOS en el
        # mismo lugar conocido (San Marcos Sierras, recurrente en el Sheet
        # real — ver Etapa 9.7) pueden compartir tokens del nombre del lugar
        # y activar un falso positivo. Se acepta a propósito porque el costo
        # de errar acá es bajo: nunca se descarta un evento, solo se manda a
        # revisión — Germán aprueba los dos reales en un click en
        # ?pendientes. Si esto genera ruido en la práctica, subir
        # _RATIO_MINIMO_NOMBRE o excluir nombres de lugar conocidos de los
        # tokens contados.
        existentes = [{
            "key": "x", "id": "1",
            "nombre": "Curso de Permacultura y Diseño en San Marcos Sierras",
            "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        nuevo = {
            "nombre": "Taller de Bioconstrucción y Permacultura en San Marcos Sierras",
            "fecha_inicio_iso": "2026-09-08",
            "provincia": "Córdoba",
        }

        self.assertIsNotNone(sheets.find_probable_duplicate(nuevo, existentes))

    @patch("src.sheets.ensure_header")
    @patch("src.sheets.load_processed_events")
    @patch("src.sheets.get_service")
    def test_append_events_flags_probable_duplicate_for_review(
        self, get_service, load_processed_events, ensure_header,
    ):
        """Ratio ~0.667 (ver test_find_probable_duplicate_*) — por debajo
        de _RATIO_CERTEZA_DESCARTE, así que flaguea y manda a revisión
        (confianza baja por default) en vez de descartar directo."""
        load_processed_events.return_value = [{
            "key": sheets.event_dedupe_key({
                "nombre": "Encuentro de Superadobe y Permacultura Regenerativa",
                "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            }),
            "shortcode": "AAA111", "id": "abc123",
            "nombre": "Encuentro de Superadobe y Permacultura Regenerativa",
            "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        service = get_service.return_value

        sheets.append_events([{
            "nombre": "Formación en Superadobe y Permacultura Urbana",
            "fecha_inicio_iso": "2026-09-08", "provincia": "Córdoba",
            "activo": True, "link_promocional": "https://www.instagram.com/p/BBB222/",
        }])

        fila_escrita = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]["values"][0]
        self.assertEqual(fila_escrita[0], "false")  # Activo
        self.assertEqual(fila_escrita[16], "pendiente_confirmacion")  # Estado
        self.assertIn("abc123", fila_escrita[8])  # Descripción menciona el id existente

    @patch("src.sheets.ensure_header")
    @patch("src.sheets.load_processed_events")
    @patch("src.sheets.get_service")
    def test_append_events_publishes_probable_duplicate_when_confianza_alta(
        self, get_service, load_processed_events, ensure_header,
    ):
        """"Publicar y que reporten" (31/10/2026, ver ROADMAP.md): con
        confianza alta/media se publica igual aunque sea un posible
        duplicado (pero NO certero — ver ratio en el test de arriba) — el
        reporte ("es un evento duplicado") es la red de seguridad, no la
        revisión manual. La nota de contexto se mantiene en la
        descripción para quien lo revise."""
        load_processed_events.return_value = [{
            "key": sheets.event_dedupe_key({
                "nombre": "Encuentro de Superadobe y Permacultura Regenerativa",
                "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            }),
            "shortcode": "AAA111", "id": "abc123",
            "nombre": "Encuentro de Superadobe y Permacultura Regenerativa",
            "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        service = get_service.return_value

        sheets.append_events([{
            "nombre": "Formación en Superadobe y Permacultura Urbana",
            "fecha_inicio_iso": "2026-09-08", "provincia": "Córdoba",
            "activo": True, "confianza": "alta",
            "link_promocional": "https://www.instagram.com/p/BBB222/",
        }])

        fila_escrita = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]["values"][0]
        self.assertEqual(fila_escrita[0], "true")  # Activo
        self.assertIn("abc123", fila_escrita[8])  # la nota de contexto se mantiene

    @patch("src.sheets.ensure_header")
    @patch("src.sheets.load_processed_events")
    @patch("src.sheets.get_service")
    def test_append_events_discards_probable_duplicate_when_certero_pese_a_confianza_alta(
        self, get_service, load_processed_events, ensure_header,
    ):
        """Descarte automático (01/11/2026, ver ROADMAP.md): ratio de
        nombre ~1.0 (certero) descarta el repost directo, incluso con
        confianza alta — acá lo que manda es la certeza del duplicado,
        no la confianza de la extracción. Caso real que motivó esto:
        3 filas separadas del mismo evento publicadas a la vez."""
        load_processed_events.return_value = [{
            "key": sheets.event_dedupe_key({
                "nombre": "Formación Práctica en Arquitectura Biológica",
                "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            }),
            "shortcode": "AAA111", "id": "abc123",
            "nombre": "Formación Práctica en Arquitectura Biológica",
            "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        service = get_service.return_value

        sheets.append_events([{
            "nombre": "Formación en Arquitectura Biológica y Bioconstrucción",
            "fecha_inicio_iso": "2026-09-08", "provincia": "Córdoba",
            "activo": True, "confianza": "alta",
            "link_promocional": "https://www.instagram.com/p/BBB222/",
        }])

        fila_escrita = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]["values"][0]
        self.assertEqual(fila_escrita[0], "false")  # Activo
        self.assertEqual(fila_escrita[16], "descartado")  # Estado
        self.assertIn("abc123", fila_escrita[8])

    @patch("src.sheets.ensure_header")
    @patch("src.sheets.load_processed_events")
    @patch("src.sheets.get_service")
    def test_append_events_discards_exact_key_duplicate_pese_a_confianza_baja(
        self, get_service, load_processed_events, ensure_header,
    ):
        """Clave exacta (mismo nombre/fecha/provincia, link distinto) es
        la señal más fuerte posible — se descarta directo sin importar
        confianza (01/11/2026, ver ROADMAP.md)."""
        load_processed_events.return_value = [{
            "key": sheets.event_dedupe_key({
                "nombre": "Taller de Quincha", "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            }),
            "shortcode": "AAA111", "id": "abc123",
            "nombre": "Taller de Quincha", "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        service = get_service.return_value

        sheets.append_events([{
            "nombre": "Taller de Quincha", "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            "activo": True, "confianza": "baja",
            "link_promocional": "https://www.instagram.com/p/DDD444/",
        }])

        fila_escrita = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]["values"][0]
        self.assertEqual(fila_escrita[0], "false")  # Activo
        self.assertEqual(fila_escrita[16], "descartado")  # Estado
        self.assertIn("abc123", fila_escrita[8])

    @patch("src.sheets.ensure_header")
    @patch("src.sheets.load_processed_events")
    @patch("src.sheets.get_service")
    def test_append_events_discards_exact_key_duplicate_pese_a_confianza_alta(
        self, get_service, load_processed_events, ensure_header,
    ):
        load_processed_events.return_value = [{
            "key": sheets.event_dedupe_key({
                "nombre": "Taller de Quincha", "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            }),
            "shortcode": "AAA111", "id": "abc123",
            "nombre": "Taller de Quincha", "provincia": "Córdoba", "fecha_inicio_iso": "2026-09-05",
        }]
        service = get_service.return_value

        sheets.append_events([{
            "nombre": "Taller de Quincha", "fecha_inicio_iso": "2026-09-05", "provincia": "Córdoba",
            "activo": True, "confianza": "alta",
            "link_promocional": "https://www.instagram.com/p/EEE555/",
        }])

        fila_escrita = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]["values"][0]
        self.assertEqual(fila_escrita[0], "false")  # Activo
        self.assertEqual(fila_escrita[16], "descartado")  # Estado
        self.assertIn("abc123", fila_escrita[8])

    @patch("src.sheets.ensure_header")
    @patch("src.sheets.load_processed_events", return_value=[])
    @patch("src.sheets.get_service")
    def test_append_events_does_not_flag_unrelated_events(
        self, get_service, load_processed_events, ensure_header,
    ):
        service = get_service.return_value

        sheets.append_events([{
            "nombre": "Taller de Cerámica con Barro",
            "fecha_inicio_iso": "2026-09-08", "provincia": "Salta",
            "activo": True, "link_promocional": "https://www.instagram.com/p/CCC333/",
        }])

        fila_escrita = service.spreadsheets.return_value.values.return_value.append.call_args.kwargs["body"]["values"][0]
        self.assertEqual(fila_escrita[0], "true")  # Activo sin tocar


class EmailIntakeTests(unittest.TestCase):
    @patch("src.email_intake.mark_row")
    @patch("src.email_intake.append_events")
    @patch("src.email_intake.extract_event_data")
    @patch("src.email_intake.download_drive_image", return_value=True)
    @patch("src.email_intake.load_pending_rows")
    @patch("src.email_intake.get_service")
    def test_marks_row_only_after_successful_append(
        self,
        get_service,
        load_pending_rows,
        download_drive_image,
        extract_event_data,
        append_events,
        mark_row,
    ):
        service = Mock()
        get_service.return_value = service
        load_pending_rows.return_value = [{
            "sheet_row": 2,
            "remitente": "organizador@example.com",
            "asunto": "Evento",
            "codigo": "",
            "cuerpo": "Datos del evento",
            "imagen_url": "https://example.com/image.jpg",
            "timestamp": "2026-07-27",
        }]
        event = {
            "nombre": "Minga",
            "fecha_inicio_iso": "2026-08-01",
            "provincia": "Mendoza",
        }
        extract_event_data.return_value = event
        key = sheets.event_dedupe_key(event)
        append_events.return_value = {key}

        calls = []
        append_events.side_effect = lambda *args, **kwargs: calls.append("append") or {key}
        mark_row.side_effect = lambda *args, **kwargs: calls.append("mark")

        inserted = email_intake.process_queue()

        self.assertEqual(inserted, 1)
        self.assertEqual(calls, ["append", "mark"])
        mark_row.assert_called_once_with(service, 2, "true")

    @patch("src.email_intake.mark_row")
    @patch("src.email_intake.append_events", side_effect=RuntimeError("Sheets no disponible"))
    @patch("src.email_intake.extract_event_data")
    @patch("src.email_intake.download_drive_image", return_value=True)
    @patch("src.email_intake.load_pending_rows")
    @patch("src.email_intake.get_service", return_value=Mock())
    def test_does_not_mark_row_when_append_fails(
        self,
        get_service,
        load_pending_rows,
        download_drive_image,
        extract_event_data,
        append_events,
        mark_row,
    ):
        load_pending_rows.return_value = [{
            "sheet_row": 2,
            "remitente": "organizador@example.com",
            "asunto": "Evento",
            "codigo": "",
            "cuerpo": "Datos del evento",
            "imagen_url": "https://example.com/image.jpg",
            "timestamp": "2026-07-27",
        }]
        extract_event_data.return_value = {
            "nombre": "Minga",
            "fecha_inicio_iso": "2026-08-01",
            "provincia": "Mendoza",
        }

        with self.assertRaisesRegex(RuntimeError, "Sheets no disponible"):
            email_intake.process_queue()

        mark_row.assert_not_called()

    @patch("src.email_intake.mark_row")
    @patch("src.email_intake.extract_event_data", return_value=email_intake.RETRY)
    @patch("src.email_intake.download_drive_image", return_value=True)
    @patch("src.email_intake.load_pending_rows")
    @patch("src.email_intake.get_service", return_value=Mock())
    def test_provider_failure_marks_retry_and_fails_workflow(
        self,
        get_service,
        load_pending_rows,
        download_drive_image,
        extract_event_data,
        mark_row,
    ):
        load_pending_rows.return_value = [{
            "sheet_row": 2,
            "remitente": "organizador@example.com",
            "asunto": "Evento",
            "codigo": "",
            "cuerpo": "Datos del evento",
            "imagen_url": "https://example.com/image.png",
            "timestamp": "2026-07-27",
        }]

        with self.assertRaisesRegex(RuntimeError, "quedaron para reintentar"):
            email_intake.process_queue()

        mark_row.assert_called_once_with(get_service.return_value, 2, "reintentar")


class NotificarRunTests(unittest.TestCase):
    """El notificador corre con if: always(), así que lo que más importa es
    que no explote justo en el caso que tiene que avisar (run incompleto,
    Sheet caído)."""

    def _mensaje(
        self,
        estado_job="success",
        resumen=None,
        contar=None,
        directorio=None,
        vigentes=16,
        suscriptores=0,
        ig=None,
        ga4=None,
    ):
        from src import notificar_run

        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                if resumen is not None:
                    Path("run_summary.json").write_text(json.dumps(resumen))
                with patch.object(notificar_run, "contar_pendientes") as contar_mock, \
                     patch.object(notificar_run, "contar_vigentes", return_value=vigentes), \
                     patch.object(notificar_run, "contar_directorio") as directorio_mock, \
                     patch.object(notificar_run, "contar_suscriptores", return_value=suscriptores), \
                     patch.object(notificar_run, "obtener_metricas_instagram", return_value=ig), \
                     patch.object(notificar_run, "obtener_metricas_ga4", return_value=ga4):
                    if isinstance(contar, Exception):
                        contar_mock.side_effect = contar
                    else:
                        contar_mock.return_value = contar if contar is not None else 0
                    if isinstance(directorio, Exception):
                        directorio_mock.side_effect = directorio
                    else:
                        directorio_mock.return_value = directorio or {
                            "total": 0, "confirmados": 0, "borradores": 0, "rechazados": 0,
                        }
                    return notificar_run.armar_mensaje(estado_job)
            finally:
                os.chdir(cwd)

    def test_unifica_eventos_nuevos_vigentes_y_pendientes_si_hay(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 3, "error_cuentas_seguidas": ""},
            contar=7,
            vigentes=18,
        )
        self.assertIn("Eventos: +3 hoy · 18 vigentes · 7 pendientes → https://hayminga.org/?pendientes", mensaje)

    def test_oculta_pendientes_si_es_cero(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 5, "eventos_pendientes_insertados": 0},
            contar=0,
            vigentes=20,
        )
        self.assertIn("Eventos: +5 hoy · 20 vigentes", mensaje)
        self.assertNotIn("?pendientes", mensaje)

    def test_incluye_llamadas_a_hikerapi(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 1, "llamadas_hikerapi": 187},
        )
        self.assertIn("187 HikerAPI", mensaje)

    def test_incluye_duracion_en_minutos_y_segundos(self):
        mensaje = self._mensaje(resumen={"eventos_insertados": 1, "duracion_segundos": 125})
        self.assertIn("2m 5s", mensaje)

    def test_duracion_bajo_un_minuto_no_muestra_minutos(self):
        mensaje = self._mensaje(resumen={"eventos_insertados": 1, "duracion_segundos": 45})
        self.assertIn("45s", mensaje)

    def test_incluye_avisos_mandados_hoy_si_mayor_a_cero(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 2, "validaciones_organizador_enviadas": 3},
        )
        self.assertIn("Avisos a organizadores: 3", mensaje)

    def test_incluye_detalle_de_emails_avisados(self):
        mensaje = self._mensaje(
            resumen={
                "eventos_insertados": 2,
                "validaciones_organizador_enviadas": 2,
                "avisos_organizador_detalle": [
                    {"email": "org1@ejemplo.com", "nombre": "Taller de Barro"},
                    {"email": "org2@ejemplo.com", "nombre": "Minga Comunitaria"},
                ],
            },
        )
        self.assertIn("org1@ejemplo.com — Taller de Barro", mensaje)
        self.assertIn("org2@ejemplo.com — Minga Comunitaria", mensaje)

    def test_sin_avisos_oculta_la_linea(self):
        mensaje = self._mensaje(resumen={"eventos_insertados": 2})
        self.assertNotIn("Avisos a organizadores", mensaje)

    def test_reporta_caida_de_cuentas_seguidas(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 0, "error_cuentas_seguidas": "EOF occurred in violation of protocol"},
            contar=1,
        )
        self.assertIn("cuentas seguidas CAYÓ", mensaje)

    def test_sin_resumen_avisa_corrida_incompleta(self):
        # Caso timeout/cancelación: el pipeline nunca escribió run_summary.json.
        mensaje = self._mensaje(estado_job="cancelled", resumen=None, contar=2)
        self.assertIn("no llegó a terminar", mensaje)
        self.assertIn("cancelled", mensaje)

    def test_error_contando_no_rompe_el_aviso(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 1},
            contar=RuntimeError("sheet caído"),
        )
        self.assertIn("Eventos: +1 hoy", mensaje)
        self.assertIn("No se pudo contar", mensaje)

    def test_avisa_fuerte_si_la_mayoria_de_hikerapi_falla(self):
        mensaje = self._mensaje(resumen={
            "eventos_insertados": 0,
            "llamadas_hikerapi": 179,
            "errores_hikerapi": 179,
        })
        self.assertIn("401 Unauthorized", mensaje)
        self.assertIn("revisar HIKERAPI_KEY", mensaje)

    def test_no_avisa_si_los_errores_de_hikerapi_son_pocos(self):
        mensaje = self._mensaje(resumen={
            "eventos_insertados": 3,
            "llamadas_hikerapi": 179,
            "errores_hikerapi": 4,
        })
        self.assertNotIn("revisar HIKERAPI_KEY", mensaje)

    def test_directorio_muestra_solo_confirmados_sin_borradores(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 1},
            directorio={"total": 45, "confirmados": 7, "borradores": 36, "rechazados": 2},
        )
        self.assertIn("Directorio: 7 personas", mensaje)
        self.assertNotIn("borradores", mensaje)
        self.assertNotIn("rechazados", mensaje)

    def test_incluye_metricas_instagram_y_ga4_si_disponibles(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 1},
            suscriptores=14,
            ig={"seguidores": 48, "delta": 3, "likes_ultimo": 14, "comentarios_ultimo": 2},
            ga4={"usuarios_ayer": 22, "usuarios_7d": 115},
        )
        self.assertIn("Suscriptores mail: 14", mensaje)
        self.assertIn("@hayminga: 48 seguidores (+3) · último post: 14 ❤️ 2 💬", mensaje)
        self.assertIn("Web (GA4): 22 usuarios ayer · 115 (7d)", mensaje)

    def test_error_contando_directorio_no_rompe_el_aviso(self):
        mensaje = self._mensaje(
            resumen={"eventos_insertados": 1},
            directorio=RuntimeError("sheet caído"),
        )
        self.assertIn("Eventos: +1 hoy", mensaje)
        self.assertIn("No se pudo contar el Directorio", mensaje)

    @patch("src.notificar_run._actualizar_historico_seguidores_ig", return_value=4)
    @patch("src.notificar_run.requests.get")
    def test_obtener_metricas_instagram_devuelve_seguidores_delta_y_ultimo_post(self, mock_get, _hist):
        from unittest.mock import MagicMock
        from src import notificar_run

        r_prof = MagicMock(status_code=200)
        r_prof.json.return_value = {"followers_count": 52}
        r_media = MagicMock(status_code=200)
        r_media.json.return_value = {"data": [{"like_count": 19, "comments_count": 3}]}
        mock_get.side_effect = [r_prof, r_media]

        with patch.dict(os.environ, {"IG_USER_ID": "178414", "IG_ACCESS_TOKEN": "tok"}):
            out = notificar_run.obtener_metricas_instagram(hoy=date(2026, 12, 21))
        self.assertEqual(out, {"seguidores": 52, "delta": 4, "likes_ultimo": 19, "comentarios_ultimo": 3})

    @patch("src.notificar_run.requests.post")
    @patch("src.notificar_run.Credentials.from_service_account_info")
    def test_obtener_metricas_ga4_parsea_ayer_y_7d(self, mock_creds, mock_post):
        from unittest.mock import MagicMock
        from src import notificar_run

        creds_inst = MagicMock(token="fake-token")
        mock_creds.return_value = creds_inst
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "rows": [
                {"dimensionValues": [{"value": "ayer"}], "metricValues": [{"value": "17"}]},
                {"dimensionValues": [{"value": "7d"}], "metricValues": [{"value": "98"}]},
            ]
        }
        mock_post.return_value = resp

        with patch.dict(os.environ, {
            "GA4_PROPERTY_ID": "123456789",
            "GOOGLE_SERVICE_ACCOUNT_JSON": '{"type":"service_account"}',
        }):
            out = notificar_run.obtener_metricas_ga4()
        self.assertEqual(out, {"usuarios_ayer": 17, "usuarios_7d": 98})


class ContarDirectorioTests(unittest.TestCase):
    """Conteo real de contar_directorio() — fila sin Estado (legacy, de
    antes de la columna) cuenta como confirmada, mismo criterio que
    RecibeNovedades (ver ROADMAP.md, 11/2026)."""

    @patch("src.notificar_run.get_service")
    def test_clasifica_por_estado_y_legacy_sin_estado_cuenta_confirmado(self, get_service):
        service = Mock()
        get_service.return_value = service
        # Columnas A..O: Id..FechaRechazo (Estado es la N, índice 13).
        fila_legacy = ["id1"]  # sin Activo/Estado/FechaRechazo (fila corta)
        fila_confirmada = ["id2"] + [""] * 11 + ["true", "confirmado", ""]
        fila_borrador = ["id3"] + [""] * 11 + ["false", "borrador", ""]
        fila_descartada = ["id4"] + [""] * 11 + ["false", "descartado", "2026-11-10"]
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": [fila_legacy, fila_confirmada, fila_borrador, fila_descartada]
        }

        from src.notificar_run import contar_directorio
        out = contar_directorio()

        self.assertEqual(out, {"total": 4, "confirmados": 2, "borradores": 1, "rechazados": 1})


class HikerApiCostTests(unittest.TestCase):
    """Costo de HikerAPI por corrida — recomendación #3 de ESTADO.md, sin
    número real en los logs hasta ahora. _hiker_get() es el único punto por
    el que pasan las llamadas pagas."""

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    def test_hiker_get_cuenta_cada_llamada(self, get):
        from src import hiker_pipeline

        hiker_pipeline._llamadas_hikerapi[0] = 0
        hiker_pipeline._hiker_get("https://api.hikerapi.com/v1/algo")
        hiker_pipeline._hiker_get("https://api.hikerapi.com/v1/otra")

        self.assertEqual(hiker_pipeline._llamadas_hikerapi[0], 2)
        self.assertEqual(get.call_count, 2)

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    def test_hiker_get_no_cuenta_la_descarga_de_imagen(self, get):
        # _download_image usa requests.get directo (no _hiker_get) porque
        # baja bytes de una URL ya resuelta, no es una llamada a la API.
        from src import hiker_pipeline

        hiker_pipeline._llamadas_hikerapi[0] = 0
        get.return_value = Mock(status_code=200, content=b"x" * 2000)
        with tempfile.TemporaryDirectory() as tmp:
            hiker_pipeline._download_image("https://cdn.example.com/img.jpg", Path(tmp) / "x.jpg")

        self.assertEqual(hiker_pipeline._llamadas_hikerapi[0], 0)

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "key-rota"})
    def test_hiker_get_cuenta_401_como_error(self, get):
        # Regresión 12/09/2026: una key rota hizo fallar las 179 llamadas
        # de una corrida con 401, pero como cada fuente atrapa su propio
        # error y sigue, el job terminó "success" sin que nada avisara.
        from src import hiker_pipeline

        hiker_pipeline._llamadas_hikerapi[0] = 0
        hiker_pipeline._errores_hikerapi[0] = 0
        get.return_value = Mock(status_code=401)

        hiker_pipeline._hiker_get("https://api.hikerapi.com/v1/algo")
        hiker_pipeline._hiker_get("https://api.hikerapi.com/v1/otra")

        self.assertEqual(hiker_pipeline._llamadas_hikerapi[0], 2)
        self.assertEqual(hiker_pipeline._errores_hikerapi[0], 2)

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "key-buena"})
    def test_hiker_get_no_cuenta_error_en_llamada_200(self, get):
        from src import hiker_pipeline

        hiker_pipeline._llamadas_hikerapi[0] = 0
        hiker_pipeline._errores_hikerapi[0] = 0
        get.return_value = Mock(status_code=200)

        hiker_pipeline._hiker_get("https://api.hikerapi.com/v1/algo")

        self.assertEqual(hiker_pipeline._errores_hikerapi[0], 0)


class ItemG2APostTests(unittest.TestCase):
    """/g2/hashtag/medias reemplaza a v1/top y v2/recent, dados de baja
    por HikerAPI cuando Instagram cerró la feed de hashtags el 10/11/2026
    (ver ROADMAP.md, 18/12). Campos confirmados con datos reales de
    producción, no adivinados de la documentación — por eso vale la pena
    fijarlos con tests, no solo confiar en que el mapeo quedó bien."""

    def _item(self, **overrides):
        base = {
            "code": "ABC123",
            "media_type": 1,
            "image_versions2": {"candidates": [{"url": "https://cdn.example.com/foto.jpg"}]},
            "caption": {"text": "Taller de quincha el sábado"},
            "taken_at": 1700000000,
            "user": {"username": "CuentaDeEjemplo"},
        }
        base.update(overrides)
        return base

    def test_post_foto_usa_candidates(self):
        from src.hiker_pipeline import _item_g2_a_post

        post = _item_g2_a_post(self._item())
        self.assertEqual(post["link"], "https://www.instagram.com/p/ABC123/")
        self.assertEqual(post["image_url"], "https://cdn.example.com/foto.jpg")
        self.assertEqual(post["caption"], "Taller de quincha el sábado")
        self.assertEqual(post["username"], "cuentadeejemplo")

    def test_reel_sin_candidates_usa_thumbnail_del_video(self):
        # Confirmado con datos reales (18/12/2026): un reel/clip no trae
        # 'candidates' en image_versions2, solo el thumbnail del video en
        # additional_candidates.first_frame.
        from src.hiker_pipeline import _item_g2_a_post

        post = _item_g2_a_post(self._item(
            media_type=2,
            image_versions2={
                "additional_candidates": {
                    "first_frame": {"url": "https://cdn.example.com/thumb_video.jpg"}
                }
            },
        ))
        self.assertEqual(post["image_url"], "https://cdn.example.com/thumb_video.jpg")

    def test_sin_code_se_descarta(self):
        from src.hiker_pipeline import _item_g2_a_post

        self.assertIsNone(_item_g2_a_post(self._item(code=None)))

    def test_sin_ninguna_imagen_se_descarta(self):
        from src.hiker_pipeline import _item_g2_a_post

        self.assertIsNone(_item_g2_a_post(self._item(image_versions2={})))

    def test_location_se_propaga(self):
        from src.hiker_pipeline import _item_g2_a_post

        post = _item_g2_a_post(self._item(location={
            "lat": -31.4, "lng": -58.03, "name": "Concordia, Entre Rios", "address": "",
        }))
        self.assertEqual(post["lat"], -31.4)
        self.assertEqual(post["location_name"], "Concordia, Entre Rios")

    @patch("src.hiker_pipeline.requests.get")
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    def test_fetch_hashtag_posts_g2_descarta_items_sin_imagen(self, get):
        from src.hiker_pipeline import fetch_hashtag_posts_g2

        get.return_value = Mock(status_code=200, json=lambda: {
            "response": {
                "items": [
                    self._item(code="CONIMAGEN"),
                    self._item(code="SINIMAGEN", image_versions2={}),
                ],
                "more_available": True,
            },
            "next_page_id": "abc",
        })

        posts = fetch_hashtag_posts_g2("quincha")

        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["link"], "https://www.instagram.com/p/CONIMAGEN/")
        params = get.call_args.kwargs["params"]
        self.assertEqual(params, {"name": "quincha"})


class DescartesPreIaTests(unittest.TestCase):
    """Regresión del hallazgo del 31/10/2026 (ver ROADMAP.md): una corrida
    real analizó 6.548 posts crudos y solo 2 llegaron a loguearse en
    extraer_evento, sin ningún contador que dijera cuál de los filtros
    previos a la IA (duplicado, cuenta excluida, post viejo, idioma,
    país temprano) se comía el resto."""

    def setUp(self):
        from src import hiker_pipeline
        hiker_pipeline._descartes_pre_ia.clear()

    def test_duplicado_por_shortcode(self):
        from src import hiker_pipeline

        post = {"link": "https://www.instagram.com/p/DUP111/", "image_url": "https://x.test/i.jpg",
                "caption": "", "username": "cuenta_x"}
        evento = hiker_pipeline.procesar_post(post, {"DUP111"})

        self.assertIsNone(evento)
        self.assertEqual(hiker_pipeline._descartes_pre_ia, {"duplicado": 1})

    def test_cuenta_excluida(self):
        from src import hiker_pipeline

        post = {"link": "https://www.instagram.com/p/EXC222/", "image_url": "https://x.test/i.jpg",
                "caption": "", "username": "cuenta_mala"}
        evento = hiker_pipeline.procesar_post(post, set(), cuentas_excluidas={"cuenta_mala"})

        self.assertIsNone(evento)
        self.assertEqual(hiker_pipeline._descartes_pre_ia, {"cuenta_excluida": 1})

    def test_post_antiguo(self):
        from src import hiker_pipeline

        hace_200_dias = (datetime.now(timezone.utc) - timedelta(days=200)).timestamp()
        post = {"link": "https://www.instagram.com/p/OLD333/", "image_url": "https://x.test/i.jpg",
                "caption": "", "username": "cuenta_x", "taken_at_ts": hace_200_dias}
        evento = hiker_pipeline.procesar_post(post, set())

        self.assertIsNone(evento)
        self.assertEqual(hiker_pipeline._descartes_pre_ia, {"post_antiguo": 1})

    def test_idioma_extranjero(self):
        from src import hiker_pipeline

        post = {"link": "https://www.instagram.com/p/ENG444/", "image_url": "https://x.test/i.jpg",
                "caption": "Join our amazing workshop now, register today for this class",
                "username": "cuenta_x"}
        evento = hiker_pipeline.procesar_post(post, set())

        self.assertIsNone(evento)
        self.assertEqual(hiker_pipeline._descartes_pre_ia, {"idioma_extranjero": 1})

    def test_pais_no_argentina_temprano(self):
        from src import hiker_pipeline

        post = {"link": "https://www.instagram.com/p/URU555/", "image_url": "https://x.test/i.jpg",
                "caption": "Taller de bioconstrucción en Montevideo, Uruguay",
                "username": "cuenta_x"}
        evento = hiker_pipeline.procesar_post(post, set())

        self.assertIsNone(evento)
        self.assertEqual(hiker_pipeline._descartes_pre_ia, {"pais_no_argentina_temprano": 1})

    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline._download_image", return_value=False)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_post_que_pasa_los_filtros_no_cuenta_descarte(self, extraer_evento, download_image, subir_imagen):
        from src import hiker_pipeline

        extraer_evento.return_value = {
            "es_evento": True, "nombre": "Minga de quincha", "fecha_inicio": "10/12/2026",
            "provincia": "Córdoba", "direccion": None, "contacto": None,
            "pais": "Argentina", "confianza": "alta",
        }
        post = {"link": "https://www.instagram.com/p/OK666/", "image_url": "https://x.test/i.jpg",
                "caption": "Minga de quincha en Córdoba, vení con herramientas",
                "username": "cuenta_x"}

        evento = hiker_pipeline.procesar_post(post, set(), today=date(2026, 12, 10))

        self.assertIsNotNone(evento)
        self.assertEqual(hiker_pipeline._descartes_pre_ia, {})


class SubirImagenADriveTests(unittest.TestCase):
    """Nombre del archivo en Drive (ver ROADMAP.md, 11/2026) — reportado en
    producción: todos los archivos se llamaban literalmente "evento.jpg",
    indistinguibles entre sí después de meses de corridas."""

    @patch("src.hiker_pipeline.requests.post")
    @patch.dict(os.environ, {
        "APPS_SCRIPT_URL": "https://script.google.com/x",
        "APPS_SCRIPT_SHARED_SECRET": "shh",
    })
    def test_usa_nombre_base_pasado_en_vez_de_evento_fijo(self, post):
        from src import hiker_pipeline

        post.return_value = Mock(json=lambda: {"success": True, "url": "https://drive/x"})

        hiker_pipeline.subir_imagen_a_drive(b"bytes", "image/png", nombre_base="ABC123xyz")

        payload = json.loads(post.call_args.kwargs["data"])
        self.assertEqual(payload["imagen_nombre"], "ABC123xyz.png")

    @patch("src.hiker_pipeline.requests.post")
    @patch.dict(os.environ, {
        "APPS_SCRIPT_URL": "https://script.google.com/x",
        "APPS_SCRIPT_SHARED_SECRET": "shh",
    })
    def test_sin_nombre_base_usa_evento_como_antes(self, post):
        # Compatibilidad: reparar_imagenes.py cae acá si instagram_shortcode()
        # no encuentra uno (link con formato inesperado).
        from src import hiker_pipeline

        post.return_value = Mock(json=lambda: {"success": True, "url": "https://drive/x"})

        hiker_pipeline.subir_imagen_a_drive(b"bytes", "image/jpeg")

        payload = json.loads(post.call_args.kwargs["data"])
        self.assertEqual(payload["imagen_nombre"], "evento.jpg")


class AvisarEventoPublicadoTests(unittest.TestCase):
    """Aviso por mail al organizador de que su evento ya se publicó — ver
    ROADMAP.md, 09/2026. Solo se dispara cuando HikerAPI trajo un email
    público de la cuenta que originó el evento; no hay confirmación por
    click, el email ya alcanzó para publicar directo."""

    @patch.dict(os.environ, {}, clear=True)
    def test_sin_config_de_apps_script_no_intenta_nada(self):
        from src import hiker_pipeline

        resultado = hiker_pipeline.avisar_evento_publicado(
            {"nombre": "Taller"}, "org@ejemplo.com"
        )
        self.assertFalse(resultado)

    @patch("src.hiker_pipeline.requests.post")
    @patch.dict(os.environ, {
        "APPS_SCRIPT_URL": "https://script.google.com/x",
        "APPS_SCRIPT_SHARED_SECRET": "shh",
    })
    def test_manda_nombre_y_email_al_apps_script(self, post):
        from src import hiker_pipeline

        post.return_value = Mock(json=lambda: {"success": True})
        evento = {"nombre": "Taller de Barro"}

        resultado = hiker_pipeline.avisar_evento_publicado(evento, "org@ejemplo.com")

        self.assertTrue(resultado)
        payload = json.loads(post.call_args.kwargs["data"])
        self.assertEqual(payload["accion"], "avisar_evento_publicado")
        self.assertEqual(payload["secreto"], "shh")
        self.assertEqual(payload["email"], "org@ejemplo.com")
        self.assertEqual(payload["nombre"], "Taller de Barro")
        # Por default (sin pasar los flags) no invita de nuevo ni agradece
        # de más — el llamador decide con los datos que ya tiene.
        self.assertFalse(payload["yaEnDirectorio"])
        self.assertFalse(payload["yaTaggeado"])

    @patch("src.hiker_pipeline.requests.post")
    @patch.dict(os.environ, {
        "APPS_SCRIPT_URL": "https://script.google.com/x",
        "APPS_SCRIPT_SHARED_SECRET": "shh",
    })
    def test_manda_ya_en_directorio_y_ya_taggeado_al_apps_script(self, post):
        from src import hiker_pipeline

        post.return_value = Mock(json=lambda: {"success": True})

        hiker_pipeline.avisar_evento_publicado(
            {"nombre": "Taller de Barro"}, "org@ejemplo.com",
            ya_en_directorio=True, ya_taggeado=True,
        )

        payload = json.loads(post.call_args.kwargs["data"])
        self.assertTrue(payload["yaEnDirectorio"])
        self.assertTrue(payload["yaTaggeado"])

    @patch("src.hiker_pipeline.requests.post")
    @patch.dict(os.environ, {
        "APPS_SCRIPT_URL": "https://script.google.com/x",
        "APPS_SCRIPT_SHARED_SECRET": "shh",
    })
    def test_apps_script_caido_no_rompe_la_corrida(self, post):
        from src import hiker_pipeline

        post.side_effect = RuntimeError("timeout")

        resultado = hiker_pipeline.avisar_evento_publicado(
            {"nombre": "Taller"}, "org@ejemplo.com"
        )
        self.assertFalse(resultado)


class IntentarPublicarConEmailTests(unittest.TestCase):
    """_intentar_publicar_con_email: desde 16/09 corre para CUALQUIER
    evento con email conocido (hashtag o cuenta_seguida), no solo los de
    cuentas_seguidas — ver ROADMAP.md."""

    def _evento(self, **extra):
        base = {"estado": "pendiente_confirmacion", "activo": False,
                "nombre": "Taller de Barro", "username": "organizador_x"}
        base.update(extra)
        return base

    @patch("src.hiker_pipeline.avisar_evento_publicado", return_value=True)
    def test_email_ya_cacheado_publica_y_avisa_sin_resolver(self, avisar):
        from src import hiker_pipeline

        evento = self._evento()
        validaciones, detalle = [0], []
        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_x": "org@ejemplo.com"}, set(),
            {}, {}, {}, validaciones, detalle, resolver_si_falta=False,
        )

        self.assertEqual(evento["estado"], "confirmado")
        self.assertTrue(evento["activo"])
        avisar.assert_called_once_with(evento, "org@ejemplo.com", False, False)
        self.assertEqual(validaciones, [1])
        self.assertEqual(detalle, [{"email": "org@ejemplo.com", "nombre": "Taller de Barro"}])

    @patch("src.hiker_pipeline.resolver_user_id_pais_y_email")
    @patch("src.hiker_pipeline.avisar_evento_publicado", return_value=True)
    def test_sin_email_cacheado_pero_resolver_si_falta_resuelve_y_cachea(self, avisar, resolver):
        from src import hiker_pipeline

        resolver.return_value = (999, "", "nuevo@ejemplo.com")
        evento = self._evento()
        email_cacheado, ids_nuevos, pais_nuevos, email_nuevos = {}, {}, {}, {}
        validaciones, detalle = [0], []

        hiker_pipeline._intentar_publicar_con_email(
            evento, email_cacheado, set(),
            ids_nuevos, pais_nuevos, email_nuevos, validaciones, detalle,
            resolver_si_falta=True,
        )

        resolver.assert_called_once_with("organizador_x")
        self.assertEqual(evento["estado"], "confirmado")
        self.assertEqual(email_cacheado["organizador_x"], "nuevo@ejemplo.com")
        self.assertEqual(email_nuevos["organizador_x"], "nuevo@ejemplo.com")
        self.assertEqual(ids_nuevos["organizador_x"], 999)
        avisar.assert_called_once_with(evento, "nuevo@ejemplo.com", False, False)

    @patch("src.hiker_pipeline.resolver_user_id_pais_y_email")
    @patch("src.hiker_pipeline.avisar_evento_publicado")
    def test_sin_email_y_sin_resolver_si_falta_no_hace_nada(self, avisar, resolver):
        from src import hiker_pipeline

        evento = self._evento()
        hiker_pipeline._intentar_publicar_con_email(
            evento, {}, set(), {}, {}, {}, [0], [], resolver_si_falta=False,
        )

        resolver.assert_not_called()
        avisar.assert_not_called()
        self.assertEqual(evento["estado"], "pendiente_confirmacion")

    @patch("src.hiker_pipeline.resolver_user_id_pais_y_email", return_value=(None, "", ""))
    @patch("src.hiker_pipeline.avisar_evento_publicado")
    def test_resolver_sin_email_publico_deja_pendiente(self, avisar, resolver):
        from src import hiker_pipeline

        evento = self._evento()
        hiker_pipeline._intentar_publicar_con_email(
            evento, {}, set(), {}, {}, {}, [0], [], resolver_si_falta=True,
        )

        avisar.assert_not_called()
        self.assertEqual(evento["estado"], "pendiente_confirmacion")

    @patch("src.hiker_pipeline.resolver_user_id_pais_y_email", side_effect=RuntimeError("401"))
    @patch("src.hiker_pipeline.avisar_evento_publicado")
    def test_error_resolviendo_no_rompe_y_deja_pendiente(self, avisar, resolver):
        from src import hiker_pipeline

        evento = self._evento()
        hiker_pipeline._intentar_publicar_con_email(
            evento, {}, set(), {}, {}, {}, [0], [], resolver_si_falta=True,
        )

        avisar.assert_not_called()
        self.assertEqual(evento["estado"], "pendiente_confirmacion")

    @patch("src.hiker_pipeline.avisar_evento_publicado")
    def test_evento_que_no_esta_pendiente_no_se_toca(self, avisar):
        from src import hiker_pipeline

        evento = self._evento(estado="confirmado")
        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_x": "org@ejemplo.com"}, set(), {}, {}, {}, [0], [],
        )

        avisar.assert_not_called()

    @patch("src.hiker_pipeline.avisar_evento_publicado")
    def test_sin_username_no_hace_nada(self, avisar):
        from src import hiker_pipeline

        evento = self._evento(username="")
        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_x": "org@ejemplo.com"}, set(), {}, {}, {}, [0], [],
        )

        avisar.assert_not_called()
        self.assertEqual(evento["estado"], "pendiente_confirmacion")

    @patch("src.hiker_pipeline.avisar_evento_publicado", return_value=True)
    def test_tope_alcanzado_publica_pero_no_manda_mail(self, avisar):
        from src import hiker_pipeline

        evento = self._evento()
        validaciones = [hiker_pipeline._MAX_VALIDACIONES_ORGANIZADOR_POR_CORRIDA]
        detalle = []
        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_x": "org@ejemplo.com"}, set(), {}, {}, {},
            validaciones, detalle,
        )

        self.assertEqual(evento["estado"], "confirmado")
        self.assertTrue(evento["activo"])
        avisar.assert_not_called()
        self.assertEqual(detalle, [])

    @patch("src.hiker_pipeline.avisar_evento_publicado", return_value=True)
    def test_no_deduplica_por_cuenta_manda_de_nuevo(self, avisar):
        """A pedido explícito: si a la cuenta ya se le mandó un aviso antes
        (en esta corrida u otra), un evento nuevo de esa misma cuenta igual
        manda el suyo — no hay supresión por cuenta ya avisada."""
        from src import hiker_pipeline

        validaciones, detalle = [1], [{"email": "org@ejemplo.com", "nombre": "Evento anterior"}]
        evento = self._evento(nombre="Evento nuevo")
        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_x": "org@ejemplo.com"}, set(), {}, {}, {},
            validaciones, detalle,
        )

        self.assertEqual(avisar.call_count, 1)
        self.assertEqual(validaciones, [2])
        self.assertEqual(len(detalle), 2)

    @patch("src.hiker_pipeline.avisar_evento_publicado", return_value=True)
    def test_pasa_ya_en_directorio_y_ya_taggeado(self, avisar):
        from src import hiker_pipeline

        evento = self._evento(ya_taggeado_hayminga=True)
        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_x": "Org@Ejemplo.com"}, {"org@ejemplo.com"},
            {}, {}, {}, [0], [],
        )

        avisar.assert_called_once_with(evento, "Org@Ejemplo.com", True, True)


class BackfillCuentasEmailTests(unittest.TestCase):
    """Script manual de una sola corrida: completa País/Email para cuentas
    de CuentasIds cacheadas antes de que existieran estos campos (ver
    ROADMAP.md, 14/09)."""

    @patch("src.backfill_cuentas_email.get_service")
    @patch("src.backfill_cuentas_email._cuentas_seguidas_activas", return_value={"cuenta_a", "cuenta_b"})
    @patch("src.backfill_cuentas_email.resolver_user_id_pais_y_email")
    @patch("src.backfill_cuentas_email.actualizar_cuentas_ids")
    @patch("src.backfill_cuentas_email.cargar_cuentas_ids", return_value={"cuenta_a": 111, "cuenta_b": 222})
    @patch("src.backfill_cuentas_email.cargar_cuentas_pais", return_value={"cuenta_a": "Argentina"})
    @patch("src.backfill_cuentas_email.cargar_cuentas_email", return_value={})
    def test_dry_run_no_llama_a_hikerapi(
        self, cuentas_email, cuentas_pais, cuentas_ids, actualizar, resolver, activas, get_service,
    ):
        from src import backfill_cuentas_email

        backfill_cuentas_email.backfill(dry_run=True)

        resolver.assert_not_called()
        actualizar.assert_not_called()

    @patch("src.backfill_cuentas_email.get_service")
    @patch("src.backfill_cuentas_email._cuentas_seguidas_activas", return_value={"cuenta_a", "cuenta_b"})
    @patch("src.backfill_cuentas_email.resolver_user_id_pais_y_email")
    @patch("src.backfill_cuentas_email.actualizar_cuentas_ids")
    @patch("src.backfill_cuentas_email.cargar_cuentas_ids", return_value={"cuenta_a": 111, "cuenta_b": 222})
    @patch("src.backfill_cuentas_email.cargar_cuentas_pais", return_value={"cuenta_a": "Argentina"})
    @patch("src.backfill_cuentas_email.cargar_cuentas_email", return_value={})
    def test_escribir_solo_resuelve_cuentas_incompletas(
        self, cuentas_email, cuentas_pais, cuentas_ids, actualizar, resolver, activas, get_service,
    ):
        from src import backfill_cuentas_email

        # cuenta_a ya tiene país (falta email); cuenta_b no tiene ninguno.
        resolver.side_effect = [
            (111, "Argentina", "a@ejemplo.com"),
            (222, "", "b@ejemplo.com"),
        ]

        backfill_cuentas_email.backfill(dry_run=False)

        self.assertEqual(resolver.call_count, 2)
        actualizar.assert_called_once_with(
            get_service.return_value,
            {"cuenta_a": "Argentina"},
            {"cuenta_a": "a@ejemplo.com", "cuenta_b": "b@ejemplo.com"},
        )

    @patch("src.backfill_cuentas_email.get_service")
    @patch("src.backfill_cuentas_email._cuentas_seguidas_activas", return_value={"cuenta_a"})
    @patch("src.backfill_cuentas_email.resolver_user_id_pais_y_email", side_effect=RuntimeError("401"))
    @patch("src.backfill_cuentas_email.actualizar_cuentas_ids")
    @patch("src.backfill_cuentas_email.cargar_cuentas_ids", return_value={"cuenta_a": 111})
    @patch("src.backfill_cuentas_email.cargar_cuentas_pais", return_value={})
    @patch("src.backfill_cuentas_email.cargar_cuentas_email", return_value={})
    def test_error_en_una_cuenta_no_frena_el_resto(
        self, cuentas_email, cuentas_pais, cuentas_ids, actualizar, resolver, activas, get_service,
    ):
        from src import backfill_cuentas_email

        backfill_cuentas_email.backfill(dry_run=False)

        actualizar.assert_called_once_with(get_service.return_value, {}, {})

    @patch("src.backfill_cuentas_email.get_service")
    @patch("src.backfill_cuentas_email._cuentas_seguidas_activas", return_value={"cuenta_activa"})
    @patch("src.backfill_cuentas_email.resolver_user_id_pais_y_email")
    @patch("src.backfill_cuentas_email.actualizar_cuentas_ids")
    @patch("src.backfill_cuentas_email.cargar_cuentas_ids",
           return_value={"cuenta_activa": 111, "cuenta_vieja_del_bug": 222})
    @patch("src.backfill_cuentas_email.cargar_cuentas_pais", return_value={})
    @patch("src.backfill_cuentas_email.cargar_cuentas_email", return_value={})
    def test_ignora_cuentas_cacheadas_que_ya_no_estan_en_config(
        self, cuentas_email, cuentas_pais, cuentas_ids, actualizar, resolver, activas, get_service,
    ):
        """CuentasIds arrastra cuentas que ya no se siguen (ej. las ~515 del
        bug de curar_fuentes de agosto) — no hay que gastar HikerAPI en
        resolverlas si el pipeline nunca las va a usar."""
        from src import backfill_cuentas_email

        resolver.return_value = (111, "Argentina", "a@ejemplo.com")

        backfill_cuentas_email.backfill(dry_run=False)

        resolver.assert_called_once_with("cuenta_activa")


class AvisarOrganizadoresRetroactivoTests(unittest.TestCase):
    """Backfill manual del aviso por mail para eventos ya publicados que
    en su momento no lo dispararon (ej. eventos de hashtag antes del fix
    del 16/09) — ver ROADMAP.md."""

    def _fila(self, activo="true", estado="confirmado", nombre="Taller de Barro",
              username="organizador_x", fecha_descubrimiento="2026-09-16",
              hashtags_post=""):
        from src.sheets import COLUMNS
        fila = [""] * len(COLUMNS)
        fila[0] = activo
        fila[1] = nombre
        fila[16] = estado
        fila[20] = fecha_descubrimiento
        fila[23] = hashtags_post
        fila[24] = username
        return fila

    def test_eventos_elegibles_filtra_por_estado_activo_username_y_fecha(self):
        from src import avisar_organizadores_retroactivo as m

        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": [
                self._fila(),  # elegible
                self._fila(estado="pendiente_confirmacion"),  # no confirmado
                self._fila(activo="false"),  # no activo
                self._fila(username=""),  # sin cuenta de origen
                self._fila(fecha_descubrimiento="2026-09-01"),  # antes del corte
            ]
        }

        elegibles = m.eventos_elegibles(service, desde=date(2026, 9, 15))

        self.assertEqual(len(elegibles), 1)
        self.assertEqual(elegibles[0]["username"], "organizador_x")

    def test_lunes_de_esta_semana(self):
        from src import avisar_organizadores_retroactivo as m

        # 16/09/2026 es miércoles -> el lunes de esa semana es 14/09.
        self.assertEqual(m.lunes_de_esta_semana(date(2026, 9, 16)), date(2026, 9, 14))
        self.assertEqual(m.lunes_de_esta_semana(date(2026, 9, 14)), date(2026, 9, 14))

    def test_un_evento_por_cuenta_se_queda_con_el_mas_reciente(self):
        from src import avisar_organizadores_retroactivo as m

        eventos = [
            {"nombre": "Viejo", "username": "cuenta_a", "fecha_descubrimiento": date(2026, 1, 1)},
            {"nombre": "Nuevo", "username": "cuenta_a", "fecha_descubrimiento": date(2026, 9, 1)},
            {"nombre": "Único", "username": "cuenta_b", "fecha_descubrimiento": date(2026, 5, 1)},
        ]

        resultado = m.un_evento_por_cuenta(eventos)

        por_username = {e["username"]: e["nombre"] for e in resultado}
        self.assertEqual(por_username, {"cuenta_a": "Nuevo", "cuenta_b": "Único"})

    @patch("src.avisar_organizadores_retroactivo.get_service")
    @patch("src.avisar_organizadores_retroactivo.avisar_evento_publicado")
    @patch("src.avisar_organizadores_retroactivo.resolver_user_id_pais_y_email")
    @patch("src.avisar_organizadores_retroactivo.eventos_elegibles")
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_ids", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_email", return_value={"organizador_x": "org@ejemplo.com"})
    @patch("src.avisar_organizadores_retroactivo.cargar_emails_directorio", return_value=set())
    def test_dry_run_no_manda_ni_escribe(
        self, dirio, email_cache, ids_cache, elegibles, resolver, avisar, get_service,
    ):
        from src import avisar_organizadores_retroactivo as m

        elegibles.return_value = [{"nombre": "Taller", "username": "organizador_x", "hashtags_post": ""}]

        enviados = m.avisar(dry_run=True)

        resolver.assert_not_called()
        avisar.assert_not_called()
        self.assertEqual(enviados, 1)

    @patch("src.avisar_organizadores_retroactivo.guardar_cuentas_ids")
    @patch("src.avisar_organizadores_retroactivo.actualizar_cuentas_ids")
    @patch("src.avisar_organizadores_retroactivo.get_service")
    @patch("src.avisar_organizadores_retroactivo.avisar_evento_publicado", return_value=True)
    @patch("src.avisar_organizadores_retroactivo.resolver_user_id_pais_y_email")
    @patch("src.avisar_organizadores_retroactivo.eventos_elegibles")
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_ids", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_email", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_emails_directorio", return_value={"org@ejemplo.com"})
    def test_resuelve_email_faltante_y_cachea_como_cuenta_nueva(
        self, dirio, email_cache, ids_cache, elegibles, resolver, avisar, get_service,
        actualizar, guardar,
    ):
        from src import avisar_organizadores_retroactivo as m

        elegibles.return_value = [{"nombre": "Taller", "username": "organizador_nuevo", "hashtags_post": "#hayminga"}]
        resolver.return_value = (555, "", "org@ejemplo.com")

        enviados = m.avisar(dry_run=False)

        resolver.assert_called_once_with("organizador_nuevo")
        avisar.assert_called_once_with(
            elegibles.return_value[0], "org@ejemplo.com", True, True,
        )
        guardar.assert_called_once_with(
            get_service.return_value,
            {"organizador_nuevo": 555}, {}, {"organizador_nuevo": "org@ejemplo.com"},
        )
        actualizar.assert_called_once_with(get_service.return_value, {}, {})
        self.assertEqual(enviados, 1)

    @patch("src.avisar_organizadores_retroactivo.guardar_cuentas_ids")
    @patch("src.avisar_organizadores_retroactivo.actualizar_cuentas_ids")
    @patch("src.avisar_organizadores_retroactivo.get_service")
    @patch("src.avisar_organizadores_retroactivo.avisar_evento_publicado", return_value=True)
    @patch("src.avisar_organizadores_retroactivo.resolver_user_id_pais_y_email")
    @patch("src.avisar_organizadores_retroactivo.eventos_elegibles")
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_ids", return_value={"organizador_viejo": 111})
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_email", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_emails_directorio", return_value=set())
    def test_cuenta_ya_cacheada_sin_email_usa_actualizar_no_guardar(
        self, dirio, email_cache, ids_cache, elegibles, resolver, avisar, get_service,
        actualizar, guardar,
    ):
        from src import avisar_organizadores_retroactivo as m

        elegibles.return_value = [{"nombre": "Taller", "username": "organizador_viejo", "hashtags_post": ""}]
        resolver.return_value = (111, "Argentina", "viejo@ejemplo.com")

        m.avisar(dry_run=False)

        actualizar.assert_called_once_with(
            get_service.return_value,
            {"organizador_viejo": "Argentina"}, {"organizador_viejo": "viejo@ejemplo.com"},
        )
        guardar.assert_called_once_with(get_service.return_value, {}, {}, {})

    @patch("src.avisar_organizadores_retroactivo.get_service")
    @patch("src.avisar_organizadores_retroactivo.avisar_evento_publicado")
    @patch("src.avisar_organizadores_retroactivo.resolver_user_id_pais_y_email", return_value=(None, "", ""))
    @patch("src.avisar_organizadores_retroactivo.eventos_elegibles")
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_ids", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_email", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_emails_directorio", return_value=set())
    def test_sin_email_publico_se_saltea(
        self, dirio, email_cache, ids_cache, elegibles, resolver, avisar, get_service,
    ):
        from src import avisar_organizadores_retroactivo as m

        elegibles.return_value = [{"nombre": "Taller", "username": "sin_email", "hashtags_post": ""}]

        enviados = m.avisar(dry_run=False)

        avisar.assert_not_called()
        self.assertEqual(enviados, 0)

    @patch("src.avisar_organizadores_retroactivo.guardar_cuentas_ids")
    @patch("src.avisar_organizadores_retroactivo.actualizar_cuentas_ids")
    @patch("src.avisar_organizadores_retroactivo.get_service")
    @patch("src.avisar_organizadores_retroactivo.avisar_evento_publicado", return_value=True)
    @patch("src.avisar_organizadores_retroactivo.resolver_user_id_pais_y_email")
    @patch("src.avisar_organizadores_retroactivo.eventos_elegibles")
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_ids", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_email",
           return_value={"cuenta_a": "a@ejemplo.com", "cuenta_b": "b@ejemplo.com", "cuenta_c": "c@ejemplo.com"})
    @patch("src.avisar_organizadores_retroactivo.cargar_emails_directorio", return_value=set())
    def test_respeta_limite(
        self, dirio, email_cache, ids_cache, elegibles, resolver, avisar, get_service,
        actualizar, guardar,
    ):
        from src import avisar_organizadores_retroactivo as m

        elegibles.return_value = [
            {"nombre": "Uno", "username": "cuenta_a", "hashtags_post": ""},
            {"nombre": "Dos", "username": "cuenta_b", "hashtags_post": ""},
            {"nombre": "Tres", "username": "cuenta_c", "hashtags_post": ""},
        ]

        enviados = m.avisar(dry_run=False, limite=2)

        self.assertEqual(avisar.call_count, 2)
        self.assertEqual(enviados, 2)
        resolver.assert_not_called()

    @patch("src.avisar_organizadores_retroactivo.get_service")
    @patch("src.avisar_organizadores_retroactivo.avisar_evento_publicado", return_value=True)
    @patch("src.avisar_organizadores_retroactivo.resolver_user_id_pais_y_email")
    @patch("src.avisar_organizadores_retroactivo.eventos_elegibles")
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_ids", return_value={})
    @patch("src.avisar_organizadores_retroactivo.cargar_cuentas_email",
           return_value={"cuenta_muchos_eventos": "org@ejemplo.com", "otra_cuenta": "otro@ejemplo.com"})
    @patch("src.avisar_organizadores_retroactivo.cargar_emails_directorio", return_value=set())
    def test_uno_por_cuenta_manda_un_solo_mail_por_organizador(
        self, dirio, email_cache, ids_cache, elegibles, resolver, avisar, get_service,
    ):
        from src import avisar_organizadores_retroactivo as m

        elegibles.return_value = [
            {"nombre": "Evento viejo", "username": "cuenta_muchos_eventos",
             "hashtags_post": "", "fecha_descubrimiento": date(2026, 1, 1)},
            {"nombre": "Evento reciente", "username": "cuenta_muchos_eventos",
             "hashtags_post": "", "fecha_descubrimiento": date(2026, 9, 1)},
            {"nombre": "Otro organizador", "username": "otra_cuenta",
             "hashtags_post": "", "fecha_descubrimiento": date(2026, 5, 1)},
        ]

        enviados = m.avisar(dry_run=False, uno_por_cuenta=True)

        self.assertEqual(enviados, 2)
        nombres_mandados = {c.args[0]["nombre"] for c in avisar.call_args_list}
        self.assertEqual(nombres_mandados, {"Evento reciente", "Otro organizador"})
        resolver.assert_not_called()


class CandidatosHashtagsTests(unittest.TestCase):
    """analizar() no debe llamar a HikerAPI/Gemini/Claude — solo lee la
    hoja de Sheets (ya mockeada acá) y config.json local."""

    def _fila(self, estado="confirmado", hashtags_post=""):
        from src.sheets import COLUMNS
        fila = [""] * len(COLUMNS)
        fila[16] = estado
        fila[23] = hashtags_post
        return fila

    def _analizar_con(self, hashtags_config, filas):
        from src import candidatos_hashtags

        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                Path("config.json").write_text(json.dumps({"hashtags": hashtags_config}))
                service = Mock()
                service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
                    "values": filas
                }
                return candidatos_hashtags.analizar(service=service)
            finally:
                os.chdir(cwd)

    def test_ignora_hashtags_ya_configurados(self):
        candidatos = self._analizar_con(
            hashtags_config=["bioconstruccion"],
            filas=[
                self._fila(hashtags_post="#bioconstruccion #tapial"),
                self._fila(hashtags_post="#bioconstruccion #tapial"),
            ],
        )
        self.assertEqual([c[0] for c in candidatos], ["tapial"])

    def test_ignora_eventos_no_confirmados(self):
        candidatos = self._analizar_con(
            hashtags_config=[],
            filas=[
                self._fila(estado="pendiente_confirmacion", hashtags_post="#quincha #quincha"),
                self._fila(estado="pendiente_confirmacion", hashtags_post="#quincha"),
            ],
        )
        self.assertEqual(candidatos, [])

    def test_requiere_minimo_de_eventos_distintos(self):
        candidatos = self._analizar_con(
            hashtags_config=[],
            filas=[self._fila(hashtags_post="#adoberos")],  # un solo evento
        )
        self.assertEqual(candidatos, [])

    def test_no_cuenta_dos_veces_el_mismo_hashtag_repetido_en_una_fila(self):
        candidatos = self._analizar_con(
            hashtags_config=[],
            filas=[
                self._fila(hashtags_post="#adoberos #adoberos #adoberos"),
                self._fila(hashtags_post="#adoberos"),
            ],
        )
        self.assertEqual(candidatos, [("adoberos", 2)])

    def test_excluye_ruido_generico(self):
        candidatos = self._analizar_con(
            hashtags_config=[],
            filas=[
                self._fila(hashtags_post="#permacultura #superadobe"),
                self._fila(hashtags_post="#permacultura #superadobe"),
            ],
        )
        self.assertEqual([c[0] for c in candidatos], ["superadobe"])

    def test_ordena_de_mas_a_menos_frecuente(self):
        candidatos = self._analizar_con(
            hashtags_config=[],
            filas=[
                self._fila(hashtags_post="#quincha"),
                self._fila(hashtags_post="#quincha"),
                self._fila(hashtags_post="#quincha #adobe"),
                self._fila(hashtags_post="#adobe"),
                self._fila(hashtags_post="#adobe"),
                self._fila(hashtags_post="#adobe"),
            ],
        )
        self.assertEqual(candidatos, [("adobe", 4), ("quincha", 3)])


class CandidatosTecnicasTests(unittest.TestCase):
    """Igual que CandidatosHashtagsTests: solo lee la hoja (mockeada acá),
    no toca HikerAPI ni ningún proveedor de IA."""

    def _fila(self, nombre="", descripcion="", estado="confirmado"):
        from src.sheets import COLUMNS
        fila = [""] * len(COLUMNS)
        fila[1] = nombre
        fila[8] = descripcion
        fila[16] = estado
        return fila

    def _analizar_con(self, filas):
        from src import candidatos_tecnicas

        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": filas
        }
        return candidatos_tecnicas.analizar(service=service)

    def test_solo_cuenta_eventos_confirmados(self):
        candidatos, _ = self._analizar_con([
            self._fila(nombre="Taller de quincha"),
            self._fila(nombre="Taller de quincha", estado="descartado"),
            self._fila(nombre="Taller de quincha", estado="pendiente_confirmacion"),
        ])
        self.assertEqual(candidatos, [("quincha", 1)])

    def test_no_cuenta_dos_veces_la_misma_tecnica_en_un_evento(self):
        # nombre y descripción mencionan lo mismo: es UN evento, no dos.
        candidatos, _ = self._analizar_con([
            self._fila(nombre="Taller de quincha",
                       descripcion="Aprendemos quincha con técnica de quincha liviana"),
        ])
        self.assertEqual(candidatos, [("quincha", 1)])

    def test_agrupa_sinonimos_bajo_la_tecnica_canonica(self):
        candidatos, _ = self._analizar_con([
            self._fila(nombre="Curso de cubiertas vivas"),
            self._fila(nombre="Taller de techo verde"),
        ])
        self.assertEqual(candidatos, [("techo verde", 2)])

    def test_no_descarta_tecnicas_de_un_solo_evento(self):
        """A diferencia de candidatos_hashtags (donde frecuencia 1 = ruido),
        una técnica que aparece una vez es real, solo tiene poca oferta.
        Filtrarla borraría del vocabulario justo lo más específico."""
        candidatos, _ = self._analizar_con([
            self._fila(nombre="Curso de superadobe"),
        ])
        self.assertEqual(candidatos, [("superadobe", 1)])

    def test_ignora_el_nombre_del_rubro_como_si_fuera_tecnica(self):
        candidatos, _ = self._analizar_con([
            self._fila(nombre="Taller de Bioconstrucción",
                       descripcion="Introducción a la bioarquitectura"),
        ])
        self.assertEqual(candidatos, [])

    def test_matchea_tipografia_fancy_de_instagram(self):
        # Los títulos gritados del feed vienen en unicode matemático.
        candidatos, _ = self._analizar_con([
            self._fila(nombre="𝗧𝗔𝗟𝗟𝗘𝗥 𝗗𝗘 𝗤𝗨𝗜𝗡𝗖𝗛𝗔"),
        ])
        self.assertEqual(candidatos, [("quincha", 1)])

    def test_reporta_eventos_sin_tecnica_para_descubrir_vocabulario(self):
        _, sin_clasificar = self._analizar_con([
            self._fila(nombre="Taller de quincha"),
            self._fila(nombre="Geometrías Orgánicas en Techos"),
        ])
        self.assertEqual(sin_clasificar, ["Geometrías Orgánicas en Techos"])


class LimpiarPendientesVencidosTests(unittest.TestCase):
    """Regresión del hallazgo del 31/10/2026 (ver ROADMAP.md): de 133
    pendiente_confirmacion reales, 80 (60%) ya tenían fecha pasada sin
    que nada los sacara de la cola de revisión."""

    def _fila(self, estado="pendiente_confirmacion", nombre="Evento", fecha_inicio="", fecha_fin=""):
        from src.sheets import COLUMNS
        fila = [""] * len(COLUMNS)
        fila[COLUMNS.index("Nombre")] = nombre
        fila[COLUMNS.index("Fecha_Inicio")] = fecha_inicio
        fila[COLUMNS.index("Fecha_Fin")] = fecha_fin
        fila[COLUMNS.index("Estado")] = estado
        return fila

    def _service_con(self, filas):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": filas
        }
        return service

    def test_detecta_vencido_por_fecha_fin(self):
        from src import limpiar_pendientes_vencidos as lpv

        service = self._service_con([
            self._fila(nombre="Viejo", fecha_inicio="01/09/2026", fecha_fin="05/09/2026"),
        ])
        vencidos = lpv.encontrar_vencidos(service, hoy=date(2026, 10, 31))

        self.assertEqual(vencidos, [(2, "Viejo", "")])

    def test_usa_fecha_inicio_si_no_hay_fecha_fin(self):
        from src import limpiar_pendientes_vencidos as lpv

        service = self._service_con([
            self._fila(nombre="Viejo sin fin", fecha_inicio="01/09/2026"),
        ])
        vencidos = lpv.encontrar_vencidos(service, hoy=date(2026, 10, 31))

        self.assertEqual(vencidos, [(2, "Viejo sin fin", "")])

    def test_no_marca_eventos_futuros(self):
        from src import limpiar_pendientes_vencidos as lpv

        service = self._service_con([
            self._fila(nombre="Futuro", fecha_inicio="03/11/2026", fecha_fin="07/11/2026"),
        ])
        vencidos = lpv.encontrar_vencidos(service, hoy=date(2026, 10, 31))

        self.assertEqual(vencidos, [])

    def test_ignora_eventos_no_pendientes(self):
        from src import limpiar_pendientes_vencidos as lpv

        service = self._service_con([
            self._fila(estado="confirmado", nombre="Viejo confirmado", fecha_inicio="01/09/2026"),
            self._fila(estado="descartado", nombre="Viejo descartado", fecha_inicio="01/09/2026"),
        ])
        vencidos = lpv.encontrar_vencidos(service, hoy=date(2026, 10, 31))

        self.assertEqual(vencidos, [])

    def test_sin_fecha_no_se_marca(self):
        """Sin ninguna fecha no hay forma de saber si ya pasó — se deja
        como estaba, no se asume vencido."""
        from src import limpiar_pendientes_vencidos as lpv

        service = self._service_con([
            self._fila(nombre="Sin fecha"),
        ])
        vencidos = lpv.encontrar_vencidos(service, hoy=date(2026, 10, 31))

        self.assertEqual(vencidos, [])

    def test_escribir_hace_un_solo_get_sin_importar_la_cantidad_de_filas(self):
        """Regresión real del 31/10/2026: limpiar(escribir=True) pedía la
        Descripción de cada fila vencida con un GET aparte — con 80
        filas agotó la cuota de lectura de Sheets (60/min) y la corrida
        murió con 429 antes de escribir nada. Todo tiene que salir del
        único GET de rango que ya hace encontrar_vencidos."""
        from src import limpiar_pendientes_vencidos as lpv

        filas = [
            self._fila(nombre=f"Viejo {i}", fecha_inicio="01/09/2026")
            for i in range(80)
        ]
        service = self._service_con(filas)

        with patch("src.limpiar_pendientes_vencidos.get_service", return_value=service), \
             patch("src.limpiar_pendientes_vencidos.date") as mock_date:
            mock_date.today.return_value = date(2026, 10, 31)
            lpv.limpiar(escribir=True)

        self.assertEqual(service.spreadsheets.return_value.values.return_value.get.call_count, 1)
        service.spreadsheets.return_value.values.return_value.batchUpdate.assert_called_once()


class MigrarPendientesPublicablesTests(unittest.TestCase):
    """Migración retroactiva de "publicar y que reporten" (31/10-01/11/2026,
    ver ROADMAP.md) al backlog de pendiente_confirmacion que ya existía
    antes del cambio de política."""

    def _fila(self, estado="pendiente_confirmacion", nombre="Evento", confianza="alta",
              fecha_inicio="03/11/2026", fecha_fin="", pais="Argentina", es_virtual=""):
        from src.sheets import COLUMNS
        fila = [""] * len(COLUMNS)
        fila[COLUMNS.index("Nombre")] = nombre
        fila[COLUMNS.index("Fecha_Inicio")] = fecha_inicio
        fila[COLUMNS.index("Fecha_Fin")] = fecha_fin
        fila[COLUMNS.index("Estado")] = estado
        fila[COLUMNS.index("Confianza")] = confianza
        fila[COLUMNS.index("Pais")] = pais
        fila[COLUMNS.index("Es_Virtual")] = es_virtual
        return fila

    def _service_con(self, filas):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": filas
        }
        return service

    def test_publica_confianza_alta_o_media(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([
            self._fila(nombre="Alta", confianza="alta"),
            self._fila(nombre="Media", confianza="media"),
        ])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [(2, "Alta"), (3, "Media")])

    def test_no_toca_confianza_baja(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([self._fila(nombre="Dudoso", confianza="baja")])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [])

    def test_ignora_eventos_no_pendientes(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([
            self._fila(estado="confirmado", nombre="Ya confirmado"),
            self._fila(estado="descartado", nombre="Ya descartado"),
        ])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [])

    def test_no_publica_evento_ya_vencido(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([self._fila(nombre="Viejo", fecha_inicio="01/09/2026")])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [])

    def test_no_publica_pais_confirmado_no_argentina(self):
        """País confirmado distinto de Argentina nunca se publica — mismo
        hard filter que procesar_post() aplica a eventos nuevos."""
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([self._fila(nombre="Uruguayo", pais="Uruguay")])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [])

    def test_publica_sin_pais_resuelto(self):
        """Sin país resuelto (ni confirmado ni descartado) sí se publica
        ahora — ese es justamente el cambio de política."""
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([self._fila(nombre="Sin país", pais="")])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [(2, "Sin país")])

    def test_no_publica_virtual_sin_pais_resuelto(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([self._fila(nombre="Virtual sin país", pais="", es_virtual="true")])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [])

    def test_no_publica_rango_de_fechas_invalido(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([
            self._fila(nombre="Rango invertido", fecha_inicio="10/11/2026", fecha_fin="05/11/2026"),
        ])
        publicables = mpp.encontrar_publicables(service, hoy=date(2026, 10, 31))

        self.assertEqual(publicables, [])

    def test_escribir_hace_un_solo_get_y_actualiza_activo_y_estado(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([self._fila(nombre="Publicable")])

        with patch("src.migrar_pendientes_publicables.get_service", return_value=service), \
             patch("src.migrar_pendientes_publicables.date") as mock_date:
            mock_date.today.return_value = date(2026, 10, 31)
            mpp.migrar(escribir=True)

        self.assertEqual(service.spreadsheets.return_value.values.return_value.get.call_count, 1)
        batch_body = service.spreadsheets.return_value.values.return_value.batchUpdate.call_args.kwargs["body"]
        self.assertEqual(
            {(d["range"], d["values"][0][0]) for d in batch_body["data"]},
            {(f"{mpp.SHEET_NAME}!A2", "true"), (f"{mpp.SHEET_NAME}!Q2", "confirmado")},
        )

    def test_dry_run_no_escribe(self):
        from src import migrar_pendientes_publicables as mpp

        service = self._service_con([self._fila(nombre="Publicable")])
        with patch("src.migrar_pendientes_publicables.get_service", return_value=service), \
             patch("src.migrar_pendientes_publicables.date") as mock_date:
            mock_date.today.return_value = date(2026, 10, 31)
            mpp.migrar(escribir=False)

        service.spreadsheets.return_value.values.return_value.batchUpdate.assert_not_called()


class UsernameColumnTests(unittest.TestCase):
    """El username de la cuenta de origen ya venía en la respuesta de HikerAPI
    y solo vivía en memoria (filtro de cuentas_excluidas). Persistirlo no cuesta
    ninguna llamada extra y es lo que permite contactar al organizador."""

    def test_event_to_row_guarda_el_username_normalizado(self):
        fila = sheets.event_to_row({"nombre": "Taller", "username": "@ElAbrazal"})
        self.assertEqual(len(fila), sheets.COLUMNS.index("Username") + 1)
        self.assertEqual(fila[-1], "elabrazal")

    def test_event_to_row_sin_username_deja_la_celda_vacia(self):
        # Los eventos que entran por mail o formulario no tienen cuenta de origen.
        fila = sheets.event_to_row({"nombre": "Taller"})
        self.assertEqual(fila[-1], "")

    def test_username_es_la_ultima_columna_que_escribe_python(self):
        # Va al final de lo que Python escribe a propósito: mover posiciones
        # existentes rompe al frontend, que lee por GViz (ver PATRONES.md).
        # Las columnas de Reportes_* después de Username son del mecanismo
        # de reporte público (01/11, ver ROADMAP.md) — las escribe solo
        # Code.gs, event_to_row() nunca las toca.
        fila = sheets.event_to_row({"nombre": "x", "username": "elabrazal"})
        self.assertEqual(len(fila), sheets.COLUMNS.index("Username") + 1)
        self.assertEqual(sheets.COLUMNS[len(fila) - 1], "Username")
        self.assertEqual(sheets.COLUMNS[-1], "Reportes_Motivos")

    def test_procesar_post_propaga_el_username_del_post(self):
        from src import hiker_pipeline
        post = {
            "link": "https://www.instagram.com/p/ABC123/",
            "image_url": "https://x/i.jpg", "caption": "taller de barro en Cordoba",
            "taken_at_ts": None, "username": "elabrazal",
        }
        with patch.object(hiker_pipeline, "extraer_evento",
                          return_value={"es_evento": True, "nombre": "Taller",
                                        "provincia": "Córdoba", "confianza": "alta"}), \
             patch.object(hiker_pipeline, "subir_imagen_a_drive", return_value=None):
            evento = hiker_pipeline.procesar_post(post, set())
        self.assertEqual(evento["username"], "elabrazal")


class DuplicadoPorCuentaTests(unittest.TestCase):
    """Cuarta señal de find_probable_duplicate: misma cuenta de Instagram +
    nombre prácticamente idéntico, sin importar fecha ni provincia. Cubre el
    caso que las otras no ven — el mismo organizador promocionando lo mismo
    con la fecha extraída distinta."""

    def _existente(self, nombre, username="", provincia="", fecha=""):
        return {"id": "abc123", "nombre": nombre, "username": username,
                "provincia": provincia, "fecha_inicio_iso": fecha}

    def test_misma_cuenta_y_mismo_nombre_con_fechas_lejanas(self):
        # Caso real: @aulaabierta.ambiente con el mismo curso cargado dos
        # veces, fechas separadas por meses y una fila sin provincia. Las
        # tres señales anteriores lo dejaban pasar.
        existentes = [self._existente(
            "Curso Universitario: Diseño y Construcción de Techos y Cubiertas Vivas",
            username="aulaabierta.ambiente", provincia="Córdoba", fecha="2026-08-05")]
        evento = {
            "nombre": "Curso Universitario: Diseño y Construcción de Techos y Cubiertas Vivas",
            "username": "aulaabierta.ambiente", "provincia": "", "fecha_inicio_iso": "2026-10-26",
        }
        self.assertIsNotNone(sheets.find_probable_duplicate(evento, existentes))

    def test_no_marca_ediciones_distintas_del_mismo_taller(self):
        """El riesgo de esta señal: en este rubro es habitual dictar el mismo
        curso por módulos o varias veces al año. Matarlos sería peor que el
        duplicado que se quiere evitar."""
        existentes = [self._existente("Taller de Wood Frame", username="latinyscom")]
        evento = {"nombre": "Taller Construir en Madera y Wood Frame Módulo II",
                  "username": "latinyscom", "provincia": "", "fecha_inicio_iso": "2026-09-01"}
        self.assertIsNone(sheets.find_probable_duplicate(evento, existentes))

    def test_distinta_cuenta_con_mismo_nombre_no_alcanza(self):
        # Sin la cuenta en común vuelve a hacer falta provincia + fecha
        # cercana, que es la señal vieja.
        existentes = [self._existente("Taller de quincha liviana",
                                      username="cuenta_a", provincia="Córdoba",
                                      fecha="2026-08-05")]
        evento = {"nombre": "Taller de quincha liviana", "username": "cuenta_b",
                  "provincia": "", "fecha_inicio_iso": "2026-12-20"}
        self.assertIsNone(sheets.find_probable_duplicate(evento, existentes))

    def test_sin_username_sigue_valiendo_la_senal_vieja(self):
        # Los eventos que entran por mail o formulario no tienen cuenta de
        # origen: la señal de provincia + fecha cercana tiene que seguir viva.
        existentes = [self._existente("Taller de quincha liviana", username="",
                                      provincia="Córdoba", fecha="2026-08-05")]
        evento = {"nombre": "Jornada de quincha liviana", "username": "",
                  "provincia": "Córdoba", "fecha_inicio_iso": "2026-08-08"}
        self.assertIsNotNone(sheets.find_probable_duplicate(evento, existentes))


class GeocodificarTests(unittest.TestCase):
    """Sin red: se mockea la consulta a Nominatim. La regla que fijan estos
    tests es 'ante la duda, None' — sin coordenadas el mapa cae al centroide
    de la provincia, que es honesto; un pin en el lugar equivocado no."""

    def _resultado(self, lat, lon, state="Córdoba", addresstype="town"):
        return {"lat": str(lat), "lon": str(lon), "addresstype": addresstype,
                "display_name": "x", "address": {"state": state}}

    def _con_respuestas(self, respuestas):
        from src import geocodificar
        return patch.object(geocodificar, "_consultar_nominatim",
                            side_effect=list(respuestas))

    def test_direccion_virtual_no_consulta_nada(self):
        from src import geocodificar
        with patch.object(geocodificar, "_consultar_nominatim") as consulta:
            self.assertIsNone(geocodificar.geocodificar_direccion(
                "meet.google.com/ujb-zeog-ufe", ""))
            consulta.assert_not_called()

    def test_descarta_resultado_fuera_de_argentina(self):
        from src import geocodificar
        # Madrid: coordenadas válidas pero de otro continente.
        with self._con_respuestas([[self._resultado(40.41, -3.70, state="Madrid")], [], []]):
            self.assertIsNone(geocodificar.geocodificar_direccion("Belgrano 123", "Córdoba"))

    def test_descarta_resultado_a_nivel_provincia(self):
        """Caso real: 'El Hoyo, Comarca Andina, Chubut' resolvía al centro de
        Chubut, a 400 km del pueblo. Eso no es una ubicación, es el centroide
        que el frontend ya calcula solo — escribirlo finge una precisión que
        no existe."""
        from src import geocodificar
        with self._con_respuestas([
            [self._resultado(-45.58, -69.05, state="Chubut", addresstype="state")],
            [], [],
        ]):
            self.assertIsNone(geocodificar.geocodificar_direccion("El Hoyo", "Chubut"))

    def test_descarta_resultado_en_otra_provincia(self):
        # Los topónimos repetidos son moneda corriente acá (San Martín,
        # Belgrano, Rivadavia): sin este chequeo el pin se va a 1000 km.
        from src import geocodificar
        with self._con_respuestas([
            [self._resultado(-34.60, -58.38, state="Buenos Aires")], [], [],
        ]):
            self.assertIsNone(geocodificar.geocodificar_direccion("San Martín", "Córdoba"))

    def test_cae_a_tramos_mas_cortos_si_la_direccion_completa_no_resuelve(self):
        """El flyer arranca con el nombre del salón, que Nominatim no conoce.
        Sacando ese tramo queda la localidad, que sí resuelve."""
        from src import geocodificar
        with self._con_respuestas([[], [self._resultado(-30.78, -64.63)]]):
            punto = geocodificar.geocodificar_direccion(
                "Ecoescuela Tay Pichín, San Marcos Sierras", "Córdoba")
        self.assertEqual(punto, (-30.78, -64.63))

    def test_no_gasta_intentos_en_la_provincia_ni_el_pais(self):
        from src import geocodificar
        variantes = geocodificar._variantes("El Hoyo, Comarca Andina, Chubut, Argentina", "Chubut")
        self.assertNotIn("Chubut", variantes)
        self.assertNotIn("Argentina", variantes)
        self.assertIn("El Hoyo", variantes)


class ContenidoInstagramTests(unittest.TestCase):
    """La cola de Instagram cuelga de un cron que corre cada 3 horas, así que
    lo que más importa es que sea idempotente: correrla de nuevo no puede
    duplicar piezas."""

    def _evento(self, id="ev1", nombre="Taller de quincha", username="elabrazal",
                estado="confirmado", virtual=False):
        from datetime import date
        return {"id": id, "nombre": nombre, "username": username, "estado": estado,
                "fecha": date(2026, 9, 15), "provincia": "Córdoba",
                "es_virtual": virtual, "link": "https://instagram.com/p/AAA/",
                "imagen": "https://drive/x", "tipo_evento": "Taller"}

    def _generar(self, eventos, claves_existentes=(), organizadores=()):
        from datetime import date
        from src import contenido_instagram
        service = Mock()
        (service.spreadsheets.return_value.values.return_value.get
         .return_value.execute.return_value) = {"values": [[c] for c in claves_existentes]}
        with patch.object(contenido_instagram, "proximos_eventos", return_value=eventos), \
             patch.object(contenido_instagram, "organizadores_a_invitar",
                          return_value=list(organizadores)), \
             patch.object(contenido_instagram, "get_or_create_sheet_with_headers"):
            n = contenido_instagram.generar(service=service, hoy=date(2026, 8, 18))
        append = service.spreadsheets.return_value.values.return_value.append
        filas = append.call_args.kwargs["body"]["values"] if append.called else []
        return n, filas

    def test_genera_una_historia_por_evento_mas_el_carrusel(self):
        n, filas = self._generar([self._evento()])
        self.assertEqual(n, 2)
        self.assertEqual([f[2] for f in filas], ["historia_evento", "carrusel_semanal"])

    def test_no_repite_lo_que_ya_esta_en_la_cola(self):
        n, _ = self._generar([self._evento()],
                             claves_existentes=["historia:ev1", "carrusel:2026-W34"])
        self.assertEqual(n, 0)

    def test_saltea_la_pieza_aunque_ya_este_publicada_o_descartada(self):
        # El generador mira solo la Clave, no el Estado: una fila publicada o
        # descartada tiene que seguir bloqueando la regeneración. Por eso las
        # filas se descartan y no se borran.
        n, _ = self._generar([self._evento()], claves_existentes=["historia:ev1"])
        self.assertEqual([f[2] for f in _], ["carrusel_semanal"])
        self.assertEqual(n, 1)

    def test_ignora_eventos_sin_confirmar(self):
        """Un evento de confianza baja queda en pendiente_confirmacion:
        promocionar algo sin publicar sería peor que no promocionar nada."""
        n, _ = self._generar([self._evento(estado="pendiente_confirmacion")])
        self.assertEqual(n, 0)

    def test_la_historia_incluye_la_mencion_a_la_cuenta_de_origen(self):
        _, filas = self._generar([self._evento()])
        self.assertEqual(filas[0][5], "@elabrazal")
        self.assertIn("@elabrazal", filas[0][8])

    def test_evento_sin_cuenta_de_origen_no_inventa_mencion(self):
        # Los eventos cargados por mail o formulario no tienen cuenta.
        _, filas = self._generar([self._evento(username="")])
        self.assertEqual(filas[0][5], "")
        self.assertNotIn("@", filas[0][8])

    def test_encola_un_dm_por_cuenta_organizadora(self):
        _, filas = self._generar(
            [], organizadores=[{"usuario": "elabrazal", "eventos": 3, "mensaje": "Hola!"}])
        self.assertEqual([f[2] for f in filas], ["dm_organizador"])
        self.assertEqual(filas[0][5], "@elabrazal")
        self.assertEqual(filas[0][0], "dm:elabrazal")

    def test_no_le_escribe_dos_veces_a_la_misma_cuenta(self):
        # La clave del DM no lleva el evento: es una invitación por cuenta,
        # no una por cada taller que suban.
        n, _ = self._generar(
            [], claves_existentes=["dm:elabrazal"],
            organizadores=[{"usuario": "elabrazal", "eventos": 3, "mensaje": "Hola!"}])
        self.assertEqual(n, 0)

    def test_los_dm_se_ordenan_por_cuanto_aporto_cada_cuenta(self):
        _, filas = self._generar([], organizadores=[
            {"usuario": "poco", "eventos": 1, "mensaje": "x"},
            {"usuario": "mucho", "eventos": 7, "mensaje": "x"},
        ])
        # Fecha_Evento se usa como orden: la cuenta con más eventos va antes.
        self.assertLess(
            [f for f in filas if f[5] == "@mucho"][0][3],
            [f for f in filas if f[5] == "@poco"][0][3],
        )

    def test_el_caption_del_carrusel_lleva_el_recordatorio_de_como_aportar(self):
        _, filas = self._generar([self._evento()])
        self.assertIn("#hayminga", filas[1][8])
        self.assertIn("hayminga.org", filas[1][8])


class LimpiarImagenesDescartadasTests(unittest.TestCase):
    """Hallazgo del 27/11/2026 (ver ROADMAP.md): la imagen se sube a Drive
    antes de saber si el evento es un repost/duplicado — 134 de 320
    imágenes subidas terminaron en un Estado=descartado, nunca usadas."""

    def _fila(self, estado="confirmado", nombre="Evento", img="", evento_id="x1"):
        from src.sheets import COLUMNS
        fila = [""] * len(COLUMNS)
        fila[COLUMNS.index("Nombre")] = nombre
        fila[COLUMNS.index("img")] = img
        fila[COLUMNS.index("Id")] = evento_id
        fila[COLUMNS.index("Estado")] = estado
        return fila

    def _service_con(self, filas):
        service = Mock()
        service.spreadsheets.return_value.values.return_value.get.return_value.execute.return_value = {
            "values": filas
        }
        return service

    def test_extrae_el_file_id_del_link_de_drive(self):
        from src.limpiar_imagenes_descartadas import _file_id_de
        url = "https://drive.google.com/thumbnail?id=ABC123xyz&sz=w1000"
        self.assertEqual(_file_id_de(url), "ABC123xyz")

    def test_sin_id_en_la_url_devuelve_none(self):
        from src.limpiar_imagenes_descartadas import _file_id_de
        self.assertIsNone(_file_id_de("https://instagram.com/p/algo/"))

    def test_candidatos_solo_descartados_con_imagen_de_drive(self):
        from src import limpiar_imagenes_descartadas as lid

        service = self._service_con([
            self._fila(estado="descartado", nombre="Repost 1",
                       img="https://drive.google.com/thumbnail?id=FILE1&sz=w1000"),
            self._fila(estado="confirmado", nombre="Real",
                       img="https://drive.google.com/thumbnail?id=FILE2&sz=w1000"),
            self._fila(estado="descartado", nombre="Sin imagen subida aún", img="https://cdninstagram.com/x.jpg"),
            self._fila(estado="descartado", nombre="Sin imagen", img=""),
        ])

        salida = lid.candidatos(service)

        self.assertEqual(len(salida), 1)
        self.assertEqual(salida[0]["nombre"], "Repost 1")
        self.assertEqual(salida[0]["file_id"], "FILE1")
        self.assertEqual(salida[0]["fila"], 2)  # offset de header

    @patch("src.limpiar_imagenes_descartadas.requests.post")
    @patch.dict(os.environ, {
        "APPS_SCRIPT_URL": "https://script.google.com/x",
        "APPS_SCRIPT_SHARED_SECRET": "shh",
    })
    def test_dry_run_no_llama_a_apps_script_ni_escribe(self, post):
        from src import limpiar_imagenes_descartadas as lid

        service = self._service_con([
            self._fila(estado="descartado", nombre="Repost 1",
                       img="https://drive.google.com/thumbnail?id=FILE1&sz=w1000"),
        ])
        with patch.object(lid, "get_service", return_value=service):
            lid.limpiar(escribir=False)

        post.assert_not_called()
        service.spreadsheets.return_value.values.return_value.update.assert_not_called()

    @patch("src.limpiar_imagenes_descartadas.requests.post")
    @patch.dict(os.environ, {
        "APPS_SCRIPT_URL": "https://script.google.com/x",
        "APPS_SCRIPT_SHARED_SECRET": "shh",
    })
    def test_escribir_borra_y_limpia_la_celda_img(self, post):
        from src import limpiar_imagenes_descartadas as lid

        post.return_value = Mock(json=lambda: {"success": True, "ok": True})
        service = self._service_con([
            self._fila(estado="descartado", nombre="Repost 1",
                       img="https://drive.google.com/thumbnail?id=FILE1&sz=w1000"),
        ])
        with patch.object(lid, "get_service", return_value=service):
            lid.limpiar(escribir=True)

        payload = json.loads(post.call_args.kwargs["data"])
        self.assertEqual(payload["accion"], "borrar_imagen_drive")
        self.assertEqual(payload["file_id"], "FILE1")
        service.spreadsheets.return_value.values.return_value.update.assert_called_once()
        kwargs = service.spreadsheets.return_value.values.return_value.update.call_args.kwargs
        self.assertEqual(kwargs["range"], "Eventos!M2")
        self.assertEqual(kwargs["body"], {"values": [[""]]})


if __name__ == "__main__":
    unittest.main()
