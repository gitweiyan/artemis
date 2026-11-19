"""The grounding evaluation dataset: what it extracts, and what its score means.

Built after the 2026-11-18 retrospective measured three locator mis-locations, one of
them on a perfectly concrete menu name. The dataset turns that into countable data.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from artemis.grounding.dataset import (
    build_dataset,
    classify_description,
    distance_px,
    load_samples,
    score_samples,
)

LOCATE = (
    "LocateAnything http://127.0.0.1:7861 'Chrome 标签栏空白处' -> [500, 44] in 5860 ms"
)


def _schema(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        create table sessions (session_id text primary key, initial_goal text, start_time real,
                               end_time real, status text, device_info text, video_filepath text, pid integer);
        create table steps (step_id text primary key, session_id text, step_number integer,
                            timestamp real, pre_image_name text, post_image_name text, summary text,
                            action_taken text, operator_raw_thinking text, operator_native_thinking text,
                            last_execution_result text, extra_metadata text);
        create table images (image_name text primary key, timestamp real, ocr_result text,
                             ui_tree text, extra_metadata text);
        create table traces (trace_id text primary key, session_id text, step_id text,
                             parent_trace_id text, type text, name text, timestamp real,
                             duration real, status text, payload text);
        """
    )


def _seed(db: Path, *, with_locator: bool = True) -> None:
    con = sqlite3.connect(db)
    _schema(con)
    con.execute(
        "insert into sessions values ('s1','goal',1.0,10.0,'completed',?,NULL,1)",
        (json.dumps({"mobile_platform": "macos"}),),
    )
    con.execute("insert into images values ('img1', 1.0, NULL, NULL, '{}')")
    con.execute(
        "insert into steps values ('st1','s1',1,1.0,'img1',NULL,NULL,NULL,NULL,NULL,NULL,'{}')"
    )
    action = {
        "action": {
            "action": "tap",
            "coordinates": [1281, 52],
            "coordinate_space": "pixel",
            "normalized_coordinates": [740, 48],
            "target_description": "Chrome 标签栏空白处",
        },
        "success": False,
        "result": {
            "incident": "no_effect",
            "metrics": {"target_x": 865, "target_y": 47, "crop_change": 0.0017},
        },
    }
    con.execute(
        "insert into traces values ('t1','s1','st1',NULL,'action','tap',5.0,1.0,'failed',?)",
        (json.dumps(action),),
    )
    if with_locator:
        con.execute(
            "insert into traces values ('t2','s1',NULL,NULL,'log','log',6.0,0.0,'success',?)",
            (json.dumps({"message": LOCATE}),),
        )
    con.commit()
    con.close()


def _db(tmp_path: Path, **kwargs) -> Path:
    db = tmp_path / "data_engine.db"
    (tmp_path / "images").mkdir()
    _seed(db, **kwargs)
    (tmp_path / "images" / "img1.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    return db


def test_a_region_description_is_recognised():
    assert classify_description("Chrome 标签栏空白处（双击放大窗口）") == "region"
    assert classify_description("the dimmed background area") == "region"
    assert classify_description("Chrome 菜单栏「显示」菜单") == "concrete"


def test_distance_is_measured_in_frame_pixels():
    assert distance_px((500, 500), (500, 500), (1730, 1080)) == 0.0
    assert distance_px((400, 500), (500, 500), (1730, 1080)) == 173.0


def test_one_action_becomes_one_sample_with_both_points(tmp_path):
    result = build_dataset(_db(tmp_path), out_dir=tmp_path / "out")

    assert result["added"] == 1
    sample = result["samples"][0]
    assert sample["llm_point"] == [740, 48]
    assert sample["locator_point"] == [500, 44]
    assert sample["dispatched_px"] == [865, 47]
    assert sample["substituted"] is True
    assert sample["image"].endswith("img1.jpg")
    assert sample["description_kind"] == "region"


def test_building_twice_adds_nothing(tmp_path):
    db = _db(tmp_path)
    out = tmp_path / "out"

    first = build_dataset(db, out_dir=out)
    second = build_dataset(db, out_dir=out)

    assert first["added"] == 1
    assert second["added"] == 0
    assert second["skipped"] == 1
    assert len(load_samples(out)) == 1


def test_a_run_without_a_locator_answer_is_kept_but_unscored(tmp_path):
    result = build_dataset(_db(tmp_path, with_locator=False), out_dir=tmp_path / "out")

    sample = result["samples"][0]
    assert sample["locator_point"] is None
    assert sample["distance_px"] is None
    assert result["without_locator"] == 1


def test_the_score_costs_override_distance_and_no_effect(tmp_path):
    samples = build_dataset(_db(tmp_path), out_dir=tmp_path / "out")["samples"]

    summary = score_samples(samples, max_shift_px=120)

    assert summary["with_locator"] == 1
    assert summary["override_rate"] == 1.0            # locator moved the point at all
    assert summary["large_shift_rate"] == 1.0         # 415 px > 120
    assert summary["failure_rate"] == 1.0             # the action failed
    assert summary["score"] == 0.0                    # 100 - 60 - 40
    assert summary["failures"][0]["locator_point"] == [500, 44]


def test_agreeing_points_keep_the_score_high():
    clean = {
        "session_id": "s",
        "locator_point": [740, 48],
        "llm_point": [740, 48],
        "distance_px": 0.0,
        "substituted": False,
        "success": True,
        "incident": None,
        "description_kind": "concrete",
    }

    summary = score_samples([clean] * 4)

    assert summary["override_rate"] == 0.0
    assert summary["large_shift_rate"] == 0.0
    assert summary["score"] == 100.0


@pytest.mark.parametrize("key", ["p50", "p90", "p99"])
def test_percentiles_are_reported(key):
    samples = [
        {"distance_px": value, "locator_point": [0, 0], "llm_point": [0, 0], "substituted": False}
        for value in (0.0, 10.0, 20.0, 30.0, 40.0)
    ]

    summary = score_samples(samples)

    assert summary["distance_px"][key] >= 0.0
