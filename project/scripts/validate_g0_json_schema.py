"""Optional independent JSON Schema validation (requires jsonschema >= 4)."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1] / "cad2gis" / "commands"


def main():
    schemas = {}
    for path in (ROOT / "schemas").glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        schemas[path.name.split(".")[0]] = Draft202012Validator(schema, format_checker=FormatChecker())
    for path in (ROOT / "fixtures").glob("*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        if "package" in record:
            schemas["EngineeringPackage"].validate(record["package"])
    goldens = json.loads((ROOT / "fixtures" / "command_goldens.json").read_text(encoding="utf-8"))
    catalog = json.loads((ROOT / "schemas" / "catalog.json").read_text(encoding="utf-8"))
    catalog = {d["command_id"]: d for d in catalog["commands"]}
    for example in goldens["examples"]:
        schemas["CommandRequest"].validate(example["request"])
        schemas["CommandResult"].validate(example["result"])
        descriptor = catalog[example["request"]["command_id"]]
        Draft202012Validator(descriptor["parameters_schema"]).validate(example["request"]["parameters"])
        Draft202012Validator(descriptor["result_data_schema"]).validate(example["result"]["data"])
    schemas["CommandExecution"].validate(goldens["execution"])
    schemas["CommandResult"].validate(goldens["execution_result"])
    Draft202012Validator(catalog["review.apply_decision"]["execution_data_schema"]).validate(goldens["execution_result"]["data"])
    invalid = json.loads((ROOT / "fixtures" / "invalid_examples.json").read_text(encoding="utf-8"))
    for case in invalid["cases"]:
        if schemas[case["model"]].is_valid(case["record"]):
            raise ValueError(f"JSON Schema accepted invalid example: {case['case_id']}")
    print(f"JSON Schema PASS: {len(schemas)} schemas, 25 command examples, {len(invalid['cases'])} invalid examples")


if __name__ == "__main__":
    main()
