"""Generated from main.tsp. Run npm run generate:contracts to update."""

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError
from easyeda_powertoys.eprj3 import decode

MAJOR = 1
SCHEMA = json.loads(Path(__file__).with_name("index-v1.json").read_bytes())
Draft202012Validator.check_schema(SCHEMA)
VALIDATOR = Draft202012Validator(SCHEMA)


def validate(text, *, major=MAJOR):
    if type(major) is not int or major != MAJOR:
        raise ValueError(f"Unsupported index contract v{major}")
    data = decode(text)
    try:
        VALIDATOR.validate(data)
    except ValidationError as error:
        raise ValueError(error.message) from error
    return data


def example():
    source = dict(path="a.epcb2", document="p", line=2, type="NET", id='["NET","N"]')
    pin = dict(source, line=3, type="PAD_NET", id='["PAD_NET","c","1","a"]')
    return dict(name="N", settings={"retLine": True}, source=source, copper=[],
                pins=[dict(ref="U1", pin="1", pad="a", source=pin)])


if __name__ == "__main__":
    validate(json.dumps(example()))
    for name in sys.argv[1:]:
        validate(Path(name).read_text(encoding="utf-8"))
        print("valid", Path(name).name)
