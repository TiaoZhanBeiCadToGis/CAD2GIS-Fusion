import json
from pathlib import Path


def test_official_schema_uses_competition_field_names_without_internal_aliases():
    schema_path = (
        Path(__file__).parents[1] / "config" / "morocco_template_schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    assert list(schema["CABLE"]) == [
        "CODE", "NOM", "REF_PLAQUE", "REF_NRO", "REF_PM", "CODE_INFRA",
        "ORIGINE", "EXTREMITE", "TYPE_CABLE", "DIAMETRE", "MODE_POSE",
        "CAPACITE", "MODULO", "FABRIQUANT", "REF_PRODUIT", "TYPE_FIBRE",
        "NB_FIBRE_UTIL", "NB_FIBRE_DISP", "STATUT", "PROPRIETAIRE",
        "GESTIONNAIRE", "TYPE_PROP", "LONGUEUR", "COMMENT",
    ]
    assert "REF_PM" not in schema["ZPM"]
    assert "TYPE_STRUCTURE" in schema["BOITE"]
    assert "NB_LOGEMENT" in schema["BOITE"]
    assert "NB_CASSETTES_MAX" in schema["BOITE"]
    assert "COMPLEMENT_NUM" in schema["IMB"]
    assert "NB_LOC_TOT" in schema["IMB"]
    assert "NUM_GESTIONNAIRE" in schema["IMB"]
    assert "COL_MONTANTE" in schema["IMB"]
    assert "SOUS_SOL_COMMUN" in schema["IMB"]
    assert schema["SITE"]["ADRESSSE"][0] == "string"
    assert schema["PTECH"]["ADRESSSE"][0] == "string"
