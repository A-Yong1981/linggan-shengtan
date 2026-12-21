"""app/motion_export.py 的 pytest 用例：覆盖 build_motion_package 打出来的 zip 结构、
motion.json 内容可解析，以及 include_original 开关对原图/原视频是否打包的控制。

跑法：pytest tests/test_motion_export.py
"""
from __future__ import annotations

import io
import json
import zipfile

import pytest
from PIL import Image

from app.motion_export import build_motion_package, extract_prompt_placeholders


def _make_image(path, color=(200, 180, 90)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), color).save(path, "JPEG")


def _base_item(**overrides):
    item = {
        "id": "demo-item-001",
        "title": "水果店砂糖橘快剪新中式",
        "media_type": "image",
        "l1": "AI创作",
        "l2": "水果店",
        "l3": "新中式",
        "keywords": ["砂糖橘", "快剪", "新中式"],
        "creation_mode": "ai_recreate",
        "ai_model": "jimeng_image",
        "edit_tool": "",
        "prompt": "{{核心主体}}站在{{场景}}里，{{风格}}质感，暖色调，9:16 竖屏",
        "original_prompt": "一个女生站在水果摊前，国潮风格",
        "rel_path": "images/demo-item-001.jpg",
        "original_path": "images/demo-item-001_original.jpg",
        "frame_start": "",
        "frame_middle": "",
        "frame_end": "",
        "width": 0,
        "height": 0,
    }
    item.update(overrides)
    return item


def test_extract_prompt_placeholders_basic():
    names = extract_prompt_placeholders("{{核心主体}}在{{场景}}里，{STYLE}质感")
    assert names == ["核心主体", "场景", "STYLE"]


def test_extract_prompt_placeholders_dedup_and_empty():
    assert extract_prompt_placeholders("", None) == []
    assert extract_prompt_placeholders("{{A}} 和 {{A}} 重复") == ["A"]


def test_build_motion_package_image_item_is_valid_zip(tmp_path):
    library_dir = tmp_path / "library"
    _make_image(library_dir / "images" / "demo-item-001.jpg")

    item = _base_item()
    data = build_motion_package(item, library_dir)

    assert isinstance(data, bytes) and len(data) > 0
    buf = io.BytesIO(data)
    assert zipfile.is_zipfile(buf)

    with zipfile.ZipFile(buf) as zf:
        names = set(zf.namelist())
        for expected in (
            "motion.json", "README.md", "SKILL.md", "guide.json",
            "params.schema.json", "presets/demo.json", "asset-manifest.json",
            "motion.lock.json", "integrity.json", "licenses/LICENSE.txt", "assets/preview.jpg",
        ):
            assert expected in names, f"missing {expected} in {names}"
        # 未鉴权时不应该打包原图
        assert "assets/original.jpg" not in names

        motion_json = json.loads(zf.read("motion.json").decode("utf-8"))
        assert motion_json["format"] == "motiongit-template"
        assert motion_json["template"]["name"] == item["title"]
        assert motion_json["integrity"] == "integrity.json"
        assert "summary" in motion_json["ai"]
        assert motion_json["output"]["width"] and motion_json["output"]["height"]

        ext = motion_json["extensions"]["linggan-shengtan.com:source"]
        assert ext["source_item_id"] == item["id"]
        assert ext["prompt"] == item["prompt"]
        assert ext["original_prompt"] == item["original_prompt"]
        assert ext["l1"] == item["l1"]

        schema = json.loads(zf.read("params.schema.json").decode("utf-8"))
        assert schema["type"] == "object"
        # 提示词里有 {{核心主体}} / {{场景}} / {{风格}}，应该都被识别成参数
        assert set(schema["properties"].keys()) >= {"核心主体", "场景", "风格"}


def test_build_motion_package_include_original_requires_flag(tmp_path):
    library_dir = tmp_path / "library"
    _make_image(library_dir / "images" / "demo-item-001.jpg")
    _make_image(library_dir / "images" / "demo-item-001_original.jpg", color=(10, 10, 10))

    item = _base_item()

    data_no_auth = build_motion_package(item, library_dir, include_original=False)
    with zipfile.ZipFile(io.BytesIO(data_no_auth)) as zf:
        assert "assets/original.jpg" not in set(zf.namelist())

    data_with_auth = build_motion_package(item, library_dir, include_original=True)
    with zipfile.ZipFile(io.BytesIO(data_with_auth)) as zf:
        assert "assets/original.jpg" in set(zf.namelist())


def test_build_motion_package_video_item_uses_three_frames(tmp_path):
    library_dir = tmp_path / "library"
    _make_image(library_dir / "videos" / "demo-vid-001_start.jpg")
    _make_image(library_dir / "videos" / "demo-vid-001_middle.jpg")
    _make_image(library_dir / "videos" / "demo-vid-001_end.jpg")

    item = _base_item(
        id="demo-vid-001",
        media_type="video",
        creation_mode="video_edit",
        ai_model="",
        edit_tool="jianying",
        rel_path="",
        original_path="",
        frame_start="videos/demo-vid-001_start.jpg",
        frame_middle="videos/demo-vid-001_middle.jpg",
        frame_end="videos/demo-vid-001_end.jpg",
    )
    data = build_motion_package(item, library_dir)

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert "assets/frame_start.jpg" in names
        assert "assets/frame_middle.jpg" in names
        assert "assets/frame_end.jpg" in names
        assert "assets/preview.jpg" not in names

        motion_json = json.loads(zf.read("motion.json").decode("utf-8"))
        ext = motion_json["extensions"]["linggan-shengtan.com:source"]
        assert ext["edit_tool"] == "jianying"
        assert ext["media_type"] == "video"
        # 视频类素材没有 width/height 时，output 应该退回竖版默认值
        assert motion_json["output"]["width"] == 1080 and motion_json["output"]["height"] == 1920


def test_build_motion_package_missing_asset_raises_file_not_found(tmp_path):
    """素材记录指向的文件在库目录里一个都找不到时（比如库被手动清理过），应该抛
    FileNotFoundError，路由层据此返回 ERROR_CODES.md 里约定的 error_code=FILE_NOT_FOUND，
    而不是悄悄打出一个没有任何画面资源的空壳 zip。"""
    library_dir = tmp_path / "library"
    item = _base_item(rel_path="images/does-not-exist.jpg", original_path="")
    with pytest.raises(FileNotFoundError):
        build_motion_package(item, library_dir)


def test_build_motion_package_path_traversal_is_rejected(tmp_path):
    """rel_path 里如果写了路径穿越（../），不应该被打包进去——这里穿越之后库目录内就
    没有任何可打包的资源了，所以应该表现为 FileNotFoundError（和"文件真的不存在"一致），
    而不是把库目录外的文件偷偷打包进来。"""
    library_dir = tmp_path / "library"
    (library_dir).mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.jpg"
    _make_image(outside)

    item = _base_item(rel_path="../outside.jpg", original_path="")
    with pytest.raises(FileNotFoundError):
        build_motion_package(item, library_dir)
