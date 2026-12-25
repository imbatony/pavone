"""
HEYZO 元数据提取器测试

使用真实 HTML (tests/sites/heyzo.html)
参考: metatube-sdk-go/provider/heyzo/heyzo_test.go
测试 ID: 3456
"""

from unittest.mock import ANY, MagicMock, patch

import pytest
import requests

from pavone.plugins.metadata.heyzo_metadata import HeyzoMetadata
from pavone.utils.http_utils import skip_retry_on_4xx


class TestHeyzoMetadata:
    def setup_method(self):
        self.extractor = HeyzoMetadata()

    def test_can_extract_url(self):
        assert self.extractor.can_extract("https://www.heyzo.com/moviepages/3456/index.html")

    def test_can_extract_movie_id(self):
        assert self.extractor.can_extract("3456")
        assert self.extractor.can_extract("HEYZO-3456")

    def test_cannot_extract_invalid(self):
        assert not self.extractor.can_extract("https://example.com/moviepages/3456/index.html")
        assert not self.extractor.can_extract("")
        assert not self.extractor.can_extract("12")

    def _mock_html_response(self):
        with open("tests/sites/heyzo.html", "r", encoding="utf-8") as f:
            html = f.read()
        mock = MagicMock()
        mock.status_code = 200
        mock.content = html.encode("utf-8")
        mock.text = html
        mock.raise_for_status = MagicMock()
        return mock

    def test_extract_metadata_with_mock(self):
        resp = self._mock_html_response()
        url = "https://www.heyzo.com/moviepages/3456/index.html"
        with patch.object(self.extractor, "fetch", return_value=resp):
            metadata = self.extractor.extract_metadata(url)

        assert metadata is not None
        assert "HEYZO-3456" in metadata.code
        assert "テスト動画" in metadata.title
        assert metadata.premiered == "2023-06-20"
        assert "テスト美咲" in metadata.actors
        assert metadata.studio == "HEYZO"
        assert metadata.runtime == 90
        assert metadata.rating == 4.5
        assert metadata.cover is not None
        assert metadata.official_rating == "JP-18+"

    def test_extract_genres(self):
        resp = self._mock_html_response()
        url = "https://www.heyzo.com/moviepages/3456/index.html"
        with patch.object(self.extractor, "fetch", return_value=resp):
            metadata = self.extractor.extract_metadata(url)

        assert metadata is not None
        assert metadata.tags is not None
        assert "美乳" in metadata.tags

    def test_extract_series(self):
        resp = self._mock_html_response()
        url = "https://www.heyzo.com/moviepages/3456/index.html"
        with patch.object(self.extractor, "fetch", return_value=resp):
            metadata = self.extractor.extract_metadata(url)

        assert metadata is not None
        assert metadata.serial == "テストシリーズ"

    @pytest.mark.parametrize(
        "identifier",
        [
            "2419",
            "HEYZO-2419",
            "heyzo_2419",
            "https://www.heyzo.com/moviepages/2419/index.html",
            "https://heyzo.com/moviepages/2419/index.html?lang=ja",
        ],
    )
    def test_extract_metadata_uses_current_url(self, identifier: str) -> None:
        resp = self._mock_html_response()
        with patch.object(self.extractor, "fetch", return_value=resp) as fetch:
            metadata = self.extractor.extract_metadata(identifier)

        fetch.assert_called_once_with(
            "https://www.heyzo.com/movie/2419", timeout=30, headers=ANY, should_retry=skip_retry_on_4xx
        )
        assert metadata is not None
        assert metadata.code == "HEYZO-2419"

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.heyzo.com/movie/2419",
            "https://www.heyzo.com/movie/2419/",
            "https://heyzo.com/movie/2419?lang=ja#details",
        ],
    )
    def test_extract_metadata_from_movie_url(self, url: str) -> None:
        resp = self._mock_html_response()
        assert self.extractor.can_extract(url)
        assert self.extractor._resolve(url) == ("2419", url)
        with patch.object(self.extractor, "fetch", return_value=resp) as fetch:
            metadata = self.extractor.extract_metadata(url)

        fetch.assert_called_once_with(url, timeout=30, headers=ANY, should_retry=skip_retry_on_4xx)
        assert metadata is not None
        assert metadata.code == "HEYZO-2419"
        assert "テスト動画" in metadata.title
        assert metadata.premiered == "2023-06-20"

    @pytest.mark.parametrize("path", ["/movie/241", "/movie/24190", "/movie/2419extra"])
    def test_resolve_invalid_movie_url(self, path: str) -> None:
        assert self.extractor._resolve(f"https://www.heyzo.com{path}") == (None, None)

    @pytest.mark.parametrize("with_heading", [True, False])
    def test_extract_current_page_with_html_accept_header(self, with_heading: bool) -> None:
        heading = "<h1>新版测试影片</h1>" if with_heading else ""
        html = f"""
        <html><head>
        <meta property="og:title" content="新版测试影片 | HEYZO">
        <meta property="og:description" content="新版测试简介">
        <meta property="og:image" content="/contents/3000/2419/images/player_thumbnail.jpg">
        </head><body><main>{heading}
        <div class="Movie_item__example"><span>出演</span><span>
        <a href="/listpages/actor_1080_1">测试演员</a></span></div>
        <div class="Movie_item__example"><span>配信日</span>2020年12月19日</div>
        <div class="Movie_item__example"><span>シリーズ</span><a href="/listpages/series_188_1">测试系列</a></div>
        <div class="Movie_item__example"><span>タグ</span><div><a href="/listpages/category_1_1">测试标签</a></div></div>
        <div class="Movie_item__example"><span>評価</span>
        <span class="Movie_ratingMeta__example">2.9<a href="#reviews">（コメント 10件）</a></span></div>
        </main></body></html>
        """
        response = requests.Response()
        response.url = "https://www.heyzo.com/movie/2419"
        response.encoding = "utf-8"

        def respond(url: str, **kwargs: object) -> requests.Response:
            headers = kwargs.get("headers")
            accepts_html = isinstance(headers, dict) and headers.get("Accept") == "text/html"
            response.status_code = 200 if accepts_html else 404
            response._content = html.encode("utf-8") if accepts_html else b"<h1>404 Not Found</h1>"
            return response

        with patch("pavone.utils.http_utils.requests.get", side_effect=respond) as get:
            metadata = self.extractor.extract_metadata(response.url)

        assert get.call_count == 1
        assert metadata is not None
        assert metadata.title == "HEYZO-2419 新版测试影片"
        assert metadata.code == "HEYZO-2419"
        assert metadata.plot == "新版测试简介"
        assert metadata.actors == ["测试演员"]
        assert metadata.premiered == "2020-12-19"
        assert metadata.serial == "测试系列"
        assert metadata.tags == ["测试标签"]
        assert metadata.rating == 2.9
        assert metadata.cover == "https://www.heyzo.com/contents/3000/2419/images/player_thumbnail.jpg"

    def test_http_404_is_not_retried(self) -> None:
        response = requests.Response()
        response.status_code = 404
        response.url = "https://www.heyzo.com/movie/9999"
        with patch("pavone.utils.http_utils.requests.get", return_value=response) as get:
            assert self.extractor.extract_metadata(response.url) is None
        assert get.call_count == 1
        assert self.extractor.get_last_diagnostic()["http_status"] == 404

    def test_current_page_without_movie_title_is_rejected(self) -> None:
        response = self._mock_html_response()
        response.text = '<html><meta property="og:title" content="HEYZO"><main></main></html>'
        with patch.object(self.extractor, "fetch", return_value=response):
            assert self.extractor.extract_metadata("https://www.heyzo.com/movie/2419") is None

    def test_extract_metadata_invalid_url(self):
        assert self.extractor.extract_metadata("https://example.com/") is None

    def test_extract_metadata_network_error(self):
        import requests

        with patch.object(self.extractor, "fetch", side_effect=requests.ConnectionError("timeout")):
            result = self.extractor.extract_metadata("https://www.heyzo.com/moviepages/3456/index.html")
        assert result is None
