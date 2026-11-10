"""Portable JSON Schema form across supported Pydantic 2 releases."""


def portable_schema(value):
    if isinstance(value, list):
        return [portable_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: portable_schema(item) for key, item in value.items()}
    # Older Pydantic emits an allOf wrapper for a single reference with defaults.
    wrapped = result.get("allOf")
    if isinstance(wrapped, list) and len(wrapped) == 1 and set(wrapped[0]) == {"$ref"}:
        result["$ref"] = wrapped[0]["$ref"]
        del result["allOf"]
    if "const" in result and "type" not in result:
        constant = result["const"]
        if isinstance(constant, str):
            result["type"] = "string"
    return result
