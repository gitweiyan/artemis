# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Reading JSONC the way a human writes it.

The vendored helper in ``third_party.mobile_use.utils.file`` deletes ``//`` wherever it appears, so a
base URL — ``"api_base": "http://127.0.0.1:8082/v1"`` — lost its scheme and the file stopped
parsing. That is why a local model endpoint could not be configured in ``artemis.jsonc`` at all.

This module keeps the comment syntax and respects strings, which is the whole point of JSONC.
"""

from __future__ import annotations

import json
import re
from typing import IO, Any

__all__ = ["load_jsonc", "strip_json_comments"]

#: A string literal, a line comment, or a block comment — in that precedence order, so a ``//``
#: inside a string is part of the string rather than the start of a comment.
_TOKEN = re.compile(
    r"//.*?$|/\*.*?\*/|\'(?:\\.|[^\\\'])*\'|\"(?:\\.|[^\\\"])*\"", re.DOTALL | re.MULTILINE
)


def _keep_or_drop(match: re.Match) -> str:
    text = match.group(0)
    return "" if text.startswith("/") else text


def strip_json_comments(text: str) -> str:
    """Remove ``//`` and ``/* */`` comments, leaving every string literal untouched."""

    return _TOKEN.sub(_keep_or_drop, text)


def load_jsonc(file: IO) -> Any:
    """Parse JSONC from an open file object."""

    return json.loads(strip_json_comments(file.read()))
