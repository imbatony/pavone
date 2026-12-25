"""
AV01统一插件测试
整合了元数据提取和视频提取两个功能的测试
"""

from unittest.mock import Mock, patch

import pytest

from pavone.plugins.av01_plugin import (
    AV01Plugin,
    AV01VideoMetadata,
    GeoData,
)


class TestAV01Plugin:
    """AV01统一插件测试"""

    @pytest.fixture
    def plugin(self):
        """创建插件实例"""
        return AV01Plugin()

    # ==================== 基础功能测试 ====================

    def test_initialization(self, plugin):
        """测试初始化"""
        assert plugin.name == "AV01"
        assert plugin.version == "2.0.0"
        assert plugin.priority == 30
        assert "av01.media" in plugin.supported_domains
        assert "av01.tv" in plugin.supported_domains

    def test_initialize(self, plugin):
        """测试初始化方法"""
        assert plugin.initialize() is True

    # ==================== 元数据提取功能测试 ====================

    def test_can_extract_url(self, plugin):
        """测试是否能识别AV01 URL"""
        # 测试不同格式的URL
        assert plugin.can_extract("https://www.av01.tv/jp/video/184522/fc2-ppv-4799119")
        assert plugin.can_extract("https://av01.media/en/video/123456/some-title")
        assert plugin.can_extract("http://www.av01.media/video/123/test")

    def test_can_extract_code(self, plugin):
        """AV01.extract_metadata 不支持纯代码（必须用 URL），所以 can_extract 也对代码统一返回 False。"""
        assert not plugin.can_extract("FC2-PPV-4799119")
        assert not plugin.can_extract("SDMT-415")
        assert not plugin.can_extract("ABC-123")

    def test_cannot_extract_invalid(self, plugin):
        """测试无效的identifier"""
        # 不支持的URL
        assert not plugin.can_extract("https://missav.com/video/123")
        assert not plugin.can_extract("ftp://av01.tv/video/123")

        # 不支持的代码格式
        assert not plugin.can_extract("123456")  # 纯数字
        assert not plugin.can_extract("ABCDEF")  # 没有连字符

    # ==================== 视频提取功能测试 ====================

    def test_can_handle_valid_urls(self, plugin):
        """测试能处理的有效URL"""
        assert plugin.can_handle("https://www.av01.tv/jp/video/184522/fc2-ppv-4799119")
        assert plugin.can_handle("https://av01.media/en/video/123456/some-title")

    def test_can_handle_invalid_urls(self, plugin):
        """测试不能处理的无效URL"""
        assert not plugin.can_handle("https://missav.com/video/123")
        assert not plugin.can_handle("ftp://av01.tv/video/123")

    # ==================== 辅助方法测试 ====================

    def test_extract_video_id(self, plugin):
        """测试从URL提取视频ID"""
        url1 = "https://www.av01.media/jp/video/184522/fc2-ppv-4799119"
        assert plugin._extract_video_id(url1) == "184522"

        url2 = "https://av01.media/en/video/123456/some-title"
        assert plugin._extract_video_id(url2) == "123456"

        # 无效URL
        assert plugin._extract_video_id("https://av01.tv/invalid") is None

    def test_build_cover_url(self, plugin):
        """测试构建封面URL"""
        geo_data = GeoData(
            token="test_token",
            expires="1234567890",
            ip="127.0.0.1",
            asn=12345,
            isp="Test ISP",
            continent="AS",
            country="CN",
            ttl=3600,
            url="https://test.com",
        )

        video_id = "184522"
        cover_url = plugin._build_cover_url(video_id, geo_data)

        assert cover_url is not None
        assert "static.av01.tv" in cover_url
        assert video_id in cover_url
        assert "test_token" in cover_url

    # ==================== 数据类测试 ====================

    @pytest.mark.parametrize("status", ["COMPLETE", "COVER_ONLY"])
    def test_r2_cover(self, plugin: AV01Plugin, status: str) -> None:
        geo = GeoData("legacy", "123", "2001:db8::1", 1, "ISP", "AS", "JP", 600, "https://example.org")
        geo.r2_cover = True
        geo.token_v2 = "token/+"
        assert plugin._build_cover_url("217688", geo, status) == (
            "https://files.iw01.xyz/covers/217688/640.jpg?token_v2=token%2F%2B&expires=123&ip=2001%3Adb8%3A%3A1"
        )

    def test_geo_data_from_dict(self, plugin: AV01Plugin) -> None:
        """测试GeoData从字典创建"""
        data = {
            "token": "test_token",
            "expires": "1234567890",
            "ip": "127.0.0.1",
            "asn": 12345,
            "isp": "Test ISP",
            "continent": "AS",
            "country": "CN",
            "ttl": 3600,
            "url": "https://test.com",
            "comp": True,
            "token_v2": "test_token_v2",
            "dynamic_playlist": False,
            "r2_cover": True,
            "access_token": "static/token",
        }

        geo_data = GeoData.from_dict(data)
        assert geo_data.token == "test_token"
        assert geo_data.token_v2 == "test_token_v2"
        assert geo_data.ip == "127.0.0.1"
        assert geo_data.comp is True
        assert geo_data.r2_cover is True
        assert plugin._build_cover_url("217688", geo_data, "PREVIEW_ONLY") == (
            "https://static.av01.tv/media/videos/tmb/217688/1.jpg/format=webp/wlv=800?access_token=static%2Ftoken"
        )

    def test_geo_data_is_expired(self):
        """测试GeoData过期检查"""
        geo_data = GeoData(
            token="test_token",
            expires="1234567890",  # 已过期的时间戳
            ip="127.0.0.1",
            asn=12345,
            isp="Test ISP",
            continent="AS",
            country="CN",
            ttl=3600,
            url="https://test.com",
        )

        # 应该已经过期
        assert geo_data.is_expired() is True

    def test_av01_video_metadata_from_dict(self):
        """测试AV01VideoMetadata从字典创建"""
        data = {
            "id": 184522,
            "dvd_id": "FC2-PPV-4799119",
            "dmm_id": "test_dmm_id",
            "title": "Test Title",
            "description": "Test Description",
            "duration": 3600,
            "views": 12345,
            "uploaded_time": "2025-01-01T00:00:00Z",
            "published_time": "2025-01-01T00:00:00Z",
            "original_language": "ja",
            "cover": True,
            "maker": {"name": "Test Maker"},
            "director": {"name": "Test Director"},
            "actresses": [{"name": "Actress 1"}, {"name": "Actress 2"}],
            "tags": [{"name": "Tag 1"}, {"name": "Tag 2"}],
            "poster": "https://test.com/poster.jpg",
            "storage_base": "/20251128a/mida00387-lada",
            "r2_status": "COMPLETE",
        }

        metadata = AV01VideoMetadata.from_dict(data)
        assert metadata.id == 184522
        assert metadata.dvd_id == "FC2-PPV-4799119"
        assert metadata.maker == "Test Maker"
        assert metadata.director == "Test Director"
        assert metadata.storage_base == "/20251128a/mida00387-lada"
        assert metadata.r2_status == "COMPLETE"

    @pytest.mark.parametrize("dynamic, host", [(False, "www.av01.media"), (True, "customers.iw01.xyz")])
    def test_get_cdn_access_token(self, plugin: AV01Plugin, dynamic: bool, host: str) -> None:
        """测试新版CDN认证接口。"""
        response = Mock(status_code=200)
        response.json.return_value = {"access_token": "cdn.token"}
        geo_data = GeoData(
            token="legacy_token",
            dynamic_playlist=dynamic,
            token_v2="token/v2",
            expires="1234567890",
            ip="2001:db8::1",
            asn=12345,
            isp="Test ISP",
            continent="AS",
            country="CN",
            ttl=3600,
            url="https://test.com",
        )

        with patch.object(plugin, "fetch", return_value=response) as fetch:
            assert plugin._get_cdn_access_token("185873", geo_data) == "cdn.token"
        request_url = fetch.call_args.args[0]
        assert request_url.startswith(f"https://{host}/api/v1/videos/185873/cdn-access?")
        assert "token_v2=token%2Fv2" in request_url
        assert "ip=2001%3Adb8%3A%3A1" in request_url

    @pytest.mark.parametrize("dynamic", [False, True])
    def test_extract_playlist_routing(self, plugin: AV01Plugin, dynamic: bool) -> None:
        response = Mock(
            status_code=200,
            url="https://www.av01.media/api/v1/videos/217688/manifest/master.m3u8?hb=test",
            text="#EXTM3U\n#EXT-X-STREAM-INF:RESOLUTION=1280x720\nindex.m3u8?hb=test&ro=0\n",
        )
        with (
            patch.object(plugin, "_get_geo_data", return_value=Mock(dynamic_playlist=dynamic)),
            patch.object(plugin, "_get_video_metadata", return_value=Mock(storage_base=None)),
            patch.object(plugin, "_get_cdn_access_token", return_value="cdn/token") as authorize,
            patch.object(plugin, "fetch", return_value=response),
            patch.object(plugin, "_build_download_items") as build,
        ):
            plugin.extract("https://www.av01.media/jp/video/217688/mida-798-lada")

        streams = build.call_args.args[1]
        authorize.assert_called_once()
        if dynamic:
            expected = (
                "https://customers.iw01.xyz/api/v1/videos/217688/manifest/index.m3u8?hb=test&ro=0&access_token=cdn%2Ftoken"
            )
        else:
            expected = (
                "https://www.av01.media/api/v1/videos/217688/manifest/index.m3u8?hb=test&ro=0"
                "&access_token=cdn%2Ftoken&segment_path=hls"
            )
        assert list(streams.values()) == [expected]

    def test_get_video_manifest(self, plugin):
        """测试新版master manifest解析和认证参数注入。"""
        response = Mock(status_code=200)
        response.text = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=404085,RESOLUTION=640x360
index-v1.m3u8?hb=test
#EXT-X-STREAM-INF:BANDWIDTH=1390321,RESOLUTION=1280x720
index-v2.m3u8?hb=test
#EXT-X-STREAM-INF:BANDWIDTH=3121844,RESOLUTION=1920x1080
index-v3.m3u8?hb=test
"""
        plugin.fetch = Mock(return_value=response)
        metadata = Mock(spec=AV01VideoMetadata)
        metadata.storage_base = "/20251128a/mida00387-lada"

        streams = plugin._get_video_manifest("185873", metadata, "cdn/token", dynamic_playlist=True)

        assert len(streams) == 3
        assert all(url.startswith("https://customers.iw01.xyz/api/v1/videos/185873/manifest/") for url in streams.values())
        assert all(url.endswith("&access_token=cdn%2Ftoken") for url in streams.values())
        manifest_url = plugin.fetch.call_args.args[0]
        assert manifest_url.endswith("manifest/master.m3u8?hb=ba3e3e89489b19aa")

    def test_av01_video_metadata_get_actor_names(self):
        """测试提取演员名称"""
        metadata = AV01VideoMetadata(
            id=123,
            dvd_id="TEST-123",
            dmm_id="dmm123",
            title="Test",
            description="Test",
            duration=3600,
            views=100,
            uploaded_time="2025-01-01",
            published_time="2025-01-01",
            original_language="ja",
            cover=True,
            actresses=[{"name": "Actor 1"}, {"name": "Actor 2"}],
        )

        actors = metadata.get_actor_names()
        assert len(actors) == 2
        assert "Actor 1" in actors
        assert "Actor 2" in actors

    def test_av01_video_metadata_get_tag_names(self):
        """测试提取标签名称"""
        metadata = AV01VideoMetadata(
            id=123,
            dvd_id="TEST-123",
            dmm_id="dmm123",
            title="Test",
            description="Test",
            duration=3600,
            views=100,
            uploaded_time="2025-01-01",
            published_time="2025-01-01",
            original_language="ja",
            cover=True,
            tags=[{"name": "Tag 1"}, {"name": "Tag 2"}],
        )

        # 手动添加字符串标签来测试
        if metadata.tags:
            metadata.tags.append("String Tag")  # type: ignore

        tags = metadata.get_tag_names()
        assert len(tags) == 3
        assert "Tag 1" in tags
        assert "Tag 2" in tags
        assert "String Tag" in tags

    def test_av01_video_metadata_get_release_year(self):
        """测试提取发布年份"""
        metadata = AV01VideoMetadata(
            id=123,
            dvd_id="TEST-123",
            dmm_id="dmm123",
            title="Test",
            description="Test",
            duration=3600,
            views=100,
            uploaded_time="2025-01-01",
            published_time="2025-11-27T00:00:00Z",
            original_language="ja",
            cover=True,
        )

        assert metadata.get_release_year() == 2025

    def test_av01_video_metadata_get_runtime_minutes(self):
        """测试获取视频时长"""
        metadata = AV01VideoMetadata(
            id=123,
            dvd_id="TEST-123",
            dmm_id="dmm123",
            title="Test",
            description="Test",
            duration=3600,  # 3600秒 = 60分钟
            views=100,
            uploaded_time="2025-01-01",
            published_time="2025-01-01",
            original_language="ja",
            cover=True,
        )

        assert metadata.get_runtime_minutes() == 60


if __name__ == "__main__":
    # 设置测试运行时的日志级别
    import logging

    logging.getLogger().setLevel(logging.ERROR)

    pytest.main([__file__, "-v"])
