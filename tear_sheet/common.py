"""Shared validation and presentation. Decimal strings carry the displayed precision."""
import re
from decimal import Decimal
from fractions import Fraction
from math import isfinite

MAX_BYTES = 512 * 1024
SCHEMA = "kpb-fictional-tear-sheet/4"


class Invalid(ValueError):
    """Input is outside the supported contract."""


def require(condition, message):
    if not condition:
        raise Invalid(message)


def fields(obj, required, optional="", place="input"):
    require(type(obj) is dict, f"{place} must be an object.")
    missing = set(required.split()) - obj.keys()
    require(not missing, f"{place} needs {', '.join(sorted(missing))}.")
    require(all(type(k) is str and k.isascii() for k in obj), f"Invalid key in {place}.")
    unknown = obj.keys() - set((required + " " + optional).split())
    require(not unknown, f"Unsupported field in {place}. Check the example format.")


def array(data, name, maximum):
    rows = data[name]
    require(type(rows) is list and len(rows) <= maximum,
            f"{name} must be a list with at most {maximum} entries.")
    return rows


def decimal(value, name, digits=2):
    require(type(value) is str and re.fullmatch(
        rf"-?(?:0|[1-9][0-9]{{0,11}})(?:\.[0-9]{{1,{digits}}})?", value),
        f"{name} needs a quoted decimal with up to {digits} places and 12 integer digits.")
    return Fraction(value)


def fixed(value, digits=2):
    if isinstance(value, Fraction):
        value = Decimal(value.numerator) / Decimal(value.denominator)
    if isinstance(value, float):
        require(isfinite(value), "Values outside numerical limits. Check the scale.")
    result = format(value, f".{digits}f")
    if not Decimal(result):
        if value:
            return format(value, ".8E")
        return result.lstrip("-")
    return result


def exact(value):
    return f"{value.numerator}/{value.denominator}"


class Metrics(dict):
    def add(self, key, label, value, unit, basis, *, group="Ledger", digits=2,
            status="computed", reason="", fraction=False):
        assert key not in self
        assert (value is None) == bool(reason)
        if value is None:
            assert status in ("blocked", "inapplicable")
            display = None
        elif type(value) is str:
            display = value
        else:
            display = fixed(value, digits)
        self[key] = {"label": label, "value": display, "unit": unit, "basis": basis,
                     "group": group, "status": status, "reason": reason}
        if fraction and value is not None:
            self[key]["exact"] = exact(Fraction(value))

    def hold(self, key, label, reason, unit="ratio", basis="", *, group="Evidence needed",
             status="blocked"):
        self.add(key, label, None, unit, basis, reason=reason, group=group, status=status)
