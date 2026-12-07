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

"""JSONC comments are stripped outside strings only.

The vendored stripper deletes `//` anywhere, so `"api_base": "http://host/v1"` became
`"api_base": "http:` and the file stopped parsing — which is why a local model base URL could not be
written into artemis.jsonc at all.
"""

from __future__ import annotations

import io
import json

import pytest

from artemis.config.jsonc import load_jsonc, strip_json_comments


def test_a_url_survives():
    text = '{"api_base": "http://127.0.0.1:8082/v1"}'

    assert json.loads(strip_json_comments(text))["api_base"] == "http://127.0.0.1:8082/v1"


def test_a_block_comment_inside_a_string_survives():
    text = '{"note": "keep /* this */ text"}'

    assert json.loads(strip_json_comments(text))["note"] == "keep /* this */ text"


def test_real_comments_are_removed():
    text = """{
      // line comment
      "model": "qwen", /* trailing */
      "n": 1 // after a value
    }"""

    parsed = json.loads(strip_json_comments(text))

    assert parsed == {"model": "qwen", "n": 1}


def test_an_escaped_quote_does_not_end_the_string():
    text = '{"q": "he said \\"// not a comment\\"", "n": 2}'

    parsed = json.loads(strip_json_comments(text))

    assert parsed == {"q": 'he said "// not a comment"', "n": 2}


def test_load_jsonc_reads_a_file_object():
    handle = io.StringIO('{"a": "http://x/v1", // c\n "b": 1}')

    assert load_jsonc(handle) == {"a": "http://x/v1", "b": 1}


def test_a_real_config_with_a_base_url_parses():
    handle = io.StringIO(
        """{
      "default": {
        "provider": "openai",
        "model": "Qwen4-35B-A3B-oQ4e-mtp",
        "api_base": "http://127.0.0.1:8082/v1", // local server
        "api_key": "local"
      }
    }"""
    )

    assert load_jsonc(handle)["default"]["api_base"] == "http://127.0.0.1:8082/v1"
