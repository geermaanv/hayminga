"""Tests unitarios de HayMinga Pipeline v2 (100% mockeados, 0 llamadas reales).

Cubren los cambios incrementales sobre origin/main:
- Caché persistente `PostsVistos` (carga, guardado incremental, purga TTL 180d)
- Batch text triage en Gemini (captions cortos bypass, batching, fail-open)
- Validación determinista ANTES de subir a Drive y geocodificar (0 huérfanas)
- Caché de geocodificación en memoria
- Dedup intra-corrida multi-fuente con atribución completa en FuentesStats
- Circuit breaker de origin/main preservado bajo ejecución concurrente
- Stress test de thread-safety (cero conteos perdidos con 8 workers)
- Línea de embudo en `notificar_run.py`
"""
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_SPREADSHEET_ID", "test-sheet-id")

from src import hiker_pipeline, notificar_run, sheets


def _fake_sheets_service(values_by_range: dict | None = None):
    values_by_range = values_by_range or {}
    service = MagicMock()

    def _get(spreadsheetId=None, range=None):
        m = MagicMock()
        m.execute.return_value = {"values": values_by_range.get(range, [])}
        return m

    service.spreadsheets.return_value.values.return_value.get.side_effect = _get
    service.spreadsheets.return_value.get.return_value.execute.return_value = {
        "sheets": [
            {"properties": {"title": sheets.POSTS_VISTOS_SHEET_NAME}},
            {"properties": {"title": sheets.CUENTAS_IDS_SHEET_NAME}},
            {"properties": {"title": sheets.FUENTES_STATS_SHEET_NAME}},
        ]
    }
    return service


class PostsVistosTests(unittest.TestCase):
    def test_cargar_posts_vistos_filtra_vencidos_por_ttl(self):
        service = _fake_sheets_service({
            f"{sheets.POSTS_VISTOS_SHEET_NAME}!A1:1": [sheets.POSTS_VISTOS_HEADERS],
            f"{sheets.POSTS_VISTOS_SHEET_NAME}!A2:B": [
                ["SC_VIGENTE", "2026-11-01"],
                ["SC_VENCIDO", "2026-01-01"],
                ["SC_SIN_FECHA", ""],
            ],
        })
        vistos = sheets.cargar_posts_vistos(service, ttl_dias=180, today=date(2026, 12, 18))
        self.assertIn("SC_VIGENTE", vistos)
        self.assertIn("SC_SIN_FECHA", vistos)
        self.assertNotIn("SC_VENCIDO", vistos)

    def test_guardar_posts_vistos_hace_append_sin_purga_si_no_hay_vencidos(self):
        service = _fake_sheets_service({
            f"{sheets.POSTS_VISTOS_SHEET_NAME}!A1:1": [sheets.POSTS_VISTOS_HEADERS],
            f"{sheets.POSTS_VISTOS_SHEET_NAME}!A2:C": [
                ["SC_YA", "2026-12-01", "no_evento"],
            ],
        })
        n = sheets.guardar_posts_vistos(
            service,
            {"SC_YA": "no_evento", "SC_NUEVO": "fecha_pasada"},
            ttl_dias=180,
            today=date(2026, 12, 18),
        )
        self.assertEqual(n, 1)
        service.spreadsheets.return_value.values.return_value.append.assert_called_once()
        service.spreadsheets.return_value.values.return_value.clear.assert_not_called()

    def test_guardar_posts_vistos_purga_y_reescribe_cuando_hay_vencidos(self):
        service = _fake_sheets_service({
            f"{sheets.POSTS_VISTOS_SHEET_NAME}!A1:1": [sheets.POSTS_VISTOS_HEADERS],
            f"{sheets.POSTS_VISTOS_SHEET_NAME}!A2:C": [
                ["SC_VIEJO", "2025-01-01", "no_evento"],
                ["SC_VIGENTE", "2026-12-01", "no_evento"],
            ],
        })
        n = sheets.guardar_posts_vistos(
            service,
            {"SC_NUEVO": "pais_extranjero"},
            ttl_dias=180,
            today=date(2026, 12, 18),
        )
        self.assertEqual(n, 1)
        service.spreadsheets.return_value.values.return_value.clear.assert_called_once()
        update_call = service.spreadsheets.return_value.values.return_value.update.call_args
        valores = update_call.kwargs["body"]["values"]
        shortcodes_guardados = [row[0] for row in valores[1:]]
        self.assertEqual(shortcodes_guardados, ["SC_VIGENTE", "SC_NUEVO"])


class BatchTriageTests(unittest.TestCase):
    @patch("src.hiker_pipeline._call_gemini_triage_batch")
    def test_captions_cortos_pasan_directo_y_largos_se_trian_en_lote(self, mock_triage):
        mock_triage.return_value = {"EV1": True, "NO1": False}
        posts = [
            {"link": "https://www.instagram.com/p/CORTO1/", "caption": "Info en flyer"},
            {"link": "https://www.instagram.com/p/EV1/", "caption": "Invitamos al taller de quincha en Córdoba este sábado 15"},
            {"link": "https://www.instagram.com/p/NO1/", "caption": "Así quedó terminada nuestra casa de barro después de meses de obra"},
        ]
        sobrevivientes, descartados = hiker_pipeline.triar_captions_en_lote(posts, batch_size=15)
        mock_triage.assert_called_once()
        links_ok = [p["link"] for p in sobrevivientes]
        self.assertIn("https://www.instagram.com/p/CORTO1/", links_ok)
        self.assertIn("https://www.instagram.com/p/EV1/", links_ok)
        self.assertEqual(descartados, ["NO1"])

    @patch("src.hiker_pipeline._call_gemini_triage_batch", side_effect=ValueError("JSON malformado"))
    def test_triage_falla_abierto_ante_error_de_parseo_o_api(self, _mock_triage):
        posts = [
            {"link": f"https://www.instagram.com/p/L{i}/", "caption": "Texto suficientemente largo para entrar en el lote de triage"}
            for i in range(15)
        ]
        sobrevivientes, descartados = hiker_pipeline.triar_captions_en_lote(posts, batch_size=15)
        self.assertEqual(len(sobrevivientes), 15)
        self.assertEqual(descartados, [])


class ValidationBeforeSideEffectsTests(unittest.TestCase):
    @patch("src.hiker_pipeline.geocodificar_direccion")
    @patch("src.hiker_pipeline.subir_imagen_a_drive")
    @patch("src.hiker_pipeline.extraer_evento")
    def test_evento_pasado_no_sube_a_drive_ni_geocodifica(self, mock_extraer, mock_drive, mock_geo):
        mock_extraer.return_value = {
            "es_evento": True,
            "nombre": "Taller Viejo",
            "fecha_inicio": "01/11/2026",
            "anio_confirmado": True,
            "provincia": "Córdoba",
            "pais": "Argentina",
            "direccion": "San Marcos Sierras, Córdoba",
            "idioma": "es",
            "confianza": "alta",
        }
        post = {
            "link": "https://www.instagram.com/p/PASADO1/",
            "image_url": "https://img/pasado.jpg",
            "caption": "Taller viejo",
        }
        razones: list[str] = []
        res = hiker_pipeline.procesar_post(
            post, set(), today=date(2026, 12, 10), descarte_razon=razones,
        )
        self.assertIsNone(res)
        self.assertEqual(razones, ["fecha_pasada"])
        mock_drive.assert_not_called()
        mock_geo.assert_not_called()

    @patch("src.hiker_pipeline.geocodificar_direccion", return_value=(-31.4, -64.2))
    @patch("src.hiker_pipeline.subir_imagen_a_drive", return_value=None)
    @patch("src.hiker_pipeline.extraer_evento")
    def test_geo_cache_evita_consultas_repetidas_a_nominatim(self, mock_extraer, _mock_drive, mock_geo):
        mock_extraer.return_value = {
            "es_evento": True,
            "nombre": "Taller de Quincha",
            "fecha_inicio": "20/12/2026",
            "anio_confirmado": True,
            "provincia": "Córdoba",
            "pais": "Argentina",
            "direccion": "San Marcos Sierras, Córdoba",
            "idioma": "es",
            "confianza": "alta",
        }
        geo_cache: dict = {}
        for sc in ("G1", "G2"):
            post = {
                "link": f"https://www.instagram.com/p/{sc}/",
                "image_url": f"https://img/{sc}.jpg",
                "caption": "Taller en San Marcos",
            }
            ev = hiker_pipeline.procesar_post(
                post, set(), today=date(2026, 12, 10), geo_cache=geo_cache,
            )
            self.assertIsNotNone(ev)
            self.assertEqual(ev["latitud"], -31.4)
        self.assertEqual(mock_geo.call_count, 1)


class ConcurrencyAndRunV2Tests(unittest.TestCase):
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    @patch("src.hiker_pipeline.requests.get")
    def test_contadores_thread_safe_bajo_concurrencia(self, mock_get):
        resp_401 = MagicMock(status_code=401)
        mock_get.return_value = resp_401
        hiker_pipeline._llamadas_hikerapi[0] = 0
        hiker_pipeline._errores_hikerapi[0] = 0
        hiker_pipeline._descartes_pre_ia.clear()

        def _trabajar(_):
            hiker_pipeline._hiker_get("https://api.hikerapi.com/test")
            hiker_pipeline._contar_descarte_pre_ia("ya_visto")

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_trabajar, range(200)))

        self.assertEqual(hiker_pipeline._llamadas_hikerapi[0], 200)
        self.assertEqual(hiker_pipeline._errores_hikerapi[0], 200)
        self.assertEqual(hiker_pipeline._descartes_pre_ia["ya_visto"], 200)

    def test_circuit_breaker_preservado_y_no_penaliza_fuentes_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd_orig = os.getcwd()
            os.chdir(tmp)
            try:
                Path("config.json").write_text(json.dumps({
                    "hashtags": [f"tag{i}" for i in range(6)],
                    "cuentas_seguidas": [],
                    "cuentas_excluidas": [],
                }))
                fake_service = _fake_sheets_service({f"{sheets.SHEET_NAME}!K2:K": []})
                with (
                    patch("src.hiker_pipeline.get_service", return_value=fake_service),
                    patch("src.hiker_pipeline.cargar_posts_vistos", return_value=set()),
                    patch("src.hiker_pipeline.guardar_posts_vistos", return_value=0),
                    patch("src.hiker_pipeline.cargar_cuentas_ids", return_value={"hayminga": 99}),
                    patch("src.hiker_pipeline.cargar_cuentas_pais", return_value={}),
                    patch("src.hiker_pipeline.cargar_cuentas_email", return_value={}),
                    patch("src.hiker_pipeline.cargar_emails_directorio", return_value=set()),
                    patch("src.hiker_pipeline.fetch_tagged_posts", return_value=[]),
                    patch("src.hiker_pipeline.fetch_hashtag_posts_g2", side_effect=RuntimeError("410 Gone")),
                    patch("src.hiker_pipeline.actualizar_fuentes_stats") as mock_stats,
                    patch("src.hiker_pipeline.guardar_cuentas_ids"),
                ):
                    hiker_pipeline.run()

                fuentes_enviadas = mock_stats.call_args.args[1]
                self.assertEqual(fuentes_enviadas, {})
                resumen = json.loads(Path("run_summary.json").read_text())
                self.assertEqual(resumen["hashtags_totales"], 6)
                self.assertEqual(resumen["hashtags_fallidos"], 6)
            finally:
                os.chdir(cwd_orig)

    def test_dedup_intra_corrida_posts_vistos_y_atribucion_multifuente(self):
        post_compartido = {
            "link": "https://www.instagram.com/p/SHARED1/",
            "image_url": "https://img/shared1.jpg",
            "caption": "Taller de quincha en Córdoba",
            "username": "bioorg",
        }
        post_ya_visto = {
            "link": "https://www.instagram.com/p/VISTO_AYER/",
            "image_url": "https://img/visto.jpg",
            "caption": "Foto de obra terminada",
            "username": "bioorg",
        }
        with tempfile.TemporaryDirectory() as tmp:
            cwd_orig = os.getcwd()
            os.chdir(tmp)
            try:
                Path("config.json").write_text(json.dumps({
                    "hashtags": ["quincha", "bioconstruccion"],
                    "cuentas_seguidas": ["bioorg"],
                    "cuentas_excluidas": [],
                }))
                fake_service = _fake_sheets_service({f"{sheets.SHEET_NAME}!K2:K": []})
                with (
                    patch("src.hiker_pipeline.get_service", return_value=fake_service),
                    patch("src.hiker_pipeline.cargar_posts_vistos", return_value={"VISTO_AYER"}),
                    patch("src.hiker_pipeline.guardar_posts_vistos", return_value=0),
                    patch("src.hiker_pipeline.cargar_cuentas_ids", return_value={"hayminga": 99, "bioorg": 100}),
                    patch("src.hiker_pipeline.cargar_cuentas_pais", return_value={"bioorg": "Argentina"}),
                    patch("src.hiker_pipeline.cargar_cuentas_email", return_value={}),
                    patch("src.hiker_pipeline.cargar_emails_directorio", return_value=set()),
                    patch("src.hiker_pipeline.fetch_tagged_posts", return_value=[]),
                    patch("src.hiker_pipeline.fetch_hashtag_posts_g2", return_value=[post_compartido, post_ya_visto]),
                    patch("src.hiker_pipeline.fetch_user_posts", return_value=[post_compartido, post_ya_visto]),
                    patch("src.hiker_pipeline.triar_captions_en_lote", return_value=([post_compartido], [])),
                    patch("src.hiker_pipeline.procesar_post", return_value={
                        "nombre": "Taller de quincha",
                        "link_promocional": post_compartido["link"],
                        "activo": True,
                        "estado": "confirmado",
                    }) as mock_proc,
                    patch("src.hiker_pipeline.append_events", return_value=1),
                    patch("src.hiker_pipeline.actualizar_fuentes_stats") as mock_stats,
                    patch("src.hiker_pipeline.guardar_cuentas_ids"),
                ):
                    insertados = hiker_pipeline.run()

                self.assertEqual(insertados, 1)
                self.assertEqual(mock_proc.call_count, 1)
                fuentes = mock_stats.call_args.args[1]
                self.assertTrue(fuentes[("hashtag", "quincha")])
                self.assertTrue(fuentes[("hashtag", "bioconstruccion")])
                self.assertTrue(fuentes[("cuenta", "bioorg")])
                resumen = json.loads(Path("run_summary.json").read_text())
                self.assertEqual(resumen["posts_crudos"], 6)
                self.assertEqual(resumen["posts_unicos"], 2)
                self.assertEqual(resumen["posts_nuevos_ia"], 1)
                self.assertEqual(resumen["descartes_pre_ia"]["ya_visto"], 1)
            finally:
                os.chdir(cwd_orig)


class TaggedPostsHaymingaTests(unittest.TestCase):
    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    @patch("src.hiker_pipeline.requests.get")
    def test_fetch_tagged_posts_usa_v2_y_shape_g2(self, mock_get):
        # Shape real confirmado en producción (18/12/2026, ver ROADMAP.md):
        # /v2/user/tag/medias devuelve el mismo envoltorio y forma de item
        # que /g2/hashtag/medias, no la de /v1/user/medias.
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "response": {
                "items": [
                    {
                        "code": "TAG1",
                        "media_type": 1,
                        "caption": {"text": "Taller @hayminga"},
                        "taken_at": 1734500000,
                        "image_versions2": {"candidates": [{"url": "https://img/tag1.jpg"}]},
                        "user": {"username": "organizador"},
                    }
                ]
            },
            "next_page_id": None,
        }
        mock_get.return_value = resp
        posts = hiker_pipeline.fetch_tagged_posts("hayminga", user_id=777)
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["link"], "https://www.instagram.com/p/TAG1/")
        self.assertEqual(posts[0]["image_url"], "https://img/tag1.jpg")
        self.assertIn("/v2/user/tag/medias", mock_get.call_args.args[0])
        self.assertEqual(mock_get.call_args.kwargs["params"], {"user_id": 777})

    @patch.dict(os.environ, {"HIKERAPI_KEY": "test-key"})
    @patch("src.hiker_pipeline.requests.get")
    def test_fetch_tagged_posts_404_es_cero_resultados_no_error(self, mock_get):
        # Confirmado en producción (18/12/2026): HikerAPI devuelve 404
        # "Entries not found" cuando la cuenta no tiene ningún post
        # etiquetado todavía — no es una falla del endpoint.
        resp = MagicMock(status_code=404)
        resp.json.return_value = {"detail": "Entries not found", "exc_type": "NotFoundError"}
        mock_get.return_value = resp
        posts = hiker_pipeline.fetch_tagged_posts("hayminga", user_id=777)
        self.assertEqual(posts, [])

    def test_run_descubre_posts_etiquetados_a_hayminga_sin_ensuciar_fuentes_stats(self):
        post_tag = {
            "link": "https://www.instagram.com/p/TAGGED99/",
            "image_url": "https://img/tagged99.jpg",
            "caption": "Taller de adobe @hayminga",
            "username": "org_nuevo",
        }
        with tempfile.TemporaryDirectory() as tmp:
            cwd_orig = os.getcwd()
            os.chdir(tmp)
            try:
                Path("config.json").write_text(json.dumps({
                    "hashtags": ["quincha"],
                    "cuentas_seguidas": [],
                    "cuentas_excluidas": [],
                }))
                fake_service = _fake_sheets_service({f"{sheets.SHEET_NAME}!K2:K": []})
                captured_posts: list[dict] = []

                def _fake_procesar(post, *args, **kwargs):
                    captured_posts.append(post)
                    return {
                        "nombre": "Taller de adobe",
                        "link_promocional": post["link"],
                        "activo": True,
                        "estado": "confirmado",
                        "fuente": post.get("fuente"),
                    }

                with (
                    patch("src.hiker_pipeline.get_service", return_value=fake_service),
                    patch("src.hiker_pipeline.cargar_posts_vistos", return_value=set()),
                    patch("src.hiker_pipeline.guardar_posts_vistos", return_value=0),
                    patch("src.hiker_pipeline.cargar_cuentas_ids", return_value={"hayminga": 777}),
                    patch("src.hiker_pipeline.cargar_cuentas_pais", return_value={}),
                    patch("src.hiker_pipeline.cargar_cuentas_email", return_value={}),
                    patch("src.hiker_pipeline.cargar_emails_directorio", return_value=set()),
                    patch("src.hiker_pipeline.fetch_tagged_posts", return_value=[post_tag]),
                    patch("src.hiker_pipeline.fetch_hashtag_posts_g2", return_value=[]),
                    patch("src.hiker_pipeline.triar_captions_en_lote", side_effect=lambda posts, **kw: (posts, [])),
                    patch("src.hiker_pipeline.procesar_post", side_effect=_fake_procesar),
                    patch("src.hiker_pipeline.append_events", return_value=1),
                    patch("src.hiker_pipeline.actualizar_fuentes_stats") as mock_stats,
                    patch("src.hiker_pipeline.guardar_cuentas_ids"),
                ):
                    insertados = hiker_pipeline.run()

                self.assertEqual(insertados, 1)
                self.assertEqual(len(captured_posts), 1)
                self.assertEqual(captured_posts[0].get("fuente"), "hikerapi_tag")
                fuentes = mock_stats.call_args.args[1]
                self.assertNotIn(("cuenta", "hayminga"), fuentes)
                resumen = json.loads(Path("run_summary.json").read_text())
                self.assertEqual(resumen["posts_etiquetas_hayminga"], 1)
            finally:
                os.chdir(cwd_orig)


class NotificarRunEmbudoTests(unittest.TestCase):
    @patch("src.notificar_run.contar_suscriptores", return_value=0)
    @patch("src.notificar_run.obtener_metricas_ga4", return_value=None)
    @patch("src.notificar_run.obtener_metricas_instagram", return_value=None)
    @patch("src.notificar_run.contar_vigentes", return_value=16)
    @patch("src.notificar_run.contar_directorio", return_value={"confirmados": 10, "borradores": 5, "rechazados": 1})
    @patch("src.notificar_run.contar_pendientes", return_value=0)
    def test_armar_mensaje_incluye_embudo_y_mantiene_alertas_main(
        self, _mock_pend, _mock_dir, _mock_vig, _mock_ig, _mock_ga, _mock_sus
    ):
        with tempfile.TemporaryDirectory() as tmp:
            resumen_path = Path(tmp) / "run_summary.json"
            resumen_path.write_text(json.dumps({
                "eventos_insertados": 2,
                "eventos_pendientes_insertados": 0,
                "duracion_segundos": 42.3,
                "llamadas_hikerapi": 30,
                "errores_hikerapi": 0,
                "hashtags_totales": 65,
                "hashtags_fallidos": 40,
                "posts_crudos": 120,
                "posts_unicos": 95,
                "posts_nuevos_ia": 12,
                "descartados_triage_batch": 8,
            }))
            with patch.object(notificar_run, "RESUMEN_PATH", resumen_path):
                msg = notificar_run.armar_mensaje("success")
        self.assertIn("120→95→12 IA (triage -8)", msg)
        self.assertIn("40/65 hashtags fallaron", msg)


if __name__ == "__main__":
    unittest.main()
