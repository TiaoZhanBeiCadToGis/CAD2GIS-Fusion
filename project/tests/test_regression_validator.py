from shapely.geometry import Point

from cad2gis.regression_validator import validate_locked_records


def _feature(handle, layer, code=None, standard_code=None, **props):
    values = {"HANDLE": handle, "CODE": code, "STANDARD_CODE": standard_code, **props}
    values["geometry"] = Point(0, 0)
    return layer, values


def test_validator_reports_pass_regression_and_unreviewed():
    truth = [
        {
            "record_type": "object", "stable_key": "m|object|SITE|A",
            "source_handle": "A", "expected_layer": "SITE",
            "expected_standard_code": "4102011", "expected_code": "AGA-ALB-TR2",
        },
        {
            "record_type": "object", "stable_key": "m|object|BOITE|B",
            "source_handle": "B", "expected_layer": "BOITE",
            "expected_standard_code": "4103011", "expected_code": None,
        },
    ]
    features = dict([
        _feature("A", "SITE", "AGA-ALB-TR2", "4102011"),
        _feature("B", "SITE", "B-1", "4102011"),
        _feature("C", "BOITE", "C-1", "4103011"),
    ])
    features = {layer: [row] for layer, row in features.items()}
    features["SITE"] = [
        _feature("A", "SITE", "AGA-ALB-TR2", "4102011")[1],
        _feature("B", "SITE", "B-1", "4102011")[1],
    ]

    result = validate_locked_records(truth, features)

    assert result["summary"] == {
        "PASS": 1, "REGRESSION": 1, "IMPROVEMENT": 0,
        "UNREVIEWED": 1, "NOT_APPLICABLE": 0, "DATA_ERROR": 0,
    }
    regression = next(item for item in result["details"] if item["status"] == "REGRESSION")
    assert regression["stable_key"] == "m|object|BOITE|B"
    assert "expected layer BOITE" in regression["message"]


def test_validator_marks_missing_object_and_duplicate_output_as_errors():
    truth = [{
        "record_type": "object", "stable_key": "m|object|BOITE|A",
        "source_handle": "A", "expected_layer": "BOITE",
        "expected_standard_code": "4103011", "expected_code": None,
    }]
    missing = validate_locked_records(truth, {"BOITE": []})
    duplicate = validate_locked_records(truth, {
        "BOITE": [_feature("A", "BOITE", "A1", "4103011")[1]],
        "SITE": [_feature("A", "SITE", "A2", "4102011")[1]],
    })

    assert missing["summary"]["REGRESSION"] == 1
    assert duplicate["summary"]["DATA_ERROR"] == 1


def test_validator_checks_verified_and_known_incorrect_topology():
    truth = [
        {
            "record_type": "topology", "stable_key": "i|topology|A",
            "source_handle": "A", "review_status": "VERIFIED",
            "expected_connection": "RIGHT", "forbidden_connection": None,
            "connection_status": "ON_CABLE", "topology_evidence": "SOURCE_CONTACT",
        },
        {
            "record_type": "topology", "stable_key": "i|topology|B",
            "source_handle": "B", "review_status": "KNOWN_INCORRECT",
            "expected_connection": None, "forbidden_connection": "WRONG",
            "connection_status": None, "topology_evidence": None,
        },
    ]
    features = {"BOITE": [
        _feature("A", "BOITE", "A", "4103011", CONNECTED_CABLE="RIGHT", TOPOLOGY_STATUS="ON_CABLE", TOPOLOGY_EVIDENCE="SOURCE_CONTACT")[1],
        _feature("B", "BOITE", "B", "4103011", CONNECTED_CABLE="RIGHT")[1],
    ]}

    result = validate_locked_records(truth, features)

    assert result["summary"]["PASS"] == 2
    assert result["summary"]["REGRESSION"] == 0


def test_validator_reads_ptech_connected_infrastructure():
    truth = [{
        "record_type": "topology", "stable_key": "i|topology|P",
        "source_handle": "P", "review_status": "VERIFIED",
        "expected_connection": "INFRA-1", "forbidden_connection": None,
        "connection_status": None, "topology_evidence": None,
    }]
    features = {"PTECH": [
        _feature(
            "P", "PTECH", None, "4104011",
            CONNECTED_INFRASTRUCTURE="INFRA-1",
        )[1]
    ]}

    result = validate_locked_records(truth, features)

    assert result["summary"]["PASS"] == 1
    assert result["summary"]["REGRESSION"] == 0


def test_same_source_handle_may_back_distinct_verified_zone_layers():
    truth = [
        {
            "record_type": "object", "stable_key": "i|object|ZPM|Z",
            "source_handle": "Z", "expected_layer": "ZPM",
            "expected_standard_code": "4304011", "expected_code": None,
        },
        {
            "record_type": "object", "stable_key": "i|object|ZNRO|Z",
            "source_handle": "Z", "expected_layer": "ZNRO",
            "expected_standard_code": "4305011", "expected_code": None,
        },
    ]
    features = {
        "ZPM": [_feature("Z", "ZPM", None, "4304011")[1]],
        "ZNRO": [_feature("Z", "ZNRO", None, "4305011")[1]],
    }

    result = validate_locked_records(truth, features)

    assert result["summary"]["PASS"] == 2
    assert result["summary"]["DATA_ERROR"] == 0


def test_validator_rejects_duplicate_truth_keys():
    truth = [
        {"record_type": "object", "stable_key": "same", "source_handle": "A", "expected_layer": "BOITE"},
        {"record_type": "object", "stable_key": "same", "source_handle": "B", "expected_layer": "BOITE"},
    ]

    result = validate_locked_records(truth, {})

    assert result["summary"]["DATA_ERROR"] == 1
