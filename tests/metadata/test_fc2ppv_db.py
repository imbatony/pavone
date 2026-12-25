"""
FC2PPV-DB (fc2ppv-db.com) 元数据提取器测试

使用模拟 HTML (tests/sites/fc2ppv_db.html)
测试 ID: 4778286

注意: 该站点真实环境受 Cloudflare + 年龄确认页保护，需浏览器抓取；
测试通过 mock ``_fetch_page`` 返回保存的页面 HTML 来验证解析逻辑。
"""

import io
import sys
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
import requests
from PIL import Image

from pavone.models import MovieMetadata
from pavone.plugins.metadata.fc2ppv_db_metadata import Fc2ppvDbMetadata


class TestFc2ppvDbMetadata:
    def setup_method(self):
        self.extractor = Fc2ppvDbMetadata()
        self.cover_patch = patch.object(self.extractor, "_fetch_preferred_cover", return_value=None)
        self.cover_patch.start()

    def teardown_method(self) -> None:
        self.cover_patch.stop()

    # ===================== can_extract =====================

    def test_can_extract_url(self):
        assert self.extractor.can_extract("https://fc2ppv-db.com/ja/videos/4778286")
        assert self.extractor.can_extract("https://www.fc2ppv-db.com/ja/videos/4778286")
        assert self.extractor.can_extract("https://fc2ppv-db.com/ja/videos/4778286?utm_source=test")

    def test_can_extract_movie_id(self):
        assert self.extractor.can_extract("4778286")
        assert self.extractor.can_extract("FC2-4778286")
        assert self.extractor.can_extract("FC2-PPV-4778286")

    def test_cannot_extract_invalid(self):
        # 同为 FC2 数据库但不同域名，不应由本插件按 URL 处理
        assert not self.extractor.can_extract("https://fc2ppvdb.com/articles/4778286")
        assert not self.extractor.can_extract("https://example.com/ja/videos/4778286")
        assert not self.extractor.can_extract("https://fc2ppv-db.com/ja")
        assert not self.extractor.can_extract("https://fc2ppv-db.com/ja/videos/not-a-number")
        assert not self.extractor.can_extract("abc")
        assert not self.extractor.can_extract("")

    # ===================== _resolve =====================

    def test_resolve_url(self):
        movie_id, url = self.extractor._resolve("https://fc2ppv-db.com/ja/videos/4778286")  # type: ignore[reportPrivateUsage]
        assert movie_id == "4778286"
        assert url == "https://fc2ppv-db.com/ja/videos/4778286"

    def test_resolve_url_with_query(self):
        movie_id, url = self.extractor._resolve("https://fc2ppv-db.com/ja/videos/4778286?utm_source=test")  # type: ignore[reportPrivateUsage]
        assert movie_id == "4778286"
        assert url == "https://fc2ppv-db.com/ja/videos/4778286"

    def test_resolve_code(self):
        movie_id, url = self.extractor._resolve("FC2-PPV-4778286")  # type: ignore[reportPrivateUsage]
        assert movie_id == "4778286"
        assert url == "https://fc2ppv-db.com/ja/videos/4778286"

    def test_fetch_page_allows_manual_cloudflare_verification(self):
        url = "https://fc2ppv-db.com/ja/videos/4778286"
        response = MagicMock()
        with patch(
            "pavone.plugins.metadata.fc2ppv_db_metadata.HttpUtils.fetch_with_browser",
            return_value=response,
        ) as fetch:
            assert self.extractor._fetch_page(url) is response  # type: ignore[reportPrivateUsage]

        assert fetch.call_args.kwargs["max_wait"] == 120
        assert fetch.call_args.kwargs["browser_load_mode"] == "normal"

    @pytest.mark.parametrize("after_challenge", [False, True])
    def test_browser_not_found_stops_waiting(self, tmp_path: Path, after_challenge: bool) -> None:
        missing_page = """
        <html><title>FC2PPV Database</title><main>
        <h1 class="text-4xl font-bold mb-2">404</h1>
        <h2>ページが見つかりません</h2>
        </main></html>
        """
        pages = [missing_page]
        if after_challenge:
            pages.insert(0, "<html><title>Just a moment...</title>challenges.cloudflare.com</html>")
        browser = MagicMock()
        tab = browser.latest_tab
        type(tab).html = PropertyMock(side_effect=pages)
        drission_page = MagicMock()
        drission_page.Chromium.return_value = browser
        url = "https://fc2ppv-db.com/ja/videos/5015036"
        with (
            patch.dict(sys.modules, {"DrissionPage": drission_page}),
            patch.object(self.extractor, "_browser_user_data_path", return_value=tmp_path),
            patch("pavone.utils.http_utils.time.sleep") as sleep,
        ):
            assert self.extractor.extract_metadata(url) is None

        assert sleep.call_count == int(after_challenge)
        tab.get.assert_called_once_with(url)
        assert tab.set.cookies.call_count == 1
        browser.quit.assert_called_once()
        diagnostic = self.extractor.get_last_diagnostic()
        assert diagnostic["stage"] == "fetch"
        assert diagnostic["http_status"] == 404
        assert diagnostic["exception_type"] == "HTTPError"

    @pytest.mark.parametrize(
        "html",
        [
            "<main><h1>FC2-PPV-4041234 Test</h1></main>",
            '<main><h1>FC2-PPV-5015036 Test</h1></main><script>{"status":404}</script>',
            '<main><h1>年齢確認</h1><a href="/ja/videos/5015036">続ける</a></main>',
        ],
    )
    def test_does_not_confuse_movie_or_age_page_with_not_found(self, html: str) -> None:
        assert not self.extractor._is_not_found_page(html)

    # ===================== extract_metadata =====================

    def _mock_html_response(self):
        with open("tests/sites/fc2ppv_db.html", "r", encoding="utf-8") as f:
            html = f.read()
        mock = MagicMock()
        mock.status_code = 200
        mock.content = html.encode("utf-8")
        mock.text = html
        mock.raise_for_status = MagicMock()
        return mock

    def test_extract_metadata_with_mock(self):
        resp = self._mock_html_response()
        url = "https://fc2ppv-db.com/ja/videos/4778286"
        with patch.object(self.extractor, "_fetch_page", return_value=resp):
            metadata = self.extractor.extract_metadata(url)

        assert isinstance(metadata, MovieMetadata)
        assert "FC2-4778286" in metadata.code
        # 标题来自 RSC 主对象的 title 字段（本就不含番号前缀）
        assert metadata.original_title is not None and "FC2-PPV-4778286" not in metadata.original_title
        assert metadata.studio == "ぱすも"
        assert metadata.premiered == "2025-10-13"
        assert metadata.year == 2025
        # duration 3098 秒 -> 52 分（四舍五入）
        assert metadata.runtime == 52
        assert metadata.actors is not None and "ゆい" in metadata.actors
        assert metadata.cover is not None and metadata.cover.endswith("4778286.webp")
        assert metadata.backdrops is not None and len(metadata.backdrops) == 8
        # 缩略图取背景图第一张，与封面区分
        assert metadata.thumbnail == metadata.backdrops[0]
        assert metadata.thumbnail != metadata.cover
        # 标签来自 RSC payload 的 productTags
        assert metadata.tags is not None
        assert "中出し" in metadata.tags
        assert "無修正" in metadata.tags
        assert len(metadata.tags) == 5
        # 简介来自 RSC 主对象的 description 字段
        assert metadata.plot is not None
        assert "素人" in metadata.plot
        # 本番号无评分（ratingCount=0），rating 应为 None
        assert metadata.rating is None
        assert metadata.official_rating == "JP-18+"

    def test_extract_metadata_invalid(self):
        assert self.extractor.extract_metadata("https://example.com/") is None

    def test_prefers_ppvdatabank_cover_without_replacing_other_metadata(self) -> None:
        response = self._mock_html_response()
        url = "https://fc2ppv-db.com/ja/videos/4778286"
        with patch.object(self.extractor, "_fetch_page", return_value=response):
            original = self.extractor.extract_metadata(url)
            cover_url = "https://ppvdatabank.com/article/4778286/img/thumb.webp"
            with patch.object(self.extractor, "_fetch_preferred_cover", return_value=cover_url) as preferred:
                metadata = self.extractor.extract_metadata(url)

        assert isinstance(original, MovieMetadata)
        assert isinstance(metadata, MovieMetadata)
        preferred.assert_called_once_with("4778286")
        assert metadata.cover == metadata.poster == cover_url
        assert metadata.thumbnail == original.thumbnail
        assert metadata.backdrops == original.backdrops
        assert metadata.model_dump(exclude={"cover", "poster"}) == original.model_dump(exclude={"cover", "poster"})

    def test_extract_metadata_resolves_rsc_reference(self):
        """description 为 RSC 引用（``$<id>`` 指向 ``T<len>,`` 文本块）时应解引用为真实文本。"""
        with open("tests/sites/fc2ppv_db_ref.html", "r", encoding="utf-8") as f:
            html = f.read()
        resp = MagicMock()
        resp.status_code = 200
        resp.content = html.encode("utf-8")
        resp.text = html
        resp.raise_for_status = MagicMock()

        url = "https://fc2ppv-db.com/ja/videos/4679178"
        with patch.object(self.extractor, "_fetch_page", return_value=resp):
            metadata = self.extractor.extract_metadata(url)

        assert isinstance(metadata, MovieMetadata)
        assert metadata.plot is not None
        # 不再是未解析的引用标记
        assert not metadata.plot.startswith("$")
        # 解引用后是较长的真实简介
        assert len(metadata.plot) > 500

    def test_extract_metadata_null_fc2url(self):
        """部分影片 FC2 原始页已下架（``fc2Url`` 为 null），仍应能用 id+title 锚点解析。"""
        with open("tests/sites/fc2ppv_db_sparse.html", "r", encoding="utf-8") as f:
            html = f.read()
        resp = MagicMock()
        resp.status_code = 200
        resp.content = html.encode("utf-8")
        resp.text = html
        resp.raise_for_status = MagicMock()

        url = "https://fc2ppv-db.com/ja/videos/3061625"
        with patch.object(self.extractor, "_fetch_page", return_value=resp):
            metadata = self.extractor.extract_metadata(url)

        assert isinstance(metadata, MovieMetadata)
        assert "FC2-3061625" in metadata.code
        assert metadata.original_title  # 标题非空
        assert metadata.cover is not None and metadata.cover.endswith("3061625.webp")
        assert metadata.actors is not None and len(metadata.actors) >= 1


@pytest.mark.parametrize("failure", [None, "not_found", "timeout", "html", "corrupt_image"])
def test_preferred_cover_is_verified_and_failures_keep_original(failure: str | None) -> None:
    extractor = Fc2ppvDbMetadata()
    response = requests.Response()
    response.status_code = 200
    response.url = "https://ppvdatabank.com/article/4778286/img/thumb.webp"
    with io.BytesIO() as data:
        with Image.new("RGB", (4, 4), "white") as image:
            image.save(data, format="WEBP")
        response._content = data.getvalue()
    error = None
    if failure == "not_found":
        response.status_code = 404
        error = requests.HTTPError("404", response=response)
    elif failure == "timeout":
        error = requests.Timeout("timeout")
    elif failure == "html":
        response._content = b"<html>not an image</html>"
    elif failure == "corrupt_image":
        response._content = response.content[:16]
    page = requests.Response()
    page.status_code = 200
    page.encoding = "utf-8"
    page._content = (Path("tests") / "sites" / "fc2ppv_db.html").read_bytes()
    with (
        patch.object(extractor, "_fetch_page", return_value=page),
        patch.object(extractor, "fetch", return_value=response, side_effect=error) as fetch,
    ):
        metadata = extractor.extract_metadata("FC2-4778286")

    fetch.assert_called_once_with(response.url, timeout=10, max_retry=1)
    assert isinstance(metadata, MovieMetadata)
    original_cover = "https://d39jz7pbpqkw9s.cloudfront.net/thumbnails/47/4778286.webp"
    assert metadata.cover == metadata.poster == (response.url if failure is None else original_cover)
    assert metadata.code == "FC2-4778286"
    assert metadata.studio == "ぱすも"
    assert extractor.get_last_diagnostic()["stage"] == "complete"
