from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from cad2gis.qgis_value_domains import (
    load_profile_value_maps,
    qgis_value_map_config,
    read_value_domain_csv,
    resolve_physical_field_name,
    write_value_domain_snapshot,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _values(result, layer: str, field: str) -> list[str]:
    return [option.value for option in result.value_maps[(layer, field)]]


class QgisValueDomainTests(unittest.TestCase):
    def test_morocco_profile_loads_only_resolved_schema_domains(self):
        result = load_profile_value_maps(PROJECT_ROOT, "morocco")

        self.assertEqual(len(result.value_maps), 29)
        self.assertEqual(
            _values(result, "SITE", "TYPE"),
            [
                "NRO",
                "PM",
                "FDT",
                "ARMOIRE DE RUE",
                "BATIMENT",
                "LOCAL TECHNIQUE",
                "SHELTER",
            ],
        )
        self.assertEqual(len(_values(result, "PTECH", "NATURE")), 121)
        self.assertEqual(
            _values(result, "PTECH", "NATURE")[-5:],
            ["PNP4", "PNS1", "PNS2", "PNS3", "AUTRE"],
        )
        self.assertEqual(
            _values(result, "PTECH", "TYPE_APPUI"), ["NA", "NR"]
        )
        self.assertEqual(
            _values(result, "BOITE", "TYPE"),
            [
                "BPE",
                "PBO",
                "BPI",
                "PTO",
                "FAT",
                "CLOSURE",
                "SPLITTER",
                "OTB",
                "SLIMBOX",
                "BLACKBOX",
                "ACCESS_BOX",
            ],
        )
        self.assertEqual(
            _values(result, "IMB", "TYPE_VOIE"), ["RUE", "AV", "BD", "NR"]
        )
        self.assertEqual(
            _values(result, "SITE", "MODE_POSE"), ["ARMOIRE DE RUE", "AERIEN"]
        )
        self.assertEqual(
            _values(result, "IMB", "TYPE_CLIENT"),
            [
                "RESIDENTIEL",
                "PROFESSIONNEL",
                "ADMINISTRATION",
                "ENTREPRISE",
                "OPERATEUR",
                "PRIVE",
            ],
        )
        self.assertEqual(
            _values(result, "IMB", "RACCORDEMENT"),
            ["SOUTERRAIN", "FACADE", "AERIEN", "COLONNE MONTANTE"],
        )
        self.assertNotIn(
            "EN COURS DE DEPMOIEMENT", _values(result, "BOITE", "STATUT")
        )
        self.assertEqual(
            _values(result, "IMB", "SOUS_SOL_COMMUN"), ["OUI", "NON", "NC"]
        )
        self.assertEqual(result.unresolved, {})

    def test_indonesia_and_morocco_share_the_same_engineering_value_domains(self):
        result = load_profile_value_maps(PROJECT_ROOT, "indonesia")
        morocco = load_profile_value_maps(PROJECT_ROOT, "morocco")

        self.assertEqual(len(result.value_maps), 29)
        self.assertEqual(result.value_maps, morocco.value_maps)
        self.assertEqual(
            _values(result, "SITE", "MODE_POSE"), ["ARMOIRE DE RUE", "AERIEN"]
        )
        self.assertIn("NRO", _values(result, "SITE", "TYPE"))
        self.assertIn("FDT", _values(result, "SITE", "TYPE"))
        self.assertIn("FAT", _values(result, "BOITE", "TYPE"))
        self.assertNotIn("FDT", _values(result, "BOITE", "TYPE"))
        self.assertNotIn("ONT", _values(result, "BOITE", "TYPE"))
        self.assertIn("PRIVE", _values(result, "IMB", "TYPE_CLIENT"))
        self.assertEqual(_values(result, "PTECH", "TYPE_APPUI"), ["NA", "NR"])
        self.assertEqual(result.unresolved, {})

    def test_csv_reader_deduplicates_rows_and_keeps_stored_value(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "domain.csv"
            path.write_text(
                "Visible label ;STORED VALUE \n"
                "Visible label ;STORED VALUE \n"
                "AUTRE;AUTRE\n",
                encoding="utf-8-sig",
            )

            options = read_value_domain_csv(path)

        self.assertEqual(
            [(item.label, item.value) for item in options],
            [("Visible label", "STORED VALUE "), ("AUTRE", "AUTRE")],
        )

    def test_resolve_physical_field_name_uses_explicit_aliases(self):
        aliases = {
            "TYPE_STRUC": "TYPE_STRUCTURE",
            "RACCORDEME": "RACCORDEMENT",
        }

        self.assertEqual(
            resolve_physical_field_name(
                ["TYPE_STRUC", "RACCORDEME"], "TYPE_STRUCTURE", aliases
            ),
            "TYPE_STRUC",
        )
        self.assertEqual(
            resolve_physical_field_name(
                ["TYPE_STRUC", "RACCORDEME"], "RACCORDEMENT", aliases
            ),
            "RACCORDEME",
        )
        self.assertEqual(resolve_physical_field_name(["TYPE"], "TYPE", aliases), "TYPE")
        self.assertIsNone(resolve_physical_field_name(["TYPE"], "MISSING", aliases))

    def test_qgis_widget_config_preserves_option_order_and_label_value_pairs(self):
        result = load_profile_value_maps(PROJECT_ROOT, "morocco")

        config = qgis_value_map_config(result.value_maps[("SITE", "TYPE")])

        self.assertEqual(
            config,
            {
                "map": [
                    {"NRO": "NRO"},
                    {"PM": "PM"},
                    {"FDT": "FDT"},
                    {"ARMOIRE DE RUE": "ARMOIRE DE RUE"},
                    {"BATIMENT": "BATIMENT"},
                    {"LOCAL TECHNIQUE": "LOCAL TECHNIQUE"},
                    {"SHELTER": "SHELTER"},
                ]
            },
        )

    def test_snapshot_lists_every_profile_field_for_delivery_audit(self):
        result = load_profile_value_maps(PROJECT_ROOT, "indonesia")
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "qgis_value_domains.csv"

            write_value_domain_snapshot(result, path)

            rows = path.read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(rows[0], "LAYER;FIELD;LABEL;VALUE")
        self.assertIn("SITE;TYPE;FDT;FDT", rows)
        self.assertIn("BOITE;TYPE;FAT;FAT", rows)
        self.assertIn("PTECH;NATURE;AUTRE;AUTRE", rows)


if __name__ == "__main__":
    unittest.main()
