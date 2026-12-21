import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

os.environ.setdefault("GOOGLE_SPREADSHEET_ID", "test-spreadsheet-id")

from src import generar_carrusel_ig, publicar_carrusel_ig, publicar_novedades_ig


class GenerarCarruselIgTests(unittest.TestCase):
    def _eventos_sample(self):
        return [
            {
                "id": "ev001",
                "nombre": "Taller de Quincha y Barro en Sierras Chicas",
                "direccion": "San Marcos Sierras",
                "periodo": "",
                "fecha_inicio": "2026-12-26",
                "fecha_fin": "2026-12-27",
                "es_virtual": False,
                "provincia": "Córdoba",
                "organizador": "Ecoescuela Tay",
                "imagen": "",
                "username": "ecoescuela_tay",
            },
            {
                "id": "ev002",
                "nombre": "Charla de Estufas Rocket",
                "direccion": "",
                "periodo": "",
                "fecha_inicio": "2026-12-29",
                "fecha_fin": "",
                "es_virtual": True,
                "provincia": "",
                "organizador": "Red Bio",
                "imagen": "",
                "username": "redbio_ar",
            },
            {
                "id": "ev_pasado",
                "nombre": "Evento Pasado",
                "direccion": "Mendoza",
                "periodo": "",
                "fecha_inicio": "2026-11-01",
                "fecha_fin": "",
                "es_virtual": False,
                "provincia": "Mendoza",
                "organizador": "Viejo",
                "imagen": "",
                "username": "viejo",
            },
        ]

    def test_seleccionar_eventos_excluye_pasados_y_ordena_por_fecha(self):
        hoy = date(2026, 12, 19)
        elegidos = generar_carrusel_ig.seleccionar_eventos_carrusel(self._eventos_sample(), hoy=hoy)
        self.assertEqual([e["id"] for e in elegidos], ["ev001", "ev002"])

    def test_generar_carrusel_crea_jpegs_1080_manifest_y_limpia_viejos(self):
        hoy = date(2026, 12, 19)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "assets" / "ig-carrusel" / "actual"
            out_dir.mkdir(parents=True)
            (out_dir / "placa-99.jpg").write_bytes(b"viejo")

            manifest = generar_carrusel_ig.generar_carrusel(
                self._eventos_sample(), root, hoy=hoy, descargar_flyers=False
            )

            self.assertEqual(manifest["clave"], "carrusel_ig:2026-W51")
            self.assertEqual(manifest["eventos_count"], 2)
            # 1 portada + 2 eventos + 1 cierre = 4 placas
            self.assertEqual(len(manifest["placas"]), 4)
            self.assertFalse((out_dir / "placa-99.jpg").exists())
            self.assertIn("@hayminga", manifest["caption"])
            self.assertIn("#hayminga", manifest["caption"])
            self.assertIn("@ecoescuela_tay", manifest["caption"])
            self.assertEqual(manifest["placas"][1]["username"], "ecoescuela_tay")
            self.assertEqual(manifest["placas"][2]["username"], "redbio_ar")

            for placa in manifest["placas"]:
                p = out_dir / placa["archivo"]
                self.assertTrue(p.exists())
                with Image.open(p) as im:
                    self.assertEqual(im.format, "JPEG")
                    self.assertEqual(im.size, (1080, 1080))

    def test_generar_carrusel_sin_eventos_no_falla(self):
        hoy = date(2026, 12, 19)
        with tempfile.TemporaryDirectory() as tmp:
            manifest = generar_carrusel_ig.generar_carrusel([], Path(tmp), hoy=hoy, descargar_flyers=False)
            self.assertEqual(manifest["eventos_count"], 0)
            self.assertEqual(manifest["placas"], [])

    def test_prioriza_por_empezar_y_deduplica_co_organizadores(self):
        hoy = date(2026, 12, 19)
        eventos = [
            {
                "id": "ev_en_curso",
                "nombre": "Voluntariado Largo",
                "fecha_inicio": "2026-09-01",
                "fecha_fin": "2027-02-28",
                "es_virtual": False,
                "provincia": "Buenos Aires",
                "username": "huerta",
            },
            {
                "id": "ev_nuevo_a",
                "nombre": "Permacultura y Agua",
                "fecha_inicio": "2027-01-09",
                "fecha_fin": "2027-01-15",
                "es_virtual": False,
                "provincia": "Córdoba",
                "username": "elarbolescueladepermacultura",
            },
            {
                "id": "ev_nuevo_b",
                "nombre": "Permacultura y Agua",
                "fecha_inicio": "2027-01-09",
                "fecha_fin": "2027-01-15",
                "es_virtual": False,
                "provincia": "Córdoba",
                "username": "luciano_kordon",
            },
        ]
        elegidos = generar_carrusel_ig.seleccionar_eventos_carrusel(eventos, hoy=hoy)
        self.assertEqual([e["id"] for e in elegidos], ["ev_nuevo_a", "ev_en_curso"])
        self.assertEqual(elegidos[0]["_usernames_extra"], ["luciano_kordon"])
        caption = generar_carrusel_ig.armar_caption(elegidos, hoy)
        self.assertIn("@elarbolescueladepermacultura", caption)
        self.assertIn("@luciano_kordon", caption)

    @patch("src.generar_carrusel_ig._descargar_flyer")
    def test_saltea_eventos_sin_flyer_descargable(self, mock_dl):
        hoy = date(2026, 12, 19)
        img_ok = Image.new("RGB", (400, 400), (120, 80, 40))
        mock_dl.side_effect = [None, img_ok]

        with tempfile.TemporaryDirectory() as tmp:
            manifest = generar_carrusel_ig.generar_carrusel(
                self._eventos_sample(), Path(tmp), hoy=hoy, descargar_flyers=True
            )
            self.assertEqual(manifest["eventos_count"], 1)
            # portada + 1 evento con flyer + cierre = 3 placas
            self.assertEqual(len(manifest["placas"]), 3)
            self.assertEqual(manifest["placas"][1]["username"], "redbio_ar")


class PublicarCarruselIgTests(unittest.TestCase):
    def _manifest(self):
        return {
            "clave": "carrusel_ig:2026-W51",
            "generado": "2026-12-19",
            "caption": "Agenda de bioconstrucción 🌿 #hayminga",
            "eventos_count": 1,
            "placas": [
                {"archivo": "placa-01.jpg", "url": "https://hayminga.org/assets/ig-carrusel/actual/placa-01.jpg", "username": ""},
                {"archivo": "placa-02.jpg", "url": "https://hayminga.org/assets/ig-carrusel/actual/placa-02.jpg", "username": "org_privada"},
                {"archivo": "placa-03.jpg", "url": "https://hayminga.org/assets/ig-carrusel/actual/placa-03.jpg", "username": ""},
            ],
        }

    @patch("src.publicar_carrusel_ig.requests.get")
    @patch("src.publicar_carrusel_ig.requests.post")
    def test_publicar_carrusel_en_meta_hace_fallback_sin_user_tags_si_falla_una_cuenta(self, mock_post, mock_get):
        # Secuencia de POSTs:
        # 1. placa-01 (sin tag) -> 200 id=item1
        # 2. placa-02 (con user_tags=@org_privada) -> 400 (cuenta restringe tags)
        # 3. placa-02 (retry sin user_tags) -> 200 id=item2
        # 4. placa-03 (sin tag) -> 200 id=item3
        # 5. parent CAROUSEL -> 200 id=parent1
        # 6. media_publish -> 200 id=pub999
        def _resp(status=200, body=None):
            r = MagicMock()
            r.status_code = status
            r.json.return_value = body or {}
            r.text = json.dumps(body or {})
            if status >= 400:
                r.raise_for_status.side_effect = RuntimeError(f"HTTP {status}")
            return r

        mock_post.side_effect = [
            _resp(200, {"id": "item1"}),
            _resp(400, {"error": {"message": "User cannot be tagged"}}),
            _resp(200, {"id": "item2"}),
            _resp(200, {"id": "item3"}),
            _resp(200, {"id": "parent1"}),
            _resp(200, {"id": "pub999"}),
        ]
        mock_get.return_value = _resp(200, {"status_code": "FINISHED"})

        media_id = publicar_carrusel_ig.publicar_carrusel_en_meta("178414000001", "tok", self._manifest())
        self.assertEqual(media_id, "pub999")
        # Verifica que la 2da llamada llevó user_tags y el retry (3ra) no
        self.assertIn("user_tags", mock_post.call_args_list[1].kwargs["data"])
        self.assertNotIn("user_tags", mock_post.call_args_list[2].kwargs["data"])
        # Verifica parent CAROUSEL con los 3 children
        parent_data = mock_post.call_args_list[4].kwargs["data"]
        self.assertEqual(parent_data["media_type"], "CAROUSEL")
        self.assertEqual(parent_data["children"], "item1,item2,item3")

    def test_ejecutar_dry_run_no_llama_meta_ni_sheets(self):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(json.dumps(self._manifest()), encoding="utf-8")
            res = publicar_carrusel_ig.ejecutar(mpath, publicar=False)
            self.assertEqual(res["status"], "dry_run")
            self.assertEqual(res["placas"], 3)

    @patch("src.publicar_carrusel_ig.publicar_carrusel_en_meta")
    @patch("src.publicar_carrusel_ig._ya_publicado", return_value=True)
    @patch("src.publicar_carrusel_ig.get_service")
    def test_ejecutar_respeta_idempotencia_semanal(self, _svc, _ya, mock_pub):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(json.dumps(self._manifest()), encoding="utf-8")
            with patch.dict(os.environ, {"IG_USER_ID": "178414", "IG_ACCESS_TOKEN": "tok"}):
                res = publicar_carrusel_ig.ejecutar(mpath, publicar=True, esperar_pages=False)
            self.assertEqual(res["status"], "ya_publicado")
            mock_pub.assert_not_called()


class PublicarNovedadesIgTests(unittest.TestCase):
    def _ev(self, eid, nombre="Taller de Quincha", fecha="2027-01-15", username="bioorg"):
        return {
            "id": eid,
            "nombre": nombre,
            "direccion": "San Marcos Sierras",
            "periodo": "",
            "fecha_inicio": fecha,
            "fecha_fin": "",
            "es_virtual": False,
            "provincia": "Córdoba",
            "organizador": "Bio Org",
            "imagen": "https://drive.google.com/uc?export=view&id=FAKE",
            "username": username,
        }

    def test_filtrar_novedades_excluye_ya_publicados_y_deduplica(self):
        eventos = [
            self._ev("ev1", "Taller A", "2027-01-10", "org1"),
            self._ev("ev2", "Taller B", "2027-01-12", "org2"),
            self._ev("ev3", "Taller B", "2027-01-12", "org3"),
        ]
        claves = {"novedad_ig:ev1"}
        out = publicar_novedades_ig.filtrar_novedades(eventos, claves, hoy=date(2026, 12, 21))
        self.assertEqual([e["id"] for e in out], ["ev2"])
        self.assertEqual(out[0]["_usernames_extra"], ["org3"])

    def test_generar_novedades_uno_crea_foto_y_dos_crea_carrusel(self):
        hoy = date(2026, 12, 21)
        with tempfile.TemporaryDirectory() as tmp:
            m1 = publicar_novedades_ig.generar_novedades(
                [self._ev("ev1")], set(), Path(tmp), hoy=hoy, descargar_flyers=False
            )
            self.assertEqual(m1["tipo"], "foto")
            self.assertEqual(len(m1["placas"]), 1)
            self.assertIn("https://hayminga.org/evento/ev1/", m1["caption"])
            self.assertIn("@hayminga", m1["caption"])

            m2 = publicar_novedades_ig.generar_novedades(
                [self._ev("ev1", "Taller 1"), self._ev("ev2", "Taller 2")],
                set(), Path(tmp), hoy=hoy, descargar_flyers=False,
            )
            self.assertEqual(m2["tipo"], "carrusel")
            # 2 eventos + 1 placa cierre = 3 placas
            self.assertEqual(len(m2["placas"]), 3)

    @patch("src.publicar_novedades_ig._descargar_flyer", return_value=None)
    def test_generar_novedades_sin_flyer_devuelve_vacio(self, _dl):
        with tempfile.TemporaryDirectory() as tmp:
            m = publicar_novedades_ig.generar_novedades(
                [self._ev("ev1")], set(), Path(tmp), hoy=date(2026, 12, 21), descargar_flyers=True
            )
            self.assertEqual(m["tipo"], "vacio")
            self.assertEqual(m["eventos_count"], 0)
            self.assertEqual(m["placas"], [])

    @patch("src.publicar_novedades_ig.requests.get")
    @patch("src.publicar_novedades_ig.requests.post")
    def test_publicar_foto_en_meta_con_fallback_sin_tag(self, mock_post, mock_get):
        def _resp(status=200, body=None):
            r = MagicMock(status_code=status)
            r.json.return_value = body or {}
            r.text = json.dumps(body or {})
            if status >= 400:
                r.raise_for_status.side_effect = RuntimeError(f"HTTP {status}")
            return r

        mock_post.side_effect = [
            _resp(400, {"error": {"message": "cannot tag"}}),
            _resp(200, {"id": "c1"}),
            _resp(200, {"id": "pub_foto_1"}),
        ]
        mock_get.return_value = _resp(200, {"status_code": "FINISHED"})
        manifest = {
            "clave": "novedades:2026-12-21-ev1",
            "tipo": "foto",
            "caption": "Recién sumado #hayminga",
            "placas": [{"url": "https://hayminga.org/assets/ig-novedades/actual/placa-01.jpg", "username": "privada"}],
        }
        mid = publicar_novedades_ig.publicar_foto_en_meta("178414", "tok", manifest)
        self.assertEqual(mid, "pub_foto_1")
        self.assertIn("user_tags", mock_post.call_args_list[0].kwargs["data"])
        self.assertNotIn("user_tags", mock_post.call_args_list[1].kwargs["data"])

    @patch("src.publicar_novedades_ig.publicar_foto_en_meta")
    @patch("src.publicar_novedades_ig.cargar_claves_instagram", return_value={"novedad_ig:ev1"})
    @patch("src.publicar_novedades_ig.get_service")
    def test_ejecutar_publicacion_respeta_idempotencia_por_evento(self, _svc, _claves, mock_pub):
        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(json.dumps({
                "clave": "novedades:2026-12-21-ev1",
                "tipo": "foto",
                "eventos_ids": ["ev1"],
                "eventos_count": 1,
                "caption": "hola",
                "placas": [{"url": "https://hayminga.org/assets/ig-novedades/actual/placa-01.jpg", "username": ""}],
            }), encoding="utf-8")
            with patch.dict(os.environ, {"IG_USER_ID": "178414", "IG_ACCESS_TOKEN": "tok"}):
                res = publicar_novedades_ig.ejecutar_publicacion(mpath, publicar=True, esperar_pages=False)
            self.assertEqual(res["status"], "ya_publicado")
            mock_pub.assert_not_called()


if __name__ == "__main__":
    unittest.main()
