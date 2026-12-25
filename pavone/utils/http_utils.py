import socket
import time
from logging import Logger
from pathlib import Path
from typing import Callable, Dict, List, Literal, Optional, cast

import requests

from pavone.config.configs import DownloadConfig, ProxyConfig

# Cloudflare 挑战页（"Just a moment..." / Turnstile）的特征标记。
# 仅用于判断浏览器是否已通过 Cloudflare，与业务层的 reject_content 解耦。
_CLOUDFLARE_MARKERS = ["Just a moment", "challenges.cloudflare.com", "请稍候", "請稍候"]


def _find_available_local_port() -> int:
    """获取可供 Chromium 调试协议使用的本机端口。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def skip_retry_on_4xx(exc: requests.RequestException) -> bool:
    """should_retry 回调：遇到 4xx（客户端错误，例如 404 资源不存在）立即放弃，其他错误继续重试。"""
    status_code = getattr(getattr(exc, "response", None), "status_code", None)
    if status_code is not None and 400 <= status_code < 500:
        return False
    return True


class HttpUtils:
    @staticmethod
    def fetch(
        download_config: DownloadConfig,
        proxy_config: ProxyConfig,
        url: str,
        logger: Optional[Logger] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: int = 30,
        verify_ssl: bool = True,
        max_retry: Optional[int] = None,
        no_exceptions: bool = False,
        cookies: Optional[Dict[str, str]] = None,
        should_retry: Optional[Callable[[requests.RequestException], bool]] = None,
    ) -> requests.Response:
        """统一的网页获取方法，自动处理代理配置和SSL验证

        Args:
            url: 要获取的URL
            headers: 自定义HTTP头部，如果为None则使用默认浏览器头部
            timeout: 请求超时时间（秒）
            verify_ssl: 是否验证SSL证书，默认为True启用SSL验证
            max_retry: 最大重试次数，如果为None则使用配置中的值
            should_retry: 可选回调，接收 RequestException 返回 True 表示继续重试、False 表示立即放弃。
                          为 None 时保持原行为（任何异常都按 max_retry 重试）。
                          典型用法：传入 ``skip_retry_on_4xx`` 让元数据抓取在资源不存在时秒退。

        Returns:
            requests.Response: HTTP响应对象

        Raises:
            requests.RequestException: 网络请求失败时抛出
        """

        # 获取配置
        if max_retry is None:
            max_retry = download_config.retry_times
        retry_interval_ms = download_config.retry_interval

        # 禁用SSL警告（如果需要的话）
        if not verify_ssl:
            if logger:
                logger.warning("SSL 证书验证已禁用，存在安全风险")
            try:
                import urllib3
                from urllib3.exceptions import InsecureRequestWarning

                urllib3.disable_warnings(InsecureRequestWarning)
            except ImportError:
                # urllib3不可用时忽略警告禁用
                pass

        # 使用默认的浏览器头部
        if headers is None:
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            }

        # 获取代理配置
        proxies = HttpUtils.get_proxies(proxy_config)

        # 实现重试机制
        # retry_times 表示总尝试次数（包括首次尝试）
        last_exception = None
        last_response: Optional[requests.Response] = None
        for attempt in range(max_retry):
            try:
                # 发起请求
                response = requests.get(
                    url,
                    headers=headers,
                    proxies=proxies,
                    timeout=timeout,
                    verify=verify_ssl,  # SSL验证设置
                    cookies=cookies,
                )
                last_response = response
                response.raise_for_status()

                # 请求成功，记录日志（仅在重试后成功时）
                if attempt > 0 and logger:
                    logger.info(f"网页获取成功 {url} (第{attempt + 1}次尝试)")

                return response

            except requests.RequestException as e:
                last_exception = e

                # 用户传入的判定函数说"别重试了"——例如 4xx 短路
                if should_retry is not None and not should_retry(e):
                    if logger:
                        logger.info(f"网页获取失败 {url}: {e}，按 should_retry 放弃重试")
                    break

                if attempt < max_retry - 1:
                    # 不是最后一次尝试，记录警告并等待重试
                    retry_delay = retry_interval_ms / 1000.0  # 转换为秒
                    time.sleep(retry_delay)
                else:
                    # 最后一次尝试失败，记录错误
                    if logger:
                        if attempt == 0:
                            logger.error(f"网页获取失败 {url}: {e}")
                        else:
                            logger.error(f"网页获取失败 {url} (第{attempt + 1}次尝试): {e}")

        # 所有重试都失败了，抛出最后一个异常
        if no_exceptions:
            # 如果设置了不抛出异常，返回一个空响应对象
            return last_response or requests.Response()
        if last_exception is not None:
            raise last_exception
        raise requests.RequestException(f"获取网页失败 {url}")

    @staticmethod
    def get_proxies(proxy_config: ProxyConfig) -> Optional[Dict[str, str]]:
        """获取当前的代理配置

        Returns:
            代理配置字典，如果未启用代理则返回None
        """
        try:
            if not proxy_config.enabled:
                return None

            proxies: Dict[str, str] = {}
            if proxy_config.http_proxy:
                proxies["http"] = proxy_config.http_proxy
            if proxy_config.https_proxy:
                proxies["https"] = proxy_config.https_proxy

            return proxies if proxies else None
        except Exception:
            # 如果获取配置失败，返回None（不使用代理）
            return None

    @staticmethod
    def fetch_with_browser(
        url: str,
        proxy_config: Optional[ProxyConfig] = None,
        logger: Optional[Logger] = None,
        wait_for_content: Optional[List[str]] = None,
        reject_content: Optional[List[str]] = None,
        max_wait: int = 30,
        cookies: Optional[List[Dict[str, str]]] = None,
        pre_visit_url: Optional[str] = None,
        browser_user_data_path: Optional[str] = None,
        browser_load_mode: Optional[Literal["normal", "eager", "none"]] = None,
        follow_url: Optional[Callable[[str], Optional[str]]] = None,
        follow_wait_for: Optional[List[str]] = None,
        followed_pages: Optional[List[str]] = None,
        not_found_check: Optional[Callable[[str], bool]] = None,
    ) -> requests.Response:
        """使用真实浏览器（DrissionPage）获取网页内容，可绕过 Cloudflare Turnstile 等保护

        获取完成后会自动关闭浏览器实例以释放资源。

        注意：不使用 headless 模式，因为 Cloudflare Turnstile 会检测无头浏览器。

        Args:
            url: 要获取的页面 URL
            proxy_config: 代理配置，如果为 None 则不使用代理
            logger: 日志记录器
            wait_for_content: 等待页面中出现的内容标记列表（如 ["application/ld+json", "og:title"]），
                              任一内容出现即认为页面加载完成
            reject_content: 拒绝的内容标记列表（如 ["请稍候", "Just a moment"]），
                            页面包含这些内容时认为尚未加载完成
            max_wait: 最大等待时间（秒），默认 30 秒
            cookies: 加载目标页面前预设的 cookie 列表（如 [{"name": "age-verified",
                     "value": "true", "domain": "fc2ppv-db.com", "path": "/"}]），
                     用于绕过年龄确认等需要 cookie 的拦截页面
            pre_visit_url: 在设置 cookie 前先访问的 URL（通常是站点根域名），
                           某些站点需要先通过 Cloudflare 挑战才能在该域名下设置 cookie。
                           仅当提供 cookies 时生效
            browser_user_data_path: 浏览器用户数据目录。提供后可复用 Cloudflare / 年龄确认 Cookie，
                                    避免每次都从全新浏览器环境开始。
            browser_load_mode: DrissionPage 页面加载策略（normal/eager/none），用于减少等待资源加载时间。
            not_found_check: 判断页面是否明确不存在；匹配后立即关闭浏览器并返回 404 响应。

        Returns:
            requests.Response: 包含页面 HTML 的响应对象。
            成功时 status_code=200，页面不存在时为 404，其他失败为 503。
        """
        if wait_for_content is None:
            wait_for_content = ["application/ld+json", "og:title"]
        if reject_content is None:
            reject_content = ["请稍候", "Just a moment"]

        html: Optional[str] = None
        try:
            html = HttpUtils._fetch_html_with_browser(
                url=url,
                proxy_config=proxy_config,
                logger=logger,
                wait_for_content=wait_for_content,
                reject_content=reject_content,
                max_wait=max_wait,
                cookies=cookies,
                pre_visit_url=pre_visit_url,
                browser_user_data_path=browser_user_data_path,
                browser_load_mode=browser_load_mode,
                follow_url=follow_url,
                follow_wait_for=follow_wait_for,
                followed_pages=followed_pages,
                not_found_check=not_found_check,
            )
        except Exception as e:
            if logger:
                logger.error(f"浏览器获取页面失败: {e}")

        # 构建 requests.Response 对象
        resp = requests.Response()
        resp.url = url
        if html:
            resp.status_code = 404 if not_found_check and not_found_check(html) else 200
            resp._content = html.encode("utf-8")
            resp.encoding = "utf-8"
        else:
            resp.status_code = 503
            resp._content = b""

        return resp

    @staticmethod
    def _fetch_html_with_browser(
        url: str,
        proxy_config: Optional[ProxyConfig],
        logger: Optional[Logger],
        wait_for_content: List[str],
        reject_content: List[str],
        max_wait: int,
        cookies: Optional[List[Dict[str, str]]] = None,
        pre_visit_url: Optional[str] = None,
        browser_user_data_path: Optional[str] = None,
        browser_load_mode: Optional[Literal["normal", "eager", "none"]] = None,
        follow_url: Optional[Callable[[str], Optional[str]]] = None,
        follow_wait_for: Optional[List[str]] = None,
        followed_pages: Optional[List[str]] = None,
        not_found_check: Optional[Callable[[str], bool]] = None,
    ) -> Optional[str]:
        """内部方法：使用 DrissionPage 浏览器获取页面 HTML

        获取完成后自动关闭浏览器实例。

        Returns:
            页面 HTML 内容，获取失败返回 None
        """
        from DrissionPage import Chromium, ChromiumOptions

        options = ChromiumOptions()
        if browser_user_data_path:
            Path(browser_user_data_path).mkdir(parents=True, exist_ok=True)
            options.set_user_data_path(browser_user_data_path)
            # DrissionPage 的 auto_port() 会改用临时用户目录，导致持久化 Cookie 丢失。
            options.set_local_port(_find_available_local_port())
        else:
            options.auto_port()
        if browser_load_mode:
            options.set_load_mode(browser_load_mode)
        # 不使用 headless 模式 - Cloudflare Turnstile 会检测无头浏览器

        # 应用代理配置
        if proxy_config and proxy_config.enabled and proxy_config.http_proxy:
            options.set_proxy(proxy_config.http_proxy)

        browser = Chromium(options)
        try:
            tab = browser.latest_tab
            if not hasattr(tab, "get"):
                if logger:
                    logger.error("无法获取浏览器标签页")
                return None

            # 预设 cookie（用于绕过年龄确认等拦截页）。某些站点需要先访问根域名
            # 通过 Cloudflare 挑战后，才能在该域名下成功设置 cookie。
            if cookies:
                if pre_visit_url:
                    tab.get(pre_visit_url)  # type: ignore[union-attr]
                    tab.wait.doc_loaded()  # type: ignore[union-attr]
                    HttpUtils._wait_pass_cloudflare(tab, max_wait)
                for cookie in cookies:
                    try:
                        tab.set.cookies(cookie)  # type: ignore[union-attr]
                    except Exception as e:
                        if logger:
                            logger.warning(f"设置 cookie 失败 ({cookie.get('name')}): {e}")

            tab.get(url)  # type: ignore[union-attr]

            # Cloudflare Turnstile 挑战需要时间解决
            tab.wait.doc_loaded()  # type: ignore[union-attr]

            # 等待真实页面加载：出现正向标记且无拒绝标记即成功。
            # 若页面已渲染但停滞在非 Cloudflare 的拦截页（多为 cookie 未生效的年龄
            # 确认页），则补设 cookie 并 reload 一次自愈——比前置设 cookie 更可靠，
            # 因为此时浏览器已确实进入目标域且通过了 Cloudflare。
            cookies_reapplied = False
            cloudflare_notice_logged = False
            start_time = time.time()
            while time.time() - start_time < max_wait:
                html: str = cast(str, tab.html)  # type: ignore[union-attr]
                if not html:
                    time.sleep(1)
                    continue

                is_cloudflare = any(c in html for c in _CLOUDFLARE_MARKERS)
                if not_found_check and not is_cloudflare and not_found_check(html):
                    if logger:
                        logger.info(f"目标页面不存在，停止等待: {url}")
                    return html

                # 检查期望内容是否出现（且不含拒绝内容）
                for marker in wait_for_content:
                    if marker in html and not any(r in html for r in reject_content):
                        if logger:
                            logger.info(f"页面加载完成（检测到 {marker}）")
                        HttpUtils._capture_followed_page(
                            tab, html, follow_url, follow_wait_for, followed_pages, max_wait, logger
                        )
                        return html

                # 自愈: 页面已渲染且非 Cloudflare 挑战，但仍未达标
                # （多为 cookie 未生效、停在年龄确认等拦截页）→ 补设 cookie 并 reload
                if is_cloudflare and logger and not cloudflare_notice_logged:
                    logger.warning("检测到 Cloudflare 验证页，请在浏览器窗口中手动完成验证")
                    cloudflare_notice_logged = True
                if cookies and not cookies_reapplied and not is_cloudflare:
                    if logger:
                        logger.info("页面停滞（疑似年龄确认/拦截页），补设 cookie 并重新加载")
                    for cookie in cookies:
                        try:
                            tab.set.cookies(cookie)  # type: ignore[union-attr]
                        except Exception as e:
                            if logger:
                                logger.warning(f"设置 cookie 失败 ({cookie.get('name')}): {e}")
                    cookies_reapplied = True
                    tab.get(url)  # type: ignore[union-attr]
                    tab.wait.doc_loaded()  # type: ignore[union-attr]
                    continue

                time.sleep(1)

            # 超时: 仅当确实出现正向标记才返回，避免误返回年龄/拦截页导致解析到垃圾内容
            html = cast(str, tab.html)  # type: ignore[union-attr]
            if html and any(m in html for m in wait_for_content):
                if logger:
                    logger.warning("等待超时，但已检测到目标标记，返回当前内容")
                HttpUtils._capture_followed_page(tab, html, follow_url, follow_wait_for, followed_pages, max_wait, logger)
                return html

            if logger:
                logger.error("无法获取目标页面内容（超时，可能未通过 Cloudflare 或拦截页）")
            return None
        finally:
            # 获取完成后自动关闭浏览器
            try:
                browser.quit()
            except Exception:
                pass

    @staticmethod
    def _capture_followed_page(
        tab: object,
        html: str,
        follow_url: Optional[Callable[[str], Optional[str]]],
        follow_wait_for: Optional[List[str]],
        followed_pages: Optional[List[str]],
        max_wait: int,
        logger: Optional[Logger],
    ) -> None:
        """在同一浏览器会话中打开详情页关联的播放器页面。"""
        if not follow_url or followed_pages is None or not html:
            return
        try:
            next_url = follow_url(html)
        except Exception as exc:
            if logger:
                logger.warning(f"解析关联页面失败: {exc}")
            return
        if not next_url:
            return

        markers = follow_wait_for or [".m3u8"]
        tab.get(next_url)  # type: ignore[union-attr]
        tab.wait.doc_loaded()  # type: ignore[union-attr]
        start_time = time.time()
        followed = ""
        while time.time() - start_time < max_wait:
            followed = cast(str, tab.html)  # type: ignore[union-attr]
            if (
                followed
                and any(marker in followed for marker in markers)
                and not any(marker in followed for marker in _CLOUDFLARE_MARKERS)
            ):
                followed_pages.append(followed)
                if logger:
                    logger.info("已加载关联页面")
                return
            time.sleep(1)

        if followed and any(marker in followed for marker in markers):
            followed_pages.append(followed)
            if logger:
                logger.warning("关联页面等待超时，返回当前内容")

    @staticmethod
    def _wait_pass_cloudflare(tab: object, max_wait: int) -> None:
        """等待浏览器标签页通过 Cloudflare 挑战（页面不再包含 Cloudflare 特征标记）。

        仅检测 Cloudflare 挑战页本身，不涉及业务层的内容判断（如年龄确认），
        因为某些站点的年龄确认文案会作为 i18n 数据常驻于真实页面 HTML 中，
        若用作判断标记会导致永远无法"通过"。
        """
        start_time = time.time()
        while time.time() - start_time < max_wait:
            html = cast(str, tab.html)  # type: ignore[union-attr]
            if html and not any(m in html for m in _CLOUDFLARE_MARKERS):
                return
            time.sleep(1)
