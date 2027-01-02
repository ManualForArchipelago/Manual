import pkgutil
import json
import re
import logging
from pathlib import Path
from typing import Any
from .Helpers import format_to_valid_identifier


def remove_root_from_path(path: str|Path) -> Path:
    """Removes the path to this apworld from the given path"""
    full_path = Path(path).resolve()
    root_path = Path(__file__).resolve().parent
    return full_path.relative_to(root_path)

def check_if_path_is_local(path: str|Path|None, base: str = "") -> None|Path:
    if path is None:
        return None
    if isinstance(path, str):
        path = path.strip().lower()

    path = Path(path)
    if path.as_posix().startswith(("http:/", "https:/", "ftp:/")):
        return None

    if not base:
        root = Path(__file__).resolve().parent
        data_dir = root / "data"
    else:
        root = Path(base).resolve()
        data_dir = root

    schema_path = (data_dir / path).resolve()

    if not schema_path.is_relative_to(root):
        return None

    return schema_path

def get_schema_path_from_json(data: dict[str, Any]| list[dict[str,Any]], current_dir: str = "" , fallback_name: str|None = None) -> Path|None:
    path: str|None = None
    if isinstance(data, dict):
        if (path := data.get("$schema")):
            if (schema_path := check_if_path_is_local(path, current_dir)) is not None:
                return schema_path
    if fallback_name:
        # Fallback, try and find file if you can
        if current_dir:
            root = Path(current_dir).resolve()
        else:
            root = Path(__file__).resolve().parent
            root = root / "schemas"
        fallback_path = root / f"Manual.{fallback_name.removeprefix('Manual.').removesuffix('.json').removesuffix('.schema')}.schema.json"
        return fallback_path
    return None


def get_schema_at_path(path: Path|str|None) -> dict[str, Any] | None:
    if path is None: return None

    fpath = remove_root_from_path(path)
    filedata: None|dict[str, Any] = None
    try:
        fdata = pkgutil.get_data(__name__, str(fpath))
        if fdata is not None:
            filedata = json.loads(fdata.decode())
    except:
        pass
    if filedata is not None:
        return filedata
    return None


known_schema: dict[str, dict[str, Any]|None] = {}
def get_schema(path:str|Path|None) -> dict[str, Any] | None:
    """Get a schema with all its $ref replaced with the actual data

    Returns:
        dict[str, Any]: Filled Schema
        | None: Referenced Schema is non-local or Empty
    """
    path = check_if_path_is_local(path)
    if path is None: return None

    valid_path = format_to_valid_identifier(str(remove_root_from_path(str(path))))

    if valid_path not in known_schema.keys():
        schema = get_schema_at_path(path)
        if schema is None: return None
        known_schema[valid_path] = schema # assigned here so we don't get infinite recursion if schema A -> B -> A
        schema = recursively_fill_schema(str(path), schema, base_schema=schema)
        known_schema[valid_path] = schema # also assigned here so a None result can be remembered
        if schema is None: return None
    return known_schema.get(valid_path, None)

def handle_ref(ref:str, current_path: str, current_schema:dict, base_schema:dict) -> tuple[str, Any] | None:
    """Analyze a $ref path and return its referenced data

    Args:
        ref (str): the $ref property value
        current_path (str): the current schema path
        current_schema (dict): the current schema

    Returns:
        tuple[str, Any]: schema file path, referenced data
        | None: Referenced Schema is non-local
    """
    reference = ref.split("#/", 1)
    return_path = current_path
    if len(reference) == 2:
        if reference[0] == "": #local
            current_schema = base_schema
        else: # other file
            if reference[0].startswith(("http://", "https://", "ftp://")):
                return None
            relative_path: Path = Path(current_path).parent / reference[0]
            result = get_schema(relative_path)
            if result is None: return None
            current_schema = result
        ref = reference[1]

    def recursively_handle_ref(subpath: str, subcurrent:dict) -> None | Any:
        current_path  = subpath.split("/", 1)
        check = subcurrent.get(current_path[0])
        if check is None: return None
        if len(current_path) > 1:
            return recursively_handle_ref(current_path[1], check)
        return check

    return return_path, recursively_handle_ref(ref, current_schema)

def recursively_fill_schema(current_path: str, current_schema:dict, base_schema: dict) -> dict[str, Any] | None:
    """Remove all $ref in a schema and replace them with the referenced data

    Args:
        current_path (str): the current schema path
        current_schema (dict): the current schema

    Raises:
        NotImplementedError: If the $ref point to a type we have not implemented support for.

    Returns:
        dict[str, Any]: Schema with all the $ref replaced
        | None: Referenced Schema is non-local
    """
    for name, value in dict(current_schema).items():
        if name not in current_schema.keys():
            continue # already removed probably by comment check
        elif name in ["$comment", "_comment"]:
            current_schema.pop("$comment", "")
            current_schema.pop("_comment", "")
            continue
        elif name == "$ref":
            ref_data = current_schema.pop("$ref")

            result = handle_ref(ref_data, current_path, current_schema, base_schema)
            if result is None: return None

            elif result[1] is None:
                raise ValueError(f"Invalid Schema, a $ref failed to find and load the corresponding data at '{ref_data}'")

            elif isinstance(result[1], dict):
                filled_schema = recursively_fill_schema(*result, base_schema=base_schema)
                if filled_schema is None: return None
                for name, value in filled_schema.items():
                    current_schema[name] = value

            else:
                raise NotImplementedError("We dont use non-dict $ref values but if you do please tell the devs about it on Discord")

        elif isinstance(value, dict):
            filled_schema = recursively_fill_schema(current_path, value, base_schema=base_schema)
            if filled_schema is None: return None

        elif isinstance(value, list):
            for val in value:
                if isinstance(val, dict):
                    filled_schema = recursively_fill_schema(current_path, val, base_schema)
                    if filled_schema is None: return None

    return current_schema


def pattern_msg(pattern:str) -> str:
    """Take a pattern and check if it can be converted to a known pattern name"""
    if pattern == "^[0-9]+$":
        return "Number with no decimal"
    return pattern

def validate_json(json_name:str, data: dict[str, Any]|list[dict[str, Any]], schema_path: str|None|Path = None) -> None | list[str]:
    """Attempt to validate a json file using its schema.
    return None if it can't get the schema file at all
    return a list of any error found otherwise
    """
    json_name = f"{json_name.removeprefix('Manual.').removesuffix('.json').removesuffix('.schema')}.json"
    schema_path = check_if_path_is_local(schema_path) # done here for the error below
    if schema_path is None:
        schema_path = get_schema_path_from_json(data=data, fallback_name=json_name)
    if schema_path is None: return None
    _schema_path = schema_path
    try:
        _main_schema = get_schema(schema_path)
        if _main_schema is None:
            logging.warning(f"Some or all of the requested schema(s) at {remove_root_from_path(str(_schema_path))} are non-local or invalid and thus validation of {json_name} is skipped")
            return None
        main_schema = _main_schema
    except Exception as ex:
        return [str(ex)]

    errors: list[str] = []
    type_conversion: dict[str, type|tuple[type,...]] = {
        "string": str,
        "array": list,
        "object": dict,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "null": type(None)
    }

    def validate_data(data: Any, schema: dict[str, Any], path:str="", return_error: bool = False) -> None|list[str]:
        def _return():
            if return_error: return current_errors
            errors.extend(current_errors)
            return None
        current_errors:list[str] = []
        def check_logic(_data: Any, _schema: dict[str, Any], _path: str, local_errors:list[str] = current_errors) -> bool:
            result = validate_data(_data, _schema, _path)
            if result:
                local_errors.append(result[0])
                return False
            else:
                return True
        # First we check the type
        expected_types_raw: str|list[str]|None = schema.get("type")
        expected_types: list[type] = []

        if expected_types_raw is not None:
            if isinstance(expected_types_raw, str):
                expected_types_raw = [expected_types_raw]

            for t in expected_types_raw:
                converted = type_conversion[t]
                if isinstance(converted, tuple):
                    expected_types.extend(list(converted))
                else:
                    expected_types.append(converted)

            if not isinstance(data, tuple(expected_types)):
                if len(expected_types) == 1:
                    type_name = expected_types[0].__name__
                    type_msg = f"an {type_name}" if type_name == "int" else f"a {type_name}"
                    current_errors.append(f'Value of {path}: "{data}" is not a valid type ({type(data).__name__}), it should be {type_msg}')
                else:
                    current_errors.append(f'Value of {path}: "{data}" is not a valid type ({type(data).__name__}), it should be any of the following: [{", ".join(t.__name__ for t in expected_types)}]')
                return _return()

        nl = "'\n'"

        # Second we check for Conditional logic aka Enum, anyOf and allOf
        # TODO If/Else/Then
        enum: list|None
        if enum := schema.get("enum"):
            if data not in enum:
                splitter = "', "
                current_errors.append(f'Value of {path}: "{data}" is not a valid. It should be any of the following: ["{splitter.join(str(i) for i in enum)}"]')
                return _return()

        if const := schema.get("const"):
            if data != const:
                current_errors.append(f'Value of {path}: "{data}" should be "{const}"')
                return _return()

        if (anyOfs := schema.get("anyOf")) is not None:
            anyOf_found = False
            anyOf_errors: list[str] = []
            _path = f"{path}['anyOf']"
            for logic in anyOfs:
                if check_logic(data, logic, _path, anyOf_errors):
                    anyOf_found = True
                    break
            if not anyOf_found:
                current_errors.append(
                    f"Error for {_path}. All of its potential schema Errored.\
                    \nHere's the list of errors each schema returned:\n'{nl.join(anyOf_errors)}'")

        if (allOfs := schema.get("allOf")) is not None:
            allOf_found = True
            allOf_errors: list[str] = []
            _path = f"{path}['allOf']"
            for logic in allOfs:
                if not check_logic(data, logic, _path, allOf_errors):
                    allOf_found = False
            if not allOf_found:
                current_errors.append(
                    f"Error for {_path} Some or All of its required schema Errored.\
                    \nHere's the list of errors each schema that failed returned:\n'{nl.join(allOf_errors)}'")

        # Third if it can be an object then validate it
        if isinstance(data, dict):
            # 3.A maxItems and minItems
            if (minimum := schema.get("minProperties")) is not None:
                if len(data) < minimum:
                    current_errors.append(f'Object at {path} has less Properties than expected. ({len(data)} < {minimum})')
            if (maximum := schema.get("maxProperties")) is not None:
                if len(data) > maximum:
                    current_errors.append(f'Object at {path} has more Properties than expected. ({len(data)} > {maximum})')

            # 3.B check its required properties
            required: list[str] = schema.get("required", [])
            missing = [p for p in required if p not in data.keys()]
            if missing:
                current_errors.append(f'Object at {path} is missing some required property: [{", ".join(missing)}]')

            # 3.C Check each property recursively
            patternProps: dict[str, dict[str, list[dict[str, Any]]]] | None = schema.get("patternProperties")
            properties: dict[str, dict[str, Any]] = schema.get("properties", {})
            name: str
            additionalProperties: bool = schema.get("additionalProperties", True)
            propertyNames = schema.get("propertyNames")
            for name, value in data.items():
                if name in ["$schema", "_comment"]:
                    continue
                if name.startswith("_"):
                    continue

                _path = path + f"['{name}']"

                if propertyNames is not None:
                    # 3.C.2 check that each property name fit
                    _propertyNames = dict(propertyNames)
                    _propertyNames["type"] = "string"
                    result = validate_data(name, _propertyNames, _path, True)
                    if result:
                        current_errors.extend(result)
                        continue

                if (subschema := properties.get(name)) is not None:
                    # 3.C.1 check each properties that are in the schema
                    validate_data(value, subschema, _path)
                elif patternProps:
                    # 3.C.2 if patternProperties are present check the property against those
                    all_pattern_valid = True
                    pattern_errors: list[str] = []
                    for pattern_str, logic in patternProps.items():
                        compiled = re.compile(pattern_str)
                        match = compiled.fullmatch(name)
                        if match is not None:
                            if not check_logic(value, logic, _path, pattern_errors):
                                all_pattern_valid = False

                    if not all_pattern_valid:
                        current_errors.append(
                            f"Property {_path} was not valid for all the patterns.\
                            \nHere's the list of errors each pattern that failed returned:\n'{nl.join(pattern_errors)}'")
                elif not additionalProperties:
                    current_errors.append(f"Property {_path} is not a known/valid Property in the Schema and 'additionalProperties' are disabled.\
                        \nYou might've made a typo.")

        # Fourth if it can be an array then validate it
        elif isinstance(data, list):
            # 4.A maxItems and minItems
            if (minimum := schema.get("minItems")) is not None:
                if len(data) < minimum:
                    current_errors.append(f"Array at {path} has less Elements than expected. ({len(data)} < {minimum})")
            if (maximum := schema.get("maxItems")) is not None:
                if len(data) > maximum:
                    current_errors.append(f"Array at {path} has more Elements than expected. ({len(data)} > {maximum})")

            # 4.B Are all Elements unique if requested
            if schema.get("uniqueItems", False):
                seen = []
                duplicated = set()

                for element in data:
                    if element in seen:
                        duplicated.add(element)
                        continue
                    seen.append(element)
                if duplicated:
                    current_errors.append(
                        f"Array at {path} has duplicated Elements while they are supposed to be unique. ['{nl.join(str(e) for e in duplicated)}']")

            # 4.C validate that each element of the array fit the items schema is provided
            items_schema: dict[str, Any] | None = schema.get("items")
            if items_schema is not None:
                for i, element in enumerate(data):
                    _path = path + f"[{i}]"
                    if isinstance(element, dict) and (_name := element.get("name", None)) is not None:
                        _path = path + f"['{_name}']"
                    validate_data(element, items_schema, _path)

            # 4.D check that the array contains at least 1 element as requested/if requested
            contains_schema: dict[str, Any] | None = schema.get("contains")
            if contains_schema is not None:
                found_one = False
                contains_errors = []
                for i, element in enumerate(data):
                    _path = path + f"[{i}]"
                    if isinstance(element, dict) and (_name := element.get("name", None)) is not None:
                        _path = path + f"['{_name}']"
                    result = validate_data(element, contains_schema, _path, True)
                    if result is None: continue
                    if not result:
                        found_one = True
                        break
                    else:
                        contains_errors.extend(result)
                if not found_one:
                    current_errors.append(
                        f"Array at {path} does not contains an element that fit the required format.\
                        \nHere's the list of error(s) each element returned:\n'{nl.join(contains_errors)}'")

        # Fifth if its a number test it
        elif isinstance(data, (float, int)) and not isinstance(data, bool):
            # 5.A maximum, exclusiveMaximum, minimum and exclusiveMinimum
            if (minimum := schema.get("minimum")) is not None:
                if not data >= minimum:
                    current_errors.append(f"Number at {path}: '{data}' is bigger than expected. ({data} must be >= '{minimum}')")
            if (minimum := schema.get("exclusiveMinimum")) is not None:
                if not data > minimum:
                    current_errors.append(f"Number at {path}: '{data}' is bigger than expected. ({data} must be > '{minimum}')")
            if (maximum := schema.get("maximum")) is not None:
                if not data <= maximum:
                    current_errors.append(f"Number at {path}: '{data}' is smaller than expected. ({data} must be <= '{maximum}')")
            if (maximum := schema.get("exclusiveMaximum")) is not None:
                if not data < maximum:
                    current_errors.append(f"Number at {path}: '{data}' is smaller than expected. ({data} must be < '{maximum}')")
            # 5.B check multipleOf
            if (multipleOf := schema.get("multipleOf")) is not None:
                if data % float(multipleOf) != 0:
                    current_errors.append(f"Number at {path}: '{data}' should be a multiple of '{multipleOf}'.")

        elif isinstance(data, str):
            # 6.A maximum, exclusiveMaximum, minimum and exclusiveMinimum
            if (minimum := schema.get("minLength")) is not None:
                if not len(data) >= minimum:
                    current_errors.append(f'String at {path}: "{data}" is bigger than expected. (Length must be >= \'{minimum}\')')
            if (maximum := schema.get("maxLength")) is not None:
                if not len(data) <= maximum:
                    current_errors.append(f'String at {path}: "{data}" is smaller than expected. (Length must be <= \'{maximum}\')')
            # 6.B validate against provided pattern
            if (pattern := schema.get("pattern")) is not None:
                compiled = re.compile(pattern)
                match = compiled.search(data)
                if match is None:
                    current_errors.append(f'String at {path}: "{data}" does not fit the partern requested ({pattern_msg(pattern)}).')
        return _return()

    validate_data(data, main_schema)

    return errors
