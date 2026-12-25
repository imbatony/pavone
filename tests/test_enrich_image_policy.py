"""enrich 命令的图片策略 (ImagePolicy) 与 should_upload_image 单元测试"""

from pathlib import Path
from typing import Any, Dict
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from PIL import Image

from pavone.cli.commands.enrich_helper import (
    IMAGE_KIND_BACKDROP,
    IMAGE_KIND_PRIMARY,
    IMAGE_KIND_THUMB,
    ImageManager,
    ImagePolicy,
    should_upload_image,
)
from pavone.cli.commands.metadata import enrich
from pavone.config.configs import Config
from pavone.models import MovieMetadata
from pavone.models.jellyfin_item import ItemMetadata
from pavone.plugins.av01_plugin import AV01Plugin
from pavone.plugins.missav_plugin import MissAVPlugin


@pytest.mark.parametrize(
    "plugin_type, url",
    [(AV01Plugin, "https://www.av01.media/jp/video/217688/mida-798-lada"), (MissAVPlugin, "https://missav.ai/ja/test-123")],
)
@pytest.mark.parametrize(
    "options, expected",
    [
        (["--images", "all"], {"Primary": (448, 640), "Thumb": (952, 640)}),
        (["--cover", "all", "--thumb", "none"], {"Primary": (448, 640)}),
        (["--images", "missing-only"], {"Thumb": (952, 640)}),
        (["--images", "none"], {}),
    ],
)
def test_enrich_jacket_without_text_changes(
    tmp_path: Path,
    options: list[str],
    expected: dict[str, tuple[int, int]],
    plugin_type: type[AV01Plugin] | type[MissAVPlugin],
    url: str,
) -> None:
    config = Config()
    config.jellyfin.enabled = True
    config.jellyfin.server_url = "https://jellyfin.example"
    plugin = plugin_type()
    movie = MovieMetadata(
        identifier="test", site=plugin.site_name, code="TEST", title="Test", url=url, cover="https://example.org/a.jpg"
    )
    source = tmp_path / "landscape.jpg"
    Image.new("RGB", (952, 640)).save(source)
    uploaded: dict[str, tuple[int, int]] = {}

    def upload(item_id: str, path: str, kind: str) -> bool:
        assert item_id == "video-id"
        with Image.open(path) as image:
            uploaded[kind] = image.size
        return True

    module = "pavone.cli.commands.metadata"
    with (
        patch(f"{module}.get_config", return_value=config),
        patch(f"{module}.get_plugin_manager") as plugins,
        patch.object(plugin, "extract_metadata", return_value=movie),
        patch(f"{module}.JellyfinClientWrapper") as client,
        patch(f"{module}.MetadataComparison.display_comparison", return_value=(0, 0, 0)),
        patch(f"{module}.JellyfinMetadataUpdater.update_jellyfin_metadata") as update,
        patch.object(ImageManager, "download_image", return_value=source) as download,
        patch.object(ImageManager, "cleanup_temp_dir"),
    ):
        plugins.return_value.get_metadata_extractors.return_value = [plugin]
        client.return_value.get_item.return_value.metadata = {"ImageTags": {"Primary": "existing"}}
        client.return_value.upload_image.side_effect = upload
        result = CliRunner().invoke(enrich, [url, "video-id", "--yes", *options], standalone_mode=False)
        assert result.return_value == 0, result.output
        assert uploaded == expected
        assert download.call_count == int(bool(expected))
        client.return_value.download_remote_image.assert_not_called()
        update.assert_not_called()


def _make_item(
    has_primary: bool = False,
    has_thumb: bool = False,
    backdrop_count: int = 0,
) -> ItemMetadata:
    """构造一个 ItemMetadata 测试夹具，按需要标记是否已有各类图片"""
    image_tags: Dict[str, str] = {}
    if has_primary:
        image_tags["Primary"] = "tag-p"
    if has_thumb:
        image_tags["Thumb"] = "tag-t"
    data: Dict[str, Any] = {
        "ImageTags": image_tags,
        "BackdropImageTags": [f"bd-{i}" for i in range(backdrop_count)],
    }
    return ItemMetadata(data)


class TestShouldUploadImageNone:
    """policy=NONE 时所有类型都跳过"""

    @pytest.mark.parametrize("kind", [IMAGE_KIND_PRIMARY, IMAGE_KIND_THUMB, IMAGE_KIND_BACKDROP])
    def test_none_policy_skips_all(self, kind: str) -> None:
        item = _make_item(has_primary=False, has_thumb=False, backdrop_count=0)
        assert should_upload_image(kind, item, ImagePolicy.NONE) is False

    @pytest.mark.parametrize("kind", [IMAGE_KIND_PRIMARY, IMAGE_KIND_THUMB, IMAGE_KIND_BACKDROP])
    def test_none_policy_skips_even_when_missing(self, kind: str) -> None:
        item = _make_item(has_primary=True, has_thumb=True, backdrop_count=3)
        assert should_upload_image(kind, item, ImagePolicy.NONE) is False


class TestShouldUploadImageAll:
    """policy=ALL 时所有类型都下载，无视当前是否已存在"""

    @pytest.mark.parametrize("kind", [IMAGE_KIND_PRIMARY, IMAGE_KIND_THUMB, IMAGE_KIND_BACKDROP])
    def test_all_policy_when_missing(self, kind: str) -> None:
        item = _make_item()
        assert should_upload_image(kind, item, ImagePolicy.ALL) is True

    @pytest.mark.parametrize("kind", [IMAGE_KIND_PRIMARY, IMAGE_KIND_THUMB, IMAGE_KIND_BACKDROP])
    def test_all_policy_when_present(self, kind: str) -> None:
        item = _make_item(has_primary=True, has_thumb=True, backdrop_count=2)
        assert should_upload_image(kind, item, ImagePolicy.ALL) is True


class TestShouldUploadImageMissingOnly:
    """policy=MISSING_ONLY 时仅在对应类型缺失时下载"""

    def test_primary_missing(self) -> None:
        item = _make_item(has_primary=False)
        assert should_upload_image(IMAGE_KIND_PRIMARY, item, ImagePolicy.MISSING_ONLY) is True

    def test_primary_present(self) -> None:
        item = _make_item(has_primary=True)
        assert should_upload_image(IMAGE_KIND_PRIMARY, item, ImagePolicy.MISSING_ONLY) is False

    def test_thumb_missing(self) -> None:
        item = _make_item(has_thumb=False)
        assert should_upload_image(IMAGE_KIND_THUMB, item, ImagePolicy.MISSING_ONLY) is True

    def test_thumb_present(self) -> None:
        item = _make_item(has_thumb=True)
        assert should_upload_image(IMAGE_KIND_THUMB, item, ImagePolicy.MISSING_ONLY) is False

    def test_backdrop_missing(self) -> None:
        item = _make_item(backdrop_count=0)
        assert should_upload_image(IMAGE_KIND_BACKDROP, item, ImagePolicy.MISSING_ONLY) is True

    def test_backdrop_present(self) -> None:
        item = _make_item(backdrop_count=1)
        assert should_upload_image(IMAGE_KIND_BACKDROP, item, ImagePolicy.MISSING_ONLY) is False

    def test_independent_per_kind(self) -> None:
        # 仅有封面，缩略图 / 背景图缺失：只跳过封面
        item = _make_item(has_primary=True, has_thumb=False, backdrop_count=0)
        assert should_upload_image(IMAGE_KIND_PRIMARY, item, ImagePolicy.MISSING_ONLY) is False
        assert should_upload_image(IMAGE_KIND_THUMB, item, ImagePolicy.MISSING_ONLY) is True
        assert should_upload_image(IMAGE_KIND_BACKDROP, item, ImagePolicy.MISSING_ONLY) is True

    def test_unknown_kind_returns_false(self) -> None:
        # 未知图片类型在 MISSING_ONLY 策略下保守返回 False
        item = _make_item()
        assert should_upload_image("Logo", item, ImagePolicy.MISSING_ONLY) is False


class TestImagePolicyEnum:
    def test_enum_values(self) -> None:
        assert ImagePolicy.ASK.value == "ask"
        assert ImagePolicy.NONE.value == "none"
        assert ImagePolicy.MISSING_ONLY.value == "missing-only"
        assert ImagePolicy.ALL.value == "all"

    def test_enum_from_string(self) -> None:
        assert ImagePolicy("missing-only") == ImagePolicy.MISSING_ONLY
