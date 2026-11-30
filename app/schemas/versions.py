"""Query/path versions accept decimal positive integers, never floats or booleans."""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import BeforeValidator, Field


def _positive_integer(value: Any) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        # Guard conversion of arbitrarily long hostile input before int().
        if len(value) > 10:
            raise ValueError("版本号必须是有效的正整数")
        value = int(value)
    if type(value) is not int or not 0 < value <= 2147483647:
        raise ValueError("版本号必须是有效的正整数")
    return value


VersionNumber = Annotated[int, BeforeValidator(_positive_integer), Field(gt=0, le=2147483647)]
