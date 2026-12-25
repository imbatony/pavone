"""M3U8 播放列表认证参数继承测试。"""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from pavone.config.configs import Config
from pavone.core.downloader.m3u8_downloader import M3U8Downloader
from pavone.core.exceptions import DownloadError


def _downloader(tmp_path) -> M3U8Downloader:
    config = Config()
    config.download.output_dir = str(tmp_path)
    return M3U8Downloader(config)


def test_repeated_fmp4_segments_do_not_replace_output(tmp_path: Path) -> None:
    downloader = _downloader(tmp_path)
    output = tmp_path / "video.mp4"
    output.write_bytes(b"original")
    item = Mock()
    item.get_url.return_value = "https://example.org/index.m3u8"
    item.get_target_path.return_value = str(output)
    playlist = '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n1.m4s\n2.m4s\n3.m4s\n'
    init = tmp_path / "init.mp4"
    init.write_bytes(b"init")
    with (
        patch.object(downloader, "_download_m3u8_playlist", return_value=playlist),
        patch.object(downloader, "_download_init_segment", return_value=str(init)),
        patch.object(downloader, "_download_segment", side_effect=lambda url, headers, index: (index, b"same fragment")),
    ):
        assert not downloader.execute(item)
    assert output.read_bytes() == b"original"
    assert init.exists()


def test_absolute_segment_inherits_access_token(tmp_path) -> None:
    downloader = _downloader(tmp_path)
    playlist_url = "https://customers.iw01.xyz/api/v1/videos/1/manifest/index.m3u8?hb=abc&access_token=cdn%2Ftoken"
    content = """#EXTM3U
#EXT-X-MAP:URI="https://customers.iw01.xyz/fmp4/init.mp4?ro=0"
#EXTINF:9.0,
https://customers.iw01.xyz/fmp4/file-1.m4s?ro=0
https://other.example/file-2.m4s
"""

    urls = downloader._parse_m3u8_playlist(content, "https://customers.iw01.xyz/api/v1/videos/1/manifest/", playlist_url)

    assert urls[0] == "https://customers.iw01.xyz/fmp4/file-1.m4s?ro=0&access_token=cdn%2Ftoken"
    assert urls[1] == "https://other.example/file-2.m4s"
    assert downloader._init_segment_url == "https://customers.iw01.xyz/fmp4/init.mp4?ro=0&access_token=cdn%2Ftoken"


def test_relative_segment_inherits_access_token(tmp_path) -> None:
    downloader = _downloader(tmp_path)
    playlist_url = "https://cdn.example/v/pl.m3u8?access_token=abc"
    urls = downloader._parse_m3u8_playlist("#EXTM3U\nseg-1.ts\n", "https://cdn.example/v/", playlist_url)

    assert urls == ["https://cdn.example/v/seg-1.ts?access_token=abc"]


def test_playlist_without_token_is_unchanged(tmp_path) -> None:
    downloader = _downloader(tmp_path)
    urls = downloader._parse_m3u8_playlist(
        "#EXTM3U\nhttps://cdn.example/seg.ts\n",
        "https://cdn.example/",
        "https://cdn.example/pl.m3u8",
    )

    assert urls == ["https://cdn.example/seg.ts"]
    assert downloader._init_segment_url is None


def test_javrate_token_query_is_inherited(tmp_path) -> None:
    downloader = _downloader(tmp_path)
    playlist_url = "https://cdn.example/v/720p/video.m3u8?token=abc&expires=1&token_path=%2Fv%2F&vid=xyz"
    content = """#EXTM3U
#EXTINF:4.0,
video0.ts
https://other.example/video1.ts
"""

    urls = downloader._parse_m3u8_playlist(content, "https://cdn.example/v/720p/", playlist_url)

    assert urls[0] == "https://cdn.example/v/720p/video0.ts?token=abc&expires=1&token_path=%2Fv%2F&vid=xyz"
    assert urls[1] == "https://other.example/video1.ts"


def test_master_playlist_resolves_highest_variant(tmp_path, monkeypatch) -> None:
    downloader = _downloader(tmp_path)
    master = "https://cdn.example/v/playlist.m3u8?token=t&expires=1&token_path=%2Fv%2F&vid=abc"
    low = "https://cdn.example/v/480p/video.m3u8?token=t&expires=1&token_path=%2Fv%2F&vid=abc"
    high = "https://cdn.example/v/720p/video.m3u8?token=t&expires=1&token_path=%2Fv%2F&vid=abc"
    pages = {
        master: "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800\n480p/video.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=2000\n720p/video.m3u8\n",
        high: "#EXTM3U\n#EXTINF:4,\nvideo0.ts\n",
        low: "#EXTM3U\n#EXTINF:4,\nlow.ts\n",
    }

    def fake_download(url: str, headers: dict[str, str]) -> str:
        return pages[url]

    monkeypatch.setattr(downloader, "_download_m3u8_playlist", fake_download)
    resolved_url, content = downloader._resolve_media_playlist(master, {})
    segments = downloader._parse_m3u8_playlist(content, downloader._playlist_base_url(resolved_url), resolved_url)

    assert resolved_url == high
    assert low not in pages or resolved_url != low
    assert segments == ["https://cdn.example/v/720p/video0.ts?token=t&expires=1&token_path=%2Fv%2F&vid=abc"]


@pytest.mark.parametrize("content", ["<html>error</html>", "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nmaster.m3u8"])
def test_invalid_or_recursive_playlist_is_rejected(tmp_path: Path, content: str) -> None:
    downloader = _downloader(tmp_path)
    with patch.object(downloader, "_download_m3u8_playlist", return_value=content) as fetch:
        with pytest.raises(DownloadError):
            downloader._resolve_media_playlist("https://example.org/master.m3u8", {})
        fetch.assert_called_once()


def test_playlist_parameters_stay_on_same_origin(tmp_path: Path) -> None:
    downloader = _downloader(tmp_path)
    url = "https://example.org/master.m3u8?token=test"
    content = "#EXTM3U\nhttp://example.org/1.ts\n2.ts#part\n"
    assert downloader._parse_m3u8_playlist(content, "https://example.org/", url) == [
        "http://example.org/1.ts",
        "https://example.org/2.ts?token=test#part",
    ]


def test_existing_access_token_is_not_duplicated(tmp_path) -> None:
    downloader = _downloader(tmp_path)
    playlist_url = "https://cdn.example/pl.m3u8?access_token=abc"
    content = "#EXTM3U\nhttps://cdn.example/seg.ts?access_token=abc\n"

    urls = downloader._parse_m3u8_playlist(content, "https://cdn.example/", playlist_url)

    assert urls == ["https://cdn.example/seg.ts?access_token=abc"]
