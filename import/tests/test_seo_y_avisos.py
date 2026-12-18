import json
import os
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("GOOGLE_SPREADSHEET_ID", "test-spreadsheet-id")

from src import generar_seo, hiker_pipeline


class GenerarSeoTests(unittest.TestCase):
    def test_slugificar_provincias_con_acentos_y_espacios(self):
        self.assertEqual(generar_seo.slugificar("Córdoba"), "cordoba")
        self.assertEqual(generar_seo.slugificar("Buenos Aires"), "buenos-aires")
        self.assertEqual(generar_seo.slugificar("Río Negro"), "rio-negro")
        self.assertEqual(generar_seo.slugificar("  Neuquén  "), "neuquen")

    def test_normalizar_imagen_seo_convierte_drive_y_fallback(self):
        self.assertEqual(
            generar_seo.normalizar_imagen_seo("https://drive.google.com/uc?export=view&id=ABC_123"),
            "https://drive.google.com/thumbnail?id=ABC_123&sz=w1200",
        )
        self.assertEqual(
            generar_seo.normalizar_imagen_seo("https://drive.google.com/file/d/XYZ-9/view?usp=sharing"),
            "https://drive.google.com/thumbnail?id=XYZ-9&sz=w1200",
        )
        self.assertEqual(
            generar_seo.normalizar_imagen_seo("https://cdn.ejemplo.org/flyer.jpg"),
            "https://cdn.ejemplo.org/flyer.jpg",
        )
        self.assertEqual(
            generar_seo.normalizar_imagen_seo(""),
            generar_seo.DEFAULT_OG_IMAGE,
        )

    def test_fila_a_evento_filtra_borradores_y_ids_inseguros(self):
        fila_ok = ["true", "Taller de Quincha", "San Marcos Sierras", "", "2027-03-10", "", "false", "Córdoba",
                   "Aprendé quincha", "Ecoescuela", "https://instagram.com/p/AAA/", "Taller", "", "taller",
                   "ev001", "", "confirmado", "Argentina", "alta", "hikerapi", "2026-12-18", "", "", "", "ecoescuela"]
        self.assertIsNotNone(generar_seo._fila_a_evento(fila_ok))

        fila_inactiva = list(fila_ok)
        fila_inactiva[0] = "false"
        self.assertIsNone(generar_seo._fila_a_evento(fila_inactiva))

        fila_pendiente = list(fila_ok)
        fila_pendiente[16] = "pendiente_confirmacion"
        self.assertIsNone(generar_seo._fila_a_evento(fila_pendiente))

        fila_id_malo = list(fila_ok)
        fila_id_malo[14] = "../etc"
        self.assertIsNone(generar_seo._fila_a_evento(fila_id_malo))

    def test_generar_sitio_seo_crea_eventos_provincias_sitemap_y_limpia_obsoletos(self):
        hoy = date(2026, 12, 18)
        eventos = [
            {
                "id": "ev_cba_1",
                "nombre": "Taller de Quincha y Barro",
                "direccion": "San Marcos Sierras",
                "periodo": "",
                "fecha_inicio": "2027-02-15",
                "fecha_fin": "2027-02-16",
                "es_virtual": False,
                "provincia": "Córdoba",
                "descripcion": "Jornada práctica de quincha.</script><script>alert(1)</script>",
                "organizador": "Ecoescuela Tay",
                "link_promocion": "https://www.instagram.com/p/ABC123/",
                "tipo_evento": "Taller",
                "imagen": "https://drive.google.com/uc?export=view&id=DRIVE1",
                "contacto": "info@ecoescuela.org.ar",
                "pais": "Argentina",
                "username": "ecoescuela_tay",
            },
            {
                "id": "ev_virt_1",
                "nombre": "Charla de Estufas Rocket",
                "direccion": "",
                "periodo": "",
                "fecha_inicio": "2027-01-20",
                "fecha_fin": "",
                "es_virtual": True,
                "provincia": "",
                "descripcion": "Encuentro online en vivo.",
                "organizador": "Red Bio",
                "link_promocion": "https://www.instagram.com/p/VIRT1/",
                "tipo_evento": "Charla",
                "imagen": "",
                "contacto": "",
                "pais": "Argentina",
                "username": "redbio",
            },
            {
                "id": "ev_pasado_reciente",
                "nombre": "Minga de Revoques",
                "direccion": "El Bolsón",
                "periodo": "",
                "fecha_inicio": "2026-11-20",
                "fecha_fin": "",
                "es_virtual": False,
                "provincia": "Río Negro",
                "descripcion": "Ya ocurrió hace menos de 90 días.",
                "organizador": "Casa Barro",
                "link_promocion": "",
                "tipo_evento": "Minga",
                "imagen": "",
                "contacto": "",
                "pais": "Argentina",
                "username": "",
            },
            {
                "id": "ev_pasado_viejo",
                "nombre": "Curso Antiguo",
                "direccion": "Salta",
                "periodo": "",
                "fecha_inicio": "2026-06-01",
                "fecha_fin": "",
                "es_virtual": False,
                "provincia": "Salta",
                "descripcion": "Más de 90 días atrás.",
                "organizador": "Viejo",
                "link_promocion": "",
                "tipo_evento": "Curso",
                "imagen": "",
                "contacto": "",
                "pais": "Argentina",
                "username": "",
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Carpetas obsoletas que deben limpiarse
            (root / "evento" / "obsoleto_99").mkdir(parents=True)
            (root / "evento" / "obsoleto_99" / "index.html").write_text("old", encoding="utf-8")
            (root / "eventos" / "salta").mkdir(parents=True)
            (root / "eventos" / "salta" / "index.html").write_text("old", encoding="utf-8")

            res = generar_seo.generar_sitio_seo(eventos, root, hoy=hoy)

            self.assertEqual(res["vigentes"], 2)
            self.assertEqual(res["pasados_recientes"], 1)
            self.assertEqual(res["provincias"], 2)

            # Evento vigente: HTML, OpenGraph Drive normalizado, JSON-LD válido y seguro
            html_cba = (root / "evento" / "ev_cba_1" / "index.html").read_text(encoding="utf-8")
            self.assertIn('content="index, follow"', html_cba)
            self.assertIn("https://drive.google.com/thumbnail?id=DRIVE1&amp;sz=w1200", html_cba)
            self.assertIn("@hayminga", html_cba)
            self.assertNotIn("<script>alert(1)</script>", html_cba)

            m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html_cba, re.DOTALL)
            self.assertIsNotNone(m)
            ld = json.loads(m.group(1).replace("\\/", "/"))
            self.assertEqual(ld["@type"], "Event")
            self.assertEqual(ld["startDate"], "2027-02-15")
            self.assertEqual(ld["location"]["address"]["addressRegion"], "Córdoba")

            # Evento pasado reciente: existe sin 404 pero con noindex y sin JSON-LD Event
            html_pasado = (root / "evento" / "ev_pasado_reciente" / "index.html").read_text(encoding="utf-8")
            self.assertIn('content="noindex, follow"', html_pasado)
            self.assertIn("Este evento ya finalizó", html_pasado)
            self.assertNotIn("application/ld+json", html_pasado)

            # Evento pasado > 90 días y carpetas obsoletas fueron removidos
            self.assertFalse((root / "evento" / "ev_pasado_viejo").exists())
            self.assertFalse((root / "evento" / "obsoleto_99").exists())
            self.assertFalse((root / "eventos" / "salta").exists())

            # Landings por provincia y virtual
            self.assertTrue((root / "eventos" / "cordoba" / "index.html").exists())
            self.assertTrue((root / "eventos" / "virtual" / "index.html").exists())
            html_landing = (root / "eventos" / "cordoba" / "index.html").read_text(encoding="utf-8")
            self.assertIn("Talleres y eventos de bioconstrucción en Córdoba", html_landing)
            self.assertIn("https://hayminga.org/evento/ev_cba_1/", html_landing)

            # Sitemap incluye home, landings y vigentes — NO pasados
            sitemap = (root / "sitemap.xml").read_text(encoding="utf-8")
            self.assertIn("<loc>https://hayminga.org/</loc>", sitemap)
            self.assertIn("<loc>https://hayminga.org/eventos/cordoba/</loc>", sitemap)
            self.assertIn("<loc>https://hayminga.org/eventos/virtual/</loc>", sitemap)
            self.assertIn("<loc>https://hayminga.org/evento/ev_cba_1/</loc>", sitemap)
            self.assertNotIn("ev_pasado_reciente", sitemap)

            robots = (root / "robots.txt").read_text(encoding="utf-8")
            self.assertIn("Sitemap: https://hayminga.org/sitemap.xml", robots)


class Motor2AvisosOrganizadoresTests(unittest.TestCase):
    def _evento(self, **overrides):
        base = {
            "nombre": "Taller de Adobe",
            "username": "organizador_bio",
            "estado": "confirmado",
            "activo": True,
            "ya_taggeado_hayminga": False,
        }
        base.update(overrides)
        return base

    def test_extraer_email_de_texto_filtra_ruido(self):
        self.assertEqual(
            hiker_pipeline._extraer_email_de_texto("Consultas a talleres@bioobra.org.ar o por DM"),
            "talleres@bioobra.org.ar",
        )
        self.assertEqual(
            hiker_pipeline._extraer_email_de_texto("Escribinos a hola@hayminga.org o foto@2x.png"),
            "",
        )

    @patch("src.hiker_pipeline._hiker_get")
    def test_resolver_user_id_pais_y_email_usa_biography_como_fallback(self, mock_get):
        resp = MagicMock()
        resp.json.return_value = {
            "pk": 98765,
            "public_phone_country_code": "54",
            "public_email": "",
            "biography": "Bioconstrucción en Sierras Chicas 🌿 info@sierrasbio.com.ar",
        }
        mock_get.return_value = resp

        uid, pais, email = hiker_pipeline.resolver_user_id_pais_y_email("sierrasbio")
        self.assertEqual(uid, 98765)
        self.assertEqual(pais, "")
        self.assertEqual(email, "info@sierrasbio.com.ar")

    @patch("src.hiker_pipeline.avisar_evento_publicado", return_value=True)
    def test_evento_confirmado_activo_si_manda_aviso_y_asigna_id(self, avisar):
        evento = self._evento(estado="confirmado", activo=True)
        validaciones, detalle = [0], []

        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_bio": "org@bio.com.ar"}, set(), {}, {}, {},
            validaciones, detalle,
        )

        self.assertTrue(evento.get("id"))
        avisar.assert_called_once_with(evento, "org@bio.com.ar", False, False)
        self.assertEqual(validaciones, [1])
        self.assertEqual(len(detalle), 1)

    @patch("src.hiker_pipeline.avisar_evento_publicado")
    def test_evento_descartado_nunca_manda_aviso(self, avisar):
        evento = self._evento(estado="descartado", activo=True)
        hiker_pipeline._intentar_publicar_con_email(
            evento, {"organizador_bio": "org@bio.com.ar"}, set(), {}, {}, {}, [0], [],
        )
        avisar.assert_not_called()

    @patch("src.hiker_pipeline.avisar_evento_publicado", return_value=True)
    def test_fallback_email_desde_contacto_y_caption_sin_ensuciar_cache_cuenta(self, avisar):
        evento = self._evento(
            estado="confirmado",
            activo=True,
            contacto="",
            _caption="Inscripciones por mail a talleres@quincha.ar — cupos limitados",
        )
        email_nuevos = {}
        validaciones, detalle = [0], []

        hiker_pipeline._intentar_publicar_con_email(
            evento, {}, set(), {}, {}, email_nuevos,
            validaciones, detalle, resolver_si_falta=False,
        )

        avisar.assert_called_once_with(evento, "talleres@quincha.ar", False, False)
        self.assertEqual(email_nuevos, {})
        self.assertEqual(validaciones, [1])

    @patch("src.hiker_pipeline.requests.post")
    def test_avisar_evento_publicado_incluye_url_evento(self, mock_post):
        mock_post.return_value.json.return_value = {"success": True}
        with patch.dict(os.environ, {
            "APPS_SCRIPT_URL": "https://script.google.com/macros/s/fake/exec",
            "APPS_SCRIPT_SHARED_SECRET": "sec",
        }):
            ok = hiker_pipeline.avisar_evento_publicado(
                {"id": "abc1234567", "nombre": "Taller de Quincha"},
                "org@bio.com.ar",
            )
        self.assertTrue(ok)
        payload = json.loads(mock_post.call_args.kwargs["data"])
        self.assertEqual(payload["urlEvento"], "https://hayminga.org/evento/abc1234567/")

    @patch("src.hiker_pipeline.requests.post")
    def test_avisar_evento_publicado_fallback_home_sin_id(self, mock_post):
        mock_post.return_value.json.return_value = {"success": True}
        with patch.dict(os.environ, {
            "APPS_SCRIPT_URL": "https://script.google.com/macros/s/fake/exec",
            "APPS_SCRIPT_SHARED_SECRET": "sec",
        }):
            ok = hiker_pipeline.avisar_evento_publicado(
                {"nombre": "Taller sin ID"},
                "org@bio.com.ar",
            )
        self.assertTrue(ok)
        payload = json.loads(mock_post.call_args.kwargs["data"])
        self.assertEqual(payload["urlEvento"], "https://hayminga.org/")


if __name__ == "__main__":
    unittest.main()
