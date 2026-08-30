from cad2gis.models import GISFeature


STANDARD_CODES = {
    "SITE": "4102011",
    "BOITE": "4103011",
    "PTECH": "4104011",
    "IMB": "4101011",
    "CABLE": "4203011",
    "INFRASTRUCTURE": "4204011",
    "ZPM": "4304011",
    "ZNRO": "4305011",
}


def feature(layer, handle, geometry, props=None):
    return GISFeature(
        handle=handle,
        feature_type=layer,
        standard_code=STANDARD_CODES[layer],
        geometry=geometry,
        layer=layer,
        fixed_props=dict(props or {}),
    )
