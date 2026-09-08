"""Small subprocess API for drawing inspection and local model discovery."""
import argparse
import json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input")
    parser.add_argument("--models", action="store_true")
    parser.add_argument("--api-action", choices=("list", "test"))
    args = parser.parse_args()
    try:
        if args.api_action:
            import sys
            from cad2gis.api_models import list_models, test_model
            data = json.load(sys.stdin)
            result = ({"models": list_models(data.get("base_url"), data.get("api_key"))}
                      if args.api_action == "list" else test_model(data.get("model"), data.get("base_url"), data.get("api_key")))
        elif args.models:
            from cad2gis.local_models import model_status
            result = model_status()
        else:
            from cad2gis.intake import inspect_drawing
            result = inspect_drawing(args.input)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
