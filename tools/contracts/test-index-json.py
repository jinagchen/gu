"""Parse the native numeric fixtures with Python's JSON decoder."""

import json
import subprocess
import sys


def main():
    completed = subprocess.run([sys.argv[1]], stdout=subprocess.PIPE, check=True, text=True)
    documents = completed.stdout.splitlines()
    if len(documents) != 2:
        raise AssertionError("Expected one JSON array per numeric locale")
    expected = [
        -(1 << 63), (1 << 64) - 1, 1.5, -125.0, 2.0, 0.0, -0.0, 0.1,
        1.0000000000000002, sys.float_info.max, -sys.float_info.max, sys.float_info.min, 5e-324,
    ]
    for document in documents:
        actual = json.loads(document)
        if type(actual) is not list or len(actual) != len(expected):
            raise AssertionError(f"Unexpected numeric fixture shape: {actual!r}")
        for value, wanted in zip(actual, expected):
            if type(value) is not type(wanted):
                raise AssertionError(f"Wrong numeric type for {value!r}, expected {wanted!r}")
            if isinstance(wanted, float):
                # The hexadecimal form also distinguishes +0.0 from -0.0.
                if value.hex() != wanted.hex():
                    raise AssertionError(f"{value!r} != {wanted!r}")
            elif value != wanted:
                raise AssertionError(f"{value!r} != {wanted!r}")


if __name__ == "__main__":
    main()
