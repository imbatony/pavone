"""整理命令的元数据来源优先级与失败回退测试。"""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from click.testing import CliRunner

from pavone.cli.commands.organize import organize
from pavone.config.configs import Config
from pavone.manager.metadata_manager import MetadataManager
from pavone.manager.plugin_manager import PluginManager
from pavone.manager.search_manager import SearchManager
from pavone.models import MovieMetadata, SearchResult
from pavone.plugins.metadata.base import MetadataPlugin
from pavone.plugins.search.base import SearchPlugin


@pytest.mark.parametrize(
    "failure",
    ["none", "search_error", "empty_search", "empty_metadata", "metadata_error", "second_result", "wrong_code", "all_failed"],
)
def test_organize_searches_sources_in_priority_order(tmp_path: Path, config: Config, failure: str) -> None:
    source = tmp_path / "[FHD]TEST-123.mp4"
    source.write_bytes(b"video")
    output = tmp_path / "organized"
    config.organize.naming_pattern = "{code} - {title}"
    plugin_manager = PluginManager()
    search_plugins: list[Mock] = []
    metadata_plugins: list[Mock] = []

    for site, priority in [("high", 0), ("low", 90)]:
        search_result = SearchResult(
            site=site, keyword="TEST-123", code="TEST-123", title=site, description="", url=f"https://{site}.example/TEST-123"
        )
        metadata = MovieMetadata(site=site, identifier="TEST-123", code="TEST-123", title=site, url=search_result.url)
        search_plugin = Mock(spec=SearchPlugin, name=site)
        search_plugin.name = site
        search_plugin.priority = priority
        search_plugin.get_site_name.return_value = site
        search_plugin.search.return_value = [search_result]

        metadata_plugin = Mock(spec=MetadataPlugin, name=site)
        metadata_plugin.name = site
        metadata_plugin.priority = 90 - priority
        metadata_plugin.can_extract.side_effect = lambda identifier, site=site: identifier.startswith(
            f"https://{site}.example/"
        )
        metadata_plugin.extract_metadata.return_value = metadata
        search_plugins.append(search_plugin)
        metadata_plugins.append(metadata_plugin)

    high_search, low_search = search_plugins
    high_metadata, low_metadata = metadata_plugins
    if failure == "search_error":
        high_search.search.side_effect = RuntimeError("搜索失败")
    elif failure == "empty_search":
        high_search.search.return_value = []
    elif failure in ("empty_metadata", "all_failed"):
        high_metadata.extract_metadata.return_value = None
    elif failure == "metadata_error":
        high_metadata.extract_metadata.side_effect = RuntimeError("提取失败")
    elif failure == "wrong_code":
        high_metadata.extract_metadata.return_value.code = "TEST-1234"
    elif failure == "second_result":
        first_result = high_search.search.return_value[0]
        high_search.search.return_value = [
            SearchResult(
                site="high",
                keyword="TEST-123",
                code="TEST-123",
                title="high",
                description="",
                url="https://high.example/broken",
            ),
            first_result,
        ]
        high_metadata.extract_metadata.side_effect = [None, high_metadata.extract_metadata.return_value]
    if failure == "all_failed":
        low_metadata.extract_metadata.return_value = None

    # 故意按低优先级在前注册，并让元数据插件的优先级与搜索来源相反。
    plugin_manager.search_plugins = list(reversed(search_plugins))
    plugin_manager.metadata_plugins = metadata_plugins
    calls = Mock()
    for plugin in search_plugins:
        calls.attach_mock(plugin.search, f"search_{plugin.name}")
    for plugin in metadata_plugins:
        calls.attach_mock(plugin.extract_metadata, f"metadata_{plugin.name}")

    with (
        patch("pavone.cli.commands.organize.get_config", return_value=config),
        patch("pavone.cli.commands.organize.get_plugin_manager", return_value=plugin_manager),
        patch("pavone.cli.commands.organize.get_search_manager", return_value=SearchManager(plugin_manager)),
        patch("pavone.cli.commands.organize.get_metadata_manager", return_value=MetadataManager(plugin_manager)),
        patch("pavone.cli.commands.organize.create_exe_manager") as execution,
    ):
        result = CliRunner().invoke(
            organize, [str(source), "--output-dir", str(output), "--dry-run", "--no-nfo", "--no-cover"]
        )

    assert result.exit_code == 0, result.output
    assert high_search.search.call_args.args == ("TEST-123", 20)
    assert calls.mock_calls[0][0] == "search_high"
    for plugin in metadata_plugins:
        for call in plugin.extract_metadata.call_args_list:
            assert call.args[0].startswith(f"https://{plugin.name}.example/")
    if failure == "all_failed":
        assert "所有搜索结果均未能获取元数据" in result.output
        assert "跳过: 1" in result.output
    else:
        assert "成功: 1" in result.output
        if failure in ("none", "second_result"):
            low_search.search.assert_not_called()
            low_metadata.extract_metadata.assert_not_called()
            assert "TEST-123 - high.mp4" in result.output
        else:
            low_search.search.assert_called_once_with("TEST-123", 20)
            low_metadata.extract_metadata.assert_called_once_with("https://low.example/TEST-123")
            assert "TEST-123 - low.mp4" in result.output
            assert calls.mock_calls[-2][0] == "search_low"
            assert calls.mock_calls[-1][0] == "metadata_low"
    if failure == "second_result":
        assert high_metadata.extract_metadata.call_count == 2
    execution.return_value.execute_operation.assert_not_called()
    assert source.read_bytes() == b"video"
    assert not output.exists()


@pytest.mark.parametrize("first_result", ["success", "none", "error", "all_failed"])
def test_organize_tries_metadata_only_sources_before_search(tmp_path: Path, config: Config, first_result: str) -> None:
    source = tmp_path / "FC2-PPV-4821679.H265.mp4"
    source.write_bytes(b"video")
    output = tmp_path / "organized"
    plugin_manager = PluginManager()
    metadata = MovieMetadata(
        site="FC2", identifier="FC2-4821679", code="FC2-4821679", title="FC2", url="https://metadata.example/4821679"
    )
    high = Mock(spec=MetadataPlugin)
    high.name = "MetadataOnlyHigh"
    high.priority = 18
    high.can_extract.side_effect = lambda identifier: identifier == "FC2-4821679"
    high.extract_metadata.return_value = metadata
    low = Mock(spec=MetadataPlugin)
    low.name = "MetadataOnlyLow"
    low.priority = 22
    low.can_extract.side_effect = lambda identifier: identifier == "FC2-4821679"
    low.extract_metadata.return_value = metadata
    if first_result in ("none", "all_failed"):
        high.extract_metadata.return_value = None
    elif first_result == "error":
        high.extract_metadata.side_effect = RuntimeError("来源不可用")
    if first_result == "all_failed":
        low.extract_metadata.return_value = None
    search = Mock(spec=SearchPlugin)
    search.name = "SearchOnly"
    search.priority = 30
    search.search.return_value = []
    plugin_manager.metadata_plugins = [low, high]
    plugin_manager.search_plugins = [search]
    calls = Mock()
    calls.attach_mock(high.extract_metadata, "high")
    calls.attach_mock(low.extract_metadata, "low")
    calls.attach_mock(search.search, "search")

    with (
        patch("pavone.cli.commands.organize.get_config", return_value=config),
        patch("pavone.cli.commands.organize.get_plugin_manager", return_value=plugin_manager),
        patch("pavone.cli.commands.organize.get_search_manager", return_value=SearchManager(plugin_manager)),
        patch("pavone.cli.commands.organize.get_metadata_manager", return_value=MetadataManager(plugin_manager)),
        patch("pavone.cli.commands.organize.create_exe_manager") as execution,
    ):
        result = CliRunner().invoke(
            organize, [str(source), "--output-dir", str(output), "--dry-run", "--no-nfo", "--no-cover"]
        )

    assert result.exit_code == 0, result.output
    assert calls.mock_calls[0][0] == "high"
    high.extract_metadata.assert_called_once_with("FC2-4821679")
    if first_result == "success":
        low.extract_metadata.assert_not_called()
    else:
        low.extract_metadata.assert_called_once_with("FC2-4821679")
        assert calls.mock_calls[1][0] == "low"
    if first_result == "all_failed":
        search.search.assert_called_once_with("FC2-4821679", 20)
        assert calls.mock_calls[2][0] == "search"
        assert "跳过: 1" in result.output
    else:
        search.search.assert_not_called()
        assert "成功: 1" in result.output
        assert "FC2-4821679.mp4" in result.output
    execution.return_value.execute_operation.assert_not_called()
    assert source.read_bytes() == b"video"
    assert not output.exists()
