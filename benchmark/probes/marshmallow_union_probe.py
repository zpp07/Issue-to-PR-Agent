"""Read-only diagnostic for the archived Optional Union candidate."""
import importlib.metadata
import inspect
import json
import sys
from dataclasses import field
from typing import Optional, Union

sys.path.insert(0, "/workspace")
import typeguard
from marshmallow_dataclass import class_schema, dataclass


@dataclass
class WithUnion:
    value: Optional[Union[int, str]] = field(default=7)


schema = class_schema(WithUnion)()
output = {"typeguard_version": importlib.metadata.version("typeguard"),
          "check_type_signature": str(inspect.signature(typeguard.check_type))}
try:
    typeguard.check_type("value", "hello", str)
    output["legacy_three_arg"] = "success"
except Exception as exc:
    output["legacy_three_arg"] = {"type": type(exc).__name__, "message": str(exc)}

for label, data in (("none", {"value": None}), ("missing", {}), ("string", {"value": "hello"})):
    try:
        value = schema.load(data)
        output[label] = {"status": "ok", "value": repr(value.value)}
    except Exception as exc:
        output[label] = {"status": "error", "type": type(exc).__name__, "message": str(exc)}

# A process-local intervention isolates the legacy three-argument call as a cause.
original_check_type = typeguard.check_type


def legacy_adapter(argument_name, value, expected_type):
    return original_check_type(value, expected_type)


typeguard.check_type = legacy_adapter
try:
    loaded = schema.load({"value": "hello"})
    output["string_with_legacy_adapter"] = {"status": "ok", "value": repr(loaded.value)}
except Exception as exc:
    output["string_with_legacy_adapter"] = {"status": "error", "type": type(exc).__name__, "message": str(exc)}
finally:
    typeguard.check_type = original_check_type

print("DIAGNOSTIC_RESULT=" + json.dumps(output))
