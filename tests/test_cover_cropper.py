from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from pavone.config.configs import Config
from pavone.core.cover_cropper import crop_right_cover
from pavone.manager.execution import ExecutionManager
from pavone.models import OperationItem
from pavone.utils.operation_item_builder import OperationItemBuilder
from pavone.utils.stringutils import StringUtils


@pytest.mark.parametrize("folder", ["/", "/tmp/downloads", "//server/share", "D:/", "D:/downloads"])
def test_download_folder_preserves_absolute_root(folder: str) -> None:
    assert StringUtils.normalize_folder_path(folder + "/") == folder


def test_download_landscape_then_crop_cover(tmp_path: Path) -> None:
    config = Config()
    config.download.output_dir = str(tmp_path)
    config.jellyfin.enabled = False
    manager = ExecutionManager(config, Mock())
    builder = OperationItemBuilder("example.org", "Test", "TEST-001")
    builder.set_landscape("https://example.org/jacket.png", crop_cover=True)
    stream = builder.add_stream("https://example.org/video.m3u8", "720p").build()[0]
    stream.set_custom_filename_prefix("custom")

    def download(item: OperationItem) -> bool:
        path = item.get_target_path()
        assert path
        jacket = Image.new("RGB", (952, 640), "red")
        jacket.paste("black", (450, 0, 502, 640))
        jacket.paste("white", (502, 0, 952, 640))
        jacket.save(path)
        return True

    with (
        patch.object(manager.m3u8_downloader, "execute", return_value=True),
        patch.object(manager.http_downloader, "execute", side_effect=download) as fetch,
    ):
        assert manager.execute_operation(stream, silent=True)
        fetch.assert_called_once()

    folder = tmp_path / "TEST-001"
    with Image.open(folder / "custom-landscape.png") as original:
        assert original.size == (952, 640)
        assert original.getpixel((476, 0)) == (0, 0, 0)
    with Image.open(folder / "custom.jpg") as cover:
        assert cover.size == (448, 640)
        assert cover.getpixel((0, 0)) == (255, 255, 255)


@pytest.mark.parametrize("width, height", [(476, 320), (1440, 1000), (1600, 1000), (1920, 1080)])
def test_crop_scales_with_jacket_dimensions(width: int, height: int) -> None:
    jacket = Image.new("RGB", (width, height), "black")
    jacket.paste("white", (round(width * 0.53), 0, width, height))
    jacket.paste("red", (width - 1, 0, width, height))
    cover = crop_right_cover(jacket)
    assert cover.height == height
    assert 0.65 <= cover.width / height <= 0.71
    assert cover.getpixel((0, 0)) == (255, 255, 255)
    assert cover.getpixel((cover.width - 1, height - 1)) == (255, 0, 0)


@pytest.mark.parametrize("size", [(400, 600), (500, 500), (640, 520)])
def test_single_cover_is_not_cropped(size: tuple[int, int]) -> None:
    image = Image.new("RGB", size, "green")
    assert crop_right_cover(image) == image


def test_explicit_cover_takes_precedence() -> None:
    builder = OperationItemBuilder("example.org", "Test", "TEST-002")
    builder.set_landscape("https://example.org/jacket.jpg", crop_cover=True).set_cover("https://example.org/front.jpg")
    stream = builder.add_stream("https://example.org/video.m3u8", "720p").build()[0]
    assert [child.get_url() for child in stream.get_children()] == [
        "https://example.org/front.jpg",
        "https://example.org/jacket.jpg",
    ]
    assert not any(child.has_children() for child in stream.get_children())
