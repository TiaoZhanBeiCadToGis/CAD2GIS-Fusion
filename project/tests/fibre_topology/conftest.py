from pathlib import Path

import geopandas as gpd
import pytest
from openpyxl import Workbook
from shapely.geometry import LineString, Point


def _save_workbook(path: Path, title: str) -> tuple[Workbook, object]:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    return workbook, sheet


@pytest.fixture
def source_paths(tmp_path):
    from cad2gis.fibre_topology.sources import SourcePaths

    gis_path = tmp_path / "facts.gpkg"
    cables = gpd.GeoDataFrame(
        [
            {
                "CODE": "CTR-JAD-MAR-01-1002",
                "ORIGINE": "BPE-JAD-MAR-1003",
                "EXTREMITE": "JAD-MAR-0002",
                "CAPACITE": 24,
                "NB_FIBRE_U": None,
                "NB_FIBRE_D": None,
                "REF_PM": "JAD-MAR-0001",
                "TYPE_CABLE": "TRANSPORT",
                "CODE_INFRA": "UNF-INF-0032",
                "geometry": LineString([(0, 0), (1, 0)]),
            },
            {
                "CODE": "CDI-JAD-MAR-01-1006",
                "ORIGINE": "JAD-MAR-0001",
                "EXTREMITE": "BPE-JAD-MAR-1006",
                "CAPACITE": 144,
                "NB_FIBRE_U": 122,
                "NB_FIBRE_D": 22,
                "REF_PM": "JAD-MAR-0001",
                "TYPE_CABLE": "DISTRIBUTION",
                "CODE_INFRA": "UNF-INF-0001",
                "geometry": LineString([(0, 0), (2, 0)]),
            },
            {
                "CODE": "CDI-JAD-MAR-01-0001",
                "ORIGINE": "BPE-JAD-MAR-1006",
                "EXTREMITE": "PBO-JAD-MAR-0001",
                "CAPACITE": 24,
                "NB_FIBRE_U": 10,
                "NB_FIBRE_D": 2,
                "REF_PM": "JAD-MAR-0001",
                "TYPE_CABLE": "DISTRIBUTION",
                "CODE_INFRA": "UNF-INF-0088",
                "geometry": LineString([(2, 0), (3, 0)]),
            },
        ],
        crs="EPSG:4326",
    )
    cables.to_file(gis_path, layer="CABLE", driver="GPKG")
    boxes = gpd.GeoDataFrame(
        [
            {
                "CODE": "BPE-JAD-MAR-1006",
                "TYPE": "BPE",
                "REF_PM": "JAD-MAR-0001",
                "NB_SPLICES": 1,
                "geometry": Point(2, 0),
            }
        ],
        crs="EPSG:4326",
    )
    boxes.to_file(gis_path, layer="BOITE", driver="GPKG", mode="a")

    routes = tmp_path / "Routes_Optiques.xlsx"
    workbook, sheet = _save_workbook(routes, "Routes_Optiques")
    sheet.append(
        [
            "PM", "Destination", "Long.", "Tiroir", "F", "Tiroir",
            "Cable", "BPE+Long.Inter.", "CAS", "F", "Tiroir", "Cable",
            "BPE+Long.Inter.", "CAS", "F", "Tiroir", "Cable",
        ]
    )
    sheet.append(
        [
            "JAD-MAR-0001", "PBO-JAD-MAR-0001", 57, "TDI01-MRJ01", 1, 1,
            "CDI-JAD-MAR-01-1006", "BPE-JAD-MAR-1006 | 44.122ml",
            "PASSAGE", 1, 1, "CDI-JAD-MAR-01-0001",
            "PBO-JAD-MAR-0001 | 13.474ml", "EPISSURE", 1, 1, "ABONNE",
        ]
    )
    sheet.append(
        [
            "JAD-MAR-0001", None, None, "TDI01-MRJ01", 9, 9,
            "CDI-JAD-MAR-01-1006", "BPE-JAD-MAR-1006 | 44.122ml",
            "STOCKEE", 9, 9, "CDI-JAD-MAR-01-1007",
            "BPE-JAD-MAR-1007 | 24.252ml", "STOCKEE", 9, 9,
            "CDI-JAD-MAR-01-0009", "PBO-JAD-MAR-0009 | 10.558ml",
            "STOCKEE", 9, 9, None,
        ]
    )
    workbook.save(routes)

    plans = tmp_path / "Plans_de_Boite.xlsx"
    workbook, sheet = _save_workbook(plans, "BPE-JAD-MAR-1006")
    sheet["A1"] = "BPE-JAD-MAR-1006"
    sheet.append([])
    for row in range(3, 14):
        sheet.cell(row=row, column=1, value=None)
    sheet.append(["Nom Cable", "Tube", "Fibre", "Type", "Fibre", "Tube", "Nom Cable"])
    sheet.append(
        [
            "CDI-JAD-MAR-01-1006", "Tube 1", "F1", "EPISSURE",
            "F1", "Tube 1", "CDI-JAD-MAR-01-0001",
        ]
    )
    pbo = workbook.create_sheet("PBO-JAD-MAR-0001")
    pbo.cell(row=14, column=1, value="Nom Cable")
    pbo.cell(row=14, column=2, value="Tube")
    pbo.cell(row=14, column=3, value="Fibre")
    pbo.cell(row=14, column=4, value="Type")
    pbo.cell(row=14, column=5, value="Fibre")
    pbo.cell(row=14, column=6, value="Tube")
    pbo.cell(row=14, column=7, value="Nom Cable")
    pbo.append(
        ["CDI-JAD-MAR-01-0001", "Tube 1", "F1", "ABONNE", None, None, None]
    )
    workbook.save(plans)

    bay = tmp_path / "Plan_de_Baie.xlsx"
    workbook, sheet = _save_workbook(bay, "Plan Baie")
    sheet.cell(row=9, column=3, value="Position\nPlateau")
    sheet.cell(row=9, column=29, value="Tubes")
    sheet.cell(row=9, column=30, value="REFERENCE CABLE")
    for offset in range(24):
        sheet.cell(row=10, column=4 + offset, value=offset + 1)
        sheet.cell(row=21, column=4 + offset, value=offset + 1)
    sheet.cell(row=21, column=3, value="TDI01-MRJ01-A")
    sheet.cell(row=21, column=29, value="Tube 1-Tube 2")
    sheet.cell(row=21, column=30, value="CDI-JAD-MAR-01-1006")
    for offset in range(24):
        sheet.cell(row=22, column=4 + offset, value=offset + 1)
    sheet.cell(row=22, column=3, value="TDI01-MRJ01-B")
    sheet.cell(row=22, column=29, value="Tube 3-Tube 4")
    sheet.merge_cells("AD21:AD22")
    workbook.save(bay)

    synoptique = tmp_path / "Synoptique.xlsx"
    workbook, sheet = _save_workbook(synoptique, "SYNO_MRJ01")
    sheet["B5"] = "JAD-MAR-0001 - MRJ01"
    sheet["Z14"] = "BPE-JAD-MAR-1006"
    sheet["T17"] = "CDI-JAD-MAR-01-1006"
    workbook.save(synoptique)

    return SourcePaths(
        gis_path=gis_path,
        routes_optiques=routes,
        plans_de_boite=plans,
        plan_de_baie=bay,
        synoptique=synoptique,
    )


@pytest.fixture
def assembled_dataset(source_paths):
    from cad2gis.fibre_topology.assembler import assemble_topology
    from cad2gis.fibre_topology.sources import parse_source_bundle

    return assemble_topology(
        parse_source_bundle(source_paths), project_code="EJA01-MRJ01"
    )


@pytest.fixture
def package_dir(assembled_dataset, tmp_path):
    from cad2gis.fibre_topology.package import write_topology_package
    from cad2gis.fibre_topology.quality import validate_topology

    destination = tmp_path / "topology"
    write_topology_package(
        assembled_dataset,
        destination,
        quality_issues=validate_topology(assembled_dataset),
    )
    return destination


@pytest.fixture
def topology_package(package_dir):
    from cad2gis.fibre_topology.package import load_topology_package

    return load_topology_package(package_dir)
