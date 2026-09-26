from __future__ import annotations

import csv
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

from cad2gis.qgis_value_domains import (
    read_qgis_value_maps,
    validate_qgis_value_maps,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FINAL_ROOT = PROJECT_ROOT / "data" / "output" / "final"


class QgisValueDomainArtifactTests(unittest.TestCase):
    def _assert_delivery(self, country: str, qgz_name: str, expected_count: int):
        shape = FINAL_ROOT / country / "Shape"
        value_maps = read_qgis_value_maps(shape / qgz_name)
        validation = validate_qgis_value_maps(
            PROJECT_ROOT, country.lower(), shape, qgz_name
        )

        self.assertEqual(len(value_maps), expected_count)
        self.assertEqual(validation["value_map_count"], expected_count)
        self.assertTrue((shape / "qgis_value_domains.csv").is_file())
        with (shape / "qgis_value_domains.csv").open(
            "r", encoding="utf-8-sig", newline=""
        ) as stream:
            rows = list(csv.DictReader(stream, delimiter=";"))
        self.assertTrue(rows)
        return value_maps

    def test_morocco_qgz_and_qml_preserve_editor_domains(self):
        maps = self._assert_delivery("Morocco", "AGA_Morocco.qgz", 26)

        self.assertEqual(
            maps[("SITE", "TYPE")],
            ["NRO", "PM", "ARMOIRE DE RUE", "BATIMENT", "LOCAL TECHNIQUE", "SHELTER"],
        )
        qml_root = ET.parse(FINAL_ROOT / "Morocco" / "Shape" / "SITE.qml").getroot()
        qml_fields = {
            field.get("name"): field.find("editWidget").get("type")
            for field in qml_root.findall("./fieldConfiguration/field")
        }
        self.assertEqual(qml_fields["TYPE"], "ValueMap")

    def test_indonesia_qgz_uses_only_reviewed_project_domains(self):
        maps = self._assert_delivery(
            "Indonesia", "Gorontalo_Indonesia.qgz", 23
        )

        self.assertEqual(maps[("SITE", "TYPE")], ["FDT"])
        self.assertEqual(maps[("BOITE", "TYPE")], ["FAT"])
        self.assertEqual(maps[("PTECH", "NATURE")], ["AUTRE"])
        self.assertNotIn("NRO", maps[("SITE", "TYPE")])


if __name__ == "__main__":
    unittest.main()
