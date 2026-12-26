# Copyright (c) 2026 CHWMQ
# GitHub: https://github.com/chwmq
# Website: https://chwmq.github.io

from __future__ import annotations

import copy
import json
import logging
import os
import re
import socket
import sys
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from http.client import HTTPException as HTTPClientException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from errors import ServiceError

logger = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
CODELOAD_BASE = "https://codeload.github.com"
USER_AGENT = "tag-source-downloader/1.0 (local beginner tool)"
PER_PAGE = 100
MAX_TAG_PAGES = 100
DOWNLOAD_CHUNK = 256 * 1024
DOWNLOAD_ATTEMPTS = 3
DOWNLOAD_RECONNECTS = 6
DOWNLOAD_STALL_TIMEOUT = 8.0
DOWNLOAD_PROGRESS_STEP = 1024 * 1024
DOWNLOAD_SEGMENTS = 4
DOWNLOAD_SEGMENT_MIN = 4 * 1024 * 1024
DOWNLOAD_SEGMENT_MIN_PART = 1024 * 1024
API_ATTEMPTS = 2
INSTALLER_SUFFIXES = (".exe", ".msi")

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_HTML_PROBES = (b"<!doctype", b"<html", b"<head", b"<body", b"<!--")
_CONTENT_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)")

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def _invalid_repo(
    title: str = "项目路径好像不太对",
    message: str = "请检查一下填写的内容，写成“作者/项目名”的形式就可以查询了。",
) -> ServiceError:
    return ServiceError("invalid_repo", title, message, "")

def normalize_repo_input(raw: str) -> tuple[str, str]:

    if not isinstance(raw, str):
        raise _invalid_repo("没有收到项目路径", "请在上面的输入框里填写要查询的 GitHub 项目。")

    text = raw.strip()
    if not text:
        raise _invalid_repo("还没有填写项目路径", "在上面的输入框里写上“作者/项目名”，就可以开始查询了。")

    text = text.replace("／", "/").replace("＼", "/").strip()
    if len(text) > 500:
        raise _invalid_repo("输入的内容有点长", "看起来不太像项目路径，只需要保留“作者/项目名”这部分即可。")

    lowered = text.lower()
    segments: list[str]

    if lowered.startswith("git@github.com:"):
        segments = text.split(":", 1)[1].strip("/").split("/")
    elif "github.com" in lowered:
        candidate = text
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", candidate):
            candidate = "https://" + candidate
        try:
            parsed = urlsplit(candidate)
            host = (parsed.hostname or "").lower()
        except ValueError:
            raise _invalid_repo("这个链接好像有点问题", "可以直接粘贴 GitHub 项目链接，或者只写“作者/项目名”。") from None
        if host not in ("github.com", "www.github.com"):
            raise _invalid_repo(
                "目前只支持 GitHub 上的公开仓库",
                "请换成 github.com 的项目链接，或者直接填写“作者/项目名”。",
            )
        segments = [part for part in parsed.path.split("/") if part]
    else:
        segments = [part for part in text.strip("/").split("/") if part]

    if len(segments) < 2:
        raise _invalid_repo(
            "项目路径好像少了一部分",
            "需要同时写上“作者”和“项目名”，中间用英文斜杠 / 隔开。",
        )

    owner = segments[0].strip()
    repo = segments[1].strip()
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    if repo.endswith("."):
        repo = repo.rstrip(".")

    owner = owner.strip()
    repo = repo.strip()

    if not owner or not repo:
        raise _invalid_repo("项目路径好像不完整", "斜杠前面是作者名，后面是项目名，两边都需要填写。")

    if not _OWNER_RE.match(owner):
        raise _invalid_repo(
            "作者名里好像有不支持的字符",
            "GitHub 的作者名一般由英文字母、数字和连字符组成，检查一下斜杠前面的部分。",
        )
    if not _REPO_RE.match(repo) or repo in (".", "..") or not re.search(r"[A-Za-z0-9]", repo):
        raise _invalid_repo(
            "项目名里好像有不支持的字符",
            "项目名一般由英文字母、数字、点、下划线或连字符组成，检查一下斜杠后面的部分。",
        )
    if repo.lower().endswith(".git") or repo.endswith("/"):
        repo = repo.rstrip(".")

    return owner, repo

def sanitize_filename(name: str, max_length: int = 140) -> str:

    name = unicodedata.normalize("NFC", name or "")
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "file"
    if len(name) > max_length:
        name = name[:max_length].rstrip(" .")
    return name or "file"

def build_archive_filename(repo_name: str, tag: str) -> str:
    base = sanitize_filename(f"{repo_name}-{tag}", 140)
    if not base.lower().endswith(".zip"):
        base += ".zip"
    return base

def build_source_archive_filename(name: str) -> str:
    clean = sanitize_filename(name, 150)
    if not clean.lower().endswith(".zip"):
        clean += ".zip"
    return clean

def build_source_asset(raw_repo: str, raw_tag: str) -> dict:
    owner, repo = normalize_repo_input(raw_repo)
    tag = normalize_tag(raw_tag)
    ref = "/".join(quote(part, safe="") for part in tag.split("/"))
    return {
        "name": build_archive_filename(repo, tag),
        "size": 0,
        "content_type": "application/zip",
        "url": f"{CODELOAD_BASE}/{quote(owner, safe='')}/{quote(repo, safe='')}/zip/refs/tags/{ref}",
        "kind": "source",
    }

def normalize_tag(raw_tag: object) -> str:
    if not isinstance(raw_tag, str):
        raise ServiceError("invalid_tag", "没有选择版本", "请从版本列表中选择一个要下载的版本。", "返回版本列表，点击任意一个版本。")
    tag = raw_tag.strip()
    if not tag or len(tag) > 250 or any(ord(ch) < 32 or ord(ch) == 127 for ch in tag) or tag in (".", ".."):
        raise ServiceError(
            "invalid_tag",
            "这个版本名称看起来不正确",
            "版本名称不能为空、不能过长，也不能包含控制字符。",
            "请返回版本列表，重新点击“下载安装包”。",
        )
    return tag

def is_installer_name(name: str) -> bool:
    low = str(name or "").strip().lower()
    return low.endswith(INSTALLER_SUFFIXES)

def pick_installers(assets: object) -> list[dict]:
    result: list[dict] = []
    if not isinstance(assets, list):
        return result
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        low = name.lower()
        if not low.endswith(INSTALLER_SUFFIXES):
            continue
        if "source code" in low:
            continue
        url = str(item.get("browser_download_url") or item.get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            continue
        result.append(
            {
                "name": name,
                "size": int(item.get("size") or 0),
                "content_type": str(item.get("content_type") or ""),
                "url": url,
            }
        )
    return result

def build_installer_filename(name: str) -> str:
    if not is_installer_name(name):
        raise ServiceError(
            "invalid_asset",
            "这不是安装包文件",
            "只能下载 .exe 或 .msi 安装包。",
            "请关闭后重新选择版本。",
        )
    clean = sanitize_filename(name, 150)
    if not is_installer_name(clean):
        raise ServiceError(
            "invalid_asset",
            "安装包文件名不正确",
            "这个资源的文件名无法安全地保存到电脑上。",
            "请换一个版本或到项目主页查看。",
        )
    return clean

def system_downloads_dir() -> Path:
    if sys.platform == "win32":
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                raw, _kind = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
            text = os.path.expandvars(str(raw or "").strip())
            if text:
                path = Path(text)
                if path.is_absolute():
                    return path
        except (OSError, ValueError):
            pass
        profile = os.environ.get("USERPROFILE") or str(Path.home())
        return Path(profile) / "Downloads"
    return Path.home() / "Downloads"

def _looks_like_html(head: bytes) -> bool:
    probe = head.lstrip(b"\xef\xbb\xbf \t\r\n")[:96].lower()
    return any(probe.startswith(token) for token in _HTML_PROBES)

def _parse_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None

def _read_some(response, size: int) -> bytes:
    reader = getattr(response, "read1", None)
    if reader is not None:
        try:
            return reader(size)
        except TypeError:
            pass
    return response.read(min(size, 64 * 1024))

def _parse_content_range(value: str | None) -> tuple:
    match = _CONTENT_RANGE_RE.search(str(value or ""))
    if not match:
        return None, None
    start = int(match.group(1))
    total = None if match.group(3) == "*" else int(match.group(3))
    return start, total

def _is_transient(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, ConnectionError, socket.timeout)):
        return True
    if getattr(exc, "errno", None) in (10053, 10054, 10060):
        return True
    return "timed out" in str(exc).lower() or "connection reset" in str(exc).lower()

def _stream_error(exc: BaseException) -> ServiceError:
    reason = getattr(exc, "reason", exc)
    text = str(reason).lower()
    if isinstance(reason, (TimeoutError, socket.timeout)) or isinstance(exc, TimeoutError) or "timed out" in text:
        return ServiceError(
            "download_timeout",
            "下载过程中超时了",
            "下载进行到一半时，GitHub 的下载服务器长时间没有回应。",
            "已清理不完整的文件，请检查网络后点击重试。",
            http_status=504,
            retryable=True,
        )
    return ServiceError(
        "download_network",
        "下载中断了",
        "下载到一半时网络连接断开了，可能是网络波动。",
        "已清理不完整的文件，请检查网络后点击重试。",
        http_status=502,
        retryable=True,
    )

class GitHubService:
    def __init__(self, token: str | None = None, timeout: float = 20.0) -> None:
        self.token = (token if token is not None else os.environ.get("GITHUB_TOKEN", "")).strip()
        self.timeout = timeout

    def _headers(self, accept: str = "application/vnd.github+json") -> dict[str, str]:
        headers = {
            "Accept": accept,
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _rate_info(self, headers) -> dict[str, object]:
        limit = _parse_int(headers.get("X-RateLimit-Limit") if headers else None)
        remaining = _parse_int(headers.get("X-RateLimit-Remaining") if headers else None)
        reset = _parse_int(headers.get("X-RateLimit-Reset") if headers else None)
        reset_at = None
        if reset is not None:
            reset_at = datetime.fromtimestamp(reset, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        return {
            "limit": limit,
            "remaining": remaining,
            "reset_at": reset_at,
            "reset_epoch": reset,
            "authenticated": bool(self.token),
        }

    def _rate_error(self, headers, payload: dict | None, status: int) -> ServiceError:
        reset_epoch = _parse_int(headers.get("X-RateLimit-Reset") if headers else None)
        retry_after = _parse_int(headers.get("Retry-After") if headers else None)
        wait_seconds = 0
        now = time.time()
        if reset_epoch is not None:
            wait_seconds = max(0, int(reset_epoch - now))
        if retry_after is not None:
            wait_seconds = max(wait_seconds, retry_after)
        wait_minutes = max(1, (wait_seconds + 59) // 60)
        if self.token:
            hint = f"请等待约 {wait_minutes} 分钟后再试。当前已使用只读令牌，如仍频繁遇到，请稍后再查询。"
        else:
            hint = (
                f"请等待约 {wait_minutes} 分钟后再试。也可以在启动前设置 GITHUB_TOKEN（只读令牌），"
                "把每小时的查询额度从约 60 次提高到约 5000 次。"
            )
        return ServiceError(
            "rate_limited",
            "GitHub 暂时限制了查询次数",
            "短时间内向 GitHub 查询得太频繁了，这是 GitHub 对匿名访问的保护机制，不是你的操作出错。",
            hint,
            http_status=429,
            retryable=True,
            meta={"wait_seconds": wait_seconds},
        )

    def _http_error_to_service(self, exc: HTTPError, path: str, not_found: ServiceError | None) -> ServiceError:
        status = exc.code
        headers = exc.headers
        body = b""
        try:
            body = exc.read(8192)
        except Exception:
            pass
        payload: dict | None = None
        if body:
            try:
                parsed = json.loads(body.decode("utf-8", "replace"))
                if isinstance(parsed, dict):
                    payload = parsed
            except (ValueError, TypeError):
                payload = None
        api_message = (payload or {}).get("message", "") or ""
        lowered = api_message.lower()

        remaining = headers.get("X-RateLimit-Remaining") if headers else None
        retry_after = headers.get("Retry-After") if headers else None
        is_rate_limit = status == 429 or (
            status == 403
            and (
                remaining == "0"
                or retry_after is not None
                or "rate limit" in lowered
                or "abuse detection" in lowered
            )
        )
        if is_rate_limit:
            return self._rate_error(headers, payload, status)

        if status == 404:
            if not_found is not None:
                return not_found
            return ServiceError(
                "not_found",
                "没有找到这个仓库",
                "GitHub 上没有找到这个公开仓库。",
                "请检查作者名和项目名是否拼写正确。",
                http_status=404,
            )
        if status == 401:
            return ServiceError(
                "invalid_token",
                "GitHub 只读令牌无效或已过期",
                "当前启动环境里的 GITHUB_TOKEN 没有被 GitHub 接受。",
                "请移除或更换这个令牌后重新启动工具；不设置令牌也可以下载公开仓库。",
                http_status=502,
            )
        if status == 403:
            return ServiceError(
                "access_denied",
                "GitHub 拒绝了这次访问",
                "可能是当前网络被 GitHub 限制，或仓库设置了访问限制。",
                "请稍后再试；如果仓库是私有的，本工具目前无法读取。",
                http_status=502,
                retryable=True,
            )
        if status == 451:
            return ServiceError(
                "unavailable_for_legal_reasons",
                "这个仓库因法律原因无法访问",
                "GitHub 提示该仓库在当前地区因法律原因不可用。",
                "本工具无法绕过这一限制。",
                http_status=451,
            )
        if status >= 500:
            return ServiceError(
                "upstream_unavailable",
                "GitHub 服务暂时不稳定",
                f"GitHub 返回了一个临时错误（状态码 {status}），通常稍后就会恢复。",
                "请等几十秒后重试。",
                http_status=502,
                retryable=True,
            )
        return ServiceError(
            "upstream_error",
            "GitHub 返回了意外的结果",
            f"请求没有成功（状态码 {status}）。",
            "请稍后重试；如果一直失败，可以换一个网络环境再试。",
            http_status=502,
            retryable=True,
        )

    def _get_json(self, path: str, not_found: ServiceError | None = None):
        url = API_BASE + path
        request = Request(url, headers=self._headers(), method="GET")
        raw = b""
        headers = None
        last_exc: Exception | None = None
        for attempt in range(API_ATTEMPTS):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    raw = response.read()
                    headers = response.headers
                last_exc = None
                break
            except HTTPError as exc:
                raise self._http_error_to_service(exc, path, not_found) from None
            except (URLError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt < API_ATTEMPTS - 1:
                    time.sleep(0.5 * (attempt + 1))
                    continue
        if last_exc is not None:
            reason = getattr(last_exc, "reason", last_exc)
            if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
                raise ServiceError(
                    "network_timeout",
                    "连接 GitHub 超时了",
                    "等了很久都没有收到 GitHub 的回应，可能是网络较慢或连接被拦截。",
                    "请检查网络（或代理）后再试一次。",
                    http_status=504,
                    retryable=True,
                ) from None
            raise ServiceError(
                "network_error",
                "连接不上 GitHub",
                "没有收到 GitHub 的回应，可能是网络断开、需要代理，或防火墙拦截了访问。",
                "请检查网络连接（如代理、VPN 或防火墙设置）后再试一次。",
                http_status=502,
                retryable=True,
            ) from None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ServiceError(
                "bad_response",
                "GitHub 返回了看不懂的内容",
                "收到的数据不是正常的接口结果，可能是网络中间有拦截页面。",
                "请稍后重试，或换一个网络环境。",
                http_status=502,
                retryable=True,
            ) from None
        return data, headers

    def fetch_repo_and_tags(self, raw_repo: str) -> dict[str, object]:
        owner, repo = normalize_repo_input(raw_repo)
        repo_not_found = ServiceError(
            "repo_not_found",
            "没有找到这个公开仓库",
            f"GitHub 上没有名为“{owner}/{repo}”的公开仓库。可能是名字拼错了，也可能它已被删除，或它其实是私有仓库。",
            "请检查斜杠前后的拼写；如果你确认仓库存在，它可能不是公开仓库——本工具目前只能读取公开仓库。",
            http_status=404,
        )
        repo_data, repo_headers = self._get_json(
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}", not_found=repo_not_found
        )
        if not isinstance(repo_data, dict):
            raise ServiceError(
                "bad_response",
                "GitHub 返回了意外的数据",
                "没有读到仓库的基本信息。",
                "请稍后重试。",
                http_status=502,
                retryable=True,
            )

        canonical_full = str(repo_data.get("full_name") or f"{owner}/{repo}")
        if "/" in canonical_full:
            canonical_owner, canonical_repo = canonical_full.split("/", 1)
        else:
            canonical_owner, canonical_repo = owner, repo
        canonical_owner = canonical_owner or owner
        canonical_repo = canonical_repo or repo
        canonical_full = f"{canonical_owner}/{canonical_repo}"

        tags: list[dict[str, str]] = []
        page = 1
        last_headers = repo_headers
        seen: set[str] = set()
        while True:
            path = (
                f"/repos/{quote(canonical_owner, safe='')}/{quote(canonical_repo, safe='')}"
                f"/tags?per_page={PER_PAGE}&page={page}"
            )
            data, headers = self._get_json(
                path,
                not_found=ServiceError(
                    "repo_gone",
                    "这个仓库刚刚变得无法访问",
                    "查询标签时，GitHub 提示仓库不存在或已不可见，可能刚被删除或转为私有。",
                    "请返回上一步重新查询；如果仓库是私有的，本工具无法读取。",
                    http_status=404,
                ),
            )
            if not isinstance(data, list):
                raise ServiceError(
                    "bad_response",
                    "GitHub 返回了意外的标签数据",
                    "没有读到正常的版本标签列表。",
                    "请稍后重试。",
                    http_status=502,
                    retryable=True,
                )
            for item in data:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if not isinstance(name, str) or not name or name in seen:
                    continue
                seen.add(name)
                commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
                sha = str(commit.get("sha") or "")
                tags.append({"name": name, "sha": sha, "short_sha": sha[:7]})
            last_headers = headers
            link = headers.get("Link", "") if headers else ""
            if 'rel="next"' not in link:
                break
            page += 1
            if page > MAX_TAG_PAGES:
                raise ServiceError(
                    "too_many_tags",
                    "这个仓库的版本标签太多了",
                    f"已经读取了 {MAX_TAG_PAGES} 页标签仍未结束，为避免长时间占用访问额度，当前版本暂停继续列出。",
                    "标签数量超出了本工具一次能读取的范围，其余标签无法继续列出。",
                    "请稍后再试，或联系项目作者了解版本情况。",
                    http_status=422,
                )

        license_data = repo_data.get("license") if isinstance(repo_data.get("license"), dict) else {}
        license_name = str(license_data.get("spdx_id") or license_data.get("name") or "")
        if license_name.upper() == "NOASSERTION":
            license_name = ""

        repo_info = {
            "full_name": canonical_full,
            "owner": canonical_owner,
            "name": canonical_repo,
            "description": str(repo_data.get("description") or ""),
            "html_url": str(repo_data.get("html_url") or f"https://github.com/{canonical_full}"),
            "stars": int(repo_data.get("stargazers_count") or 0),
            "language": str(repo_data.get("language") or ""),
            "default_branch": str(repo_data.get("default_branch") or ""),
            "archived": bool(repo_data.get("archived")),
            "is_fork": bool(repo_data.get("fork")),
            "license": license_name,
            "size_kb": int(repo_data.get("size") or 0),
        }
        return {
            "repo": repo_info,
            "tags": tags,
            "tag_count": len(tags),
            "rate": self._rate_info(last_headers),
        }

    def fetch_release_installers(self, raw_repo: str, raw_tag: str) -> dict[str, object]:
        owner, repo = normalize_repo_input(raw_repo)
        tag = normalize_tag(raw_tag)
        no_release = ServiceError(
            "no_installer",
            "这个版本没有安装包",
            f"“{tag}”没有发布可下载的安装包：GitHub 上没有它对应的 Release，或发布资源里没有 .exe / .msi 文件。",
            "可以改为下载这个版本的源码压缩包。",
            http_status=404,
        )
        path = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/releases/tags/{quote(tag, safe='')}"
        data, headers = self._get_json(path, not_found=no_release)
        if not isinstance(data, dict):
            raise ServiceError(
                "bad_response",
                "GitHub 返回了意外的数据",
                "没有读到这个版本的发布信息。",
                "请稍后重试。",
                http_status=502,
                retryable=True,
            )
        assets = data.get("assets") if isinstance(data.get("assets"), list) else []
        installers = pick_installers(assets)
        if not installers:
            others = [str(a.get("name") or "").strip() for a in assets if isinstance(a, dict) and str(a.get("name") or "").strip()]
            if others:
                shown = "、".join(others[:3]) + (" 等" if len(others) > 3 else "")
                message = f"“{tag}”的发布资源里只有其他文件（{shown}），没有可下载的 .exe / .msi 安装包。"
            else:
                message = f"“{tag}”的发布资源里没有 .exe / .msi 安装包。"
            raise ServiceError(
                "no_installer",
                "这个版本没有安装包",
                message,
                "可以改为下载这个版本的源码压缩包，或换一个版本试试。",
                http_status=404,
            )
        return {
            "repo": f"{owner}/{repo}",
            "tag": tag,
            "release_name": str(data.get("name") or tag),
            "installers": installers,
            "asset_count": len(assets),
            "rate": self._rate_info(headers),
        }

class DownloadCancelled(Exception):
    pass

class DownloadManager:

    def __init__(
        self,
        download_dir: Path,
        timeout: float = 45.0,
        stall_timeout: float = DOWNLOAD_STALL_TIMEOUT,
    ) -> None:
        self.download_dir = Path(download_dir).expanduser().resolve()
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = float(timeout)
        self.stall_timeout = float(stall_timeout)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._reserved: set[str] = set()
        self._threads: list[threading.Thread] = []
        self._workers: dict[str, threading.Thread] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._responses: dict[str, set] = {}

    def create(self, raw_repo: str, raw_tag: str, asset: dict | None = None) -> dict:
        owner, repo = normalize_repo_input(raw_repo)
        tag = normalize_tag(raw_tag)
        if not isinstance(asset, dict):
            raise ServiceError(
                "installer_required",
                "还没有选择要下载的内容",
                "需要先从发布资源里选一个 .exe / .msi 安装包，或选择下载源码压缩包。",
                "请返回版本列表，重新点“下载”。",
            )
        kind = str(asset.get("kind") or "").strip().lower()
        name = str(asset.get("name") or "").strip()
        url = str(asset.get("url") or "").strip()
        if kind == "source":
            if not name or not url.lower().startswith(("http://", "https://")):
                raise ServiceError(
                    "invalid_asset",
                    "这个源码压缩包信息不完整",
                    "源码压缩包缺少文件名或下载地址，无法开始下载。",
                    "请关闭后重新选择版本再试。",
                )
            filename = build_source_archive_filename(name)
            expected = None
        else:
            if not is_installer_name(name) or not url.lower().startswith(("http://", "https://")):
                raise ServiceError(
                    "invalid_asset",
                    "这个安装包信息不完整",
                    "安装包缺少文件名或下载地址，无法开始下载。",
                    "请关闭后重新选择版本再试。",
                )
            filename = build_installer_filename(name)
            expected = asset.get("size")
            expected = int(expected) if isinstance(expected, (int, float)) and expected > 0 else None

        job_id = uuid.uuid4().hex
        target, part = self._reserve_target(filename)
        job = {
            "id": job_id,
            "repo": f"{owner}/{repo}",
            "owner": owner,
            "repo_name": repo,
            "tag": tag,
            "asset": name or filename,
            "kind": "source" if kind == "source" else "installer",
            "status": "queued",
            "message": "正在准备下载…",
            "bytes": 0,
            "total_bytes": expected,
            "connections": 0,
            "filename": target.name,
            "saved_path": None,
            "error": None,
            "created_at": _utc_now(),
            "finished_at": None,
        }
        cancel = threading.Event()
        with self._lock:
            self._jobs[job_id] = job
            self._cancel[job_id] = cancel
        thread = threading.Thread(
            target=self._run,
            args=(job_id, url, target, part, expected, cancel, job["kind"]),
            name=f"download-{job_id[:8]}",
            daemon=True,
        )
        with self._lock:
            self._workers[job_id] = thread
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
        thread.start()
        return self.get(job_id)

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job else None

    def cancel(self, job_id: str, wait: bool = False) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.get("status") not in ("queued", "downloading"):
                return False
            event = self._cancel.get(job_id)
            worker = self._workers.get(job_id)
            responses = list(self._responses.get(job_id) or ())
            if event is not None:
                event.set()
            if job.get("status") == "queued":
                job.update(status="cancelled", message="已取消下载", finished_at=_utc_now())
        for response in responses:
            sock = self._socket_of(response)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        if wait and event is not None and worker is not None and worker.is_alive():
            worker.join(timeout=2.0)
        return True

    def _reserve_target(self, filename: str) -> tuple[Path, Path]:
        low = filename.lower()
        if low.endswith(".msi"):
            ext = ".msi"
        elif low.endswith(".zip"):
            ext = ".zip"
        else:
            ext = ".exe"
        stem = filename[: -len(ext)]
        number = 1
        with self._lock:
            while True:
                candidate = filename if number == 1 else f"{stem} ({number}){ext}"
                key = candidate.lower()
                target = self.download_dir / candidate
                if key not in self._reserved and not target.exists():
                    self._reserved.add(key)
                    break
                number += 1
            job_id = uuid.uuid4().hex
            part = self.download_dir / f".part-{job_id}.tmp"
        return target, part

    def _set(self, job_id: str, **fields) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.update(fields)

    @staticmethod
    def _socket_of(response):
        if response is None:
            return None
        try:
            return response.fp.raw._sock
        except Exception:
            try:
                return response.fp._sock
            except Exception:
                return None

    def _register_response(self, job_id: str, response) -> None:
        with self._lock:
            self._responses.setdefault(job_id, set()).add(response)

    def _unregister_response(self, job_id: str, response) -> None:
        with self._lock:
            bucket = self._responses.get(job_id)
            if bucket is not None:
                bucket.discard(response)
                if not bucket:
                    self._responses.pop(job_id, None)

    def _close_response(self, job_id: str, response) -> None:
        if response is None:
            return
        try:
            response.close()
        except Exception:
            pass
        self._unregister_response(job_id, response)

    def _prepare_stream_timeout(self, response) -> None:
        sock = self._socket_of(response)
        if sock is None:
            return
        try:
            sock.settimeout(max(0.05, self.stall_timeout))
        except Exception:
            pass
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except Exception:
            pass

    @staticmethod
    def _read_head(part: Path) -> bytes:
        try:
            with open(part, "rb") as handle:
                return handle.read(512)
        except OSError:
            return b""

    def _validate_stream_headers(self, response, status: int) -> None:
        if status not in (200, 206):
            raise ServiceError(
                "download_failed",
                "下载没有成功",
                f"GitHub 的下载服务器返回了状态码 {status}。",
                "请稍后重试。",
                http_status=502,
                retryable=True,
            )
        content_type = (response.headers.get("Content-Type") or "").lower()
        if "text/html" in content_type or "application/json" in content_type:
            raise ServiceError(
                "download_unexpected",
                "收到的不是安装包",
                "下载服务器返回的是网页或错误信息，可能是网络中间出现了拦截页面。",
                "请稍后重试，或换一个网络环境。",
                http_status=502,
                retryable=True,
            )

    def _run(
        self,
        job_id: str,
        url: str,
        target: Path,
        part: Path,
        expected: int | None,
        cancel: threading.Event,
        kind: str = "installer",
    ) -> None:
        downloaded = 0
        done = False
        label = "源码压缩包" if kind == "source" else "安装包"
        try:
            if cancel.is_set():
                raise DownloadCancelled()
            self._set(job_id, status="downloading", message="正在连接下载服务器…")

            def fail(error_obj: ServiceError) -> None:
                try:
                    if part.exists():
                        part.unlink()
                except OSError:
                    logger.warning("could not remove partial download file")
                self._set(job_id, status="error", message="下载失败", error=error_obj.to_dict(), finished_at=_utc_now())

            downloaded, head = self._transfer(job_id, url, part, expected, cancel, label)

            if downloaded == 0:
                raise ServiceError(
                    "empty_download",
                    "下载到的文件是空的",
                    f"GitHub 没有返回任何{label}内容，可能是这个资源为空或网络出现了问题。",
                    "请稍后重试；如果一直为空，请到发布页确认这个资源是否正常。",
                    http_status=502,
                    retryable=True,
                )
            if _looks_like_html(head):
                raise ServiceError(
                    "download_unexpected",
                    "收到的不是安装包",
                    "虽然收到了一些数据，但内容像是一个网页，可能是网络中间出现了拦截页面。",
                    "没有保存这个文件，请稍后重试或换一个网络环境。",
                    http_status=502,
                    retryable=True,
                )
            if kind == "source" and not head.startswith(b"PK"):
                raise ServiceError(
                    "download_unexpected",
                    "收到的不是源码压缩包",
                    "下载服务器返回的内容不像是一个 ZIP 压缩包，可能是网络中间出现了拦截页面。",
                    "没有保存这个文件，请稍后重试或换一个网络环境。",
                    http_status=502,
                    retryable=True,
                )

            self._set(job_id, message="正在保存到下载文件夹…")
            os.replace(part, target)
            done = True
            self._set(
                job_id,
                status="done",
                message="下载完成",
                bytes=downloaded,
                total_bytes=downloaded,
                saved_path=str(target),
                filename=target.name,
                finished_at=_utc_now(),
            )
        except DownloadCancelled:
            self._set(job_id, status="cancelled", message="已取消下载", bytes=downloaded, finished_at=_utc_now())
        except ServiceError as exc:
            fail(exc)
        except (URLError, TimeoutError, ConnectionError, HTTPClientException, socket.timeout) as exc:
            fail(_stream_error(exc))
        except Exception:
            logger.exception("unexpected download failure")
            fail(
                ServiceError(
                    "download_failed",
                    "下载没有完成",
                    "下载过程中遇到了没有预料到的问题。",
                    "请重试一次；如果仍然失败，可以换一个网络环境或稍后再试。",
                    http_status=500,
                    retryable=True,
                )
            )
        finally:
            if not done:
                try:
                    if part.exists():
                        part.unlink()
                except OSError:
                    logger.warning("could not remove partial download file")
            with self._lock:
                job = self._jobs.get(job_id)
                if job:
                    key = str(job.get("filename") or "").lower()
                    if not done:
                        self._reserved.discard(key)
                    elif target.exists():
                        self._reserved.discard(key)
                self._cancel.pop(job_id, None)
                self._responses.pop(job_id, None)
                self._workers.pop(job_id, None)

    def _transfer(
        self,
        job_id: str,
        url: str,
        part: Path,
        expected: int | None,
        cancel: threading.Event,
        label: str,
    ) -> tuple[int, bytes]:
        response = self._open_stream(job_id, url, 0, cancel)
        try:
            self._prepare_stream_timeout(response)
            status = getattr(response, "status", 200)
            self._validate_stream_headers(response, status)
            length: int | None = expected if expected and expected > 0 else None
            if status == 206:
                seg_start, seg_total = _parse_content_range(response.headers.get("Content-Range"))
                if seg_start is not None and seg_start != 0:
                    raise ServiceError(
                        "download_unexpected",
                        "收到的不是安装包",
                        "下载服务器返回的片段位置不对，无法安全地接着下载。",
                        "请稍后重试。",
                        http_status=502,
                        retryable=True,
                    )
                if seg_total and seg_total > 0:
                    length = seg_total
                if length and length >= DOWNLOAD_SEGMENT_MIN:
                    final_url = response.geturl() or url
                    self._close_response(job_id, response)
                    response = None
                    total = self._download_segmented(job_id, final_url, part, length, cancel, label)
                    return total, self._read_head(part)
            else:
                header_len = _parse_int(response.headers.get("Content-Length"))
                if header_len and header_len > 0:
                    length = header_len
            if length:
                self._set(job_id, total_bytes=length)
            self._set(job_id, status="downloading", connections=1, message=f"正在下载{label}…")
            first, response = response, None
            return self._single_loop(job_id, url, part, first, length, cancel, label)
        finally:
            if response is not None:
                self._close_response(job_id, response)

    def _single_loop(
        self,
        job_id: str,
        url: str,
        part: Path,
        first,
        length: int | None,
        cancel: threading.Event,
        label: str,
    ) -> tuple[int, bytes]:
        downloaded = 0
        head = b""
        reconnects = 0
        progress_mark = 0
        last_report = 0.0
        response = first
        try:
            while True:
                if cancel.is_set():
                    raise DownloadCancelled()
                if response is None:
                    response = self._open_stream(job_id, url, downloaded, cancel)
                try:
                    with response:
                        self._prepare_stream_timeout(response)
                        status = getattr(response, "status", 200)
                        self._validate_stream_headers(response, status)
                        if status == 206:
                            seg_start, seg_total = _parse_content_range(response.headers.get("Content-Range"))
                            if seg_start is not None and seg_start != downloaded:
                                raise ServiceError(
                                    "download_unexpected",
                                    "收到的不是安装包",
                                    "下载服务器返回的片段位置不对，无法安全地接着下载。",
                                    "请稍后重试。",
                                    http_status=502,
                                    retryable=True,
                                )
                            if seg_total and seg_total > 0:
                                length = seg_total
                        else:
                            if downloaded > 0:
                                downloaded = 0
                                progress_mark = 0
                                head = b""
                                self._set(job_id, bytes=0)
                            header_len = _parse_int(response.headers.get("Content-Length"))
                            if header_len and header_len > 0:
                                length = header_len
                        if length:
                            self._set(job_id, total_bytes=length)
                        self._set(
                            job_id,
                            status="downloading",
                            message=(f"正在下载{label}…" if downloaded == 0 else "网络波动，正在继续下载…"),
                        )

                        try:
                            with open(part, "wb" if downloaded == 0 else "ab") as handle:
                                while True:
                                    if cancel.is_set():
                                        raise DownloadCancelled()
                                    try:
                                        chunk = _read_some(response, DOWNLOAD_CHUNK)
                                    except (socket.timeout, TimeoutError):
                                        if cancel.is_set():
                                            raise DownloadCancelled() from None
                                        raise TimeoutError("download stalled") from None
                                    if not chunk:
                                        break
                                    if len(head) < 512:
                                        head += chunk[: 512 - len(head)]
                                    handle.write(chunk)
                                    downloaded += len(chunk)
                                    if downloaded - progress_mark >= DOWNLOAD_PROGRESS_STEP:
                                        progress_mark = downloaded
                                        reconnects = 0
                                    now = time.monotonic()
                                    if now - last_report >= 0.15:
                                        last_report = now
                                        self._set(job_id, bytes=downloaded)
                        except HTTPClientException as exc:
                            partial = getattr(exc, "partial", b"") or b""
                            if partial:
                                try:
                                    with open(part, "wb" if downloaded == 0 else "ab") as handle:
                                        if len(head) < 512:
                                            head += bytes(partial)[: 512 - len(head)]
                                        handle.write(partial)
                                    downloaded += len(partial)
                                    self._set(job_id, bytes=downloaded)
                                except OSError:
                                    pass
                            raise
                        except DownloadCancelled:
                            raise
                        except OSError as exc:
                            if cancel.is_set():
                                raise DownloadCancelled() from None
                            errno = getattr(exc, "errno", None)
                            if errno in (28, 112):
                                raise ServiceError(
                                    "disk_full",
                                    "电脑的磁盘空间不够了",
                                    "文件还没有下载完，保存它的位置已经没有足够的空间。",
                                    "请清理一些磁盘空间，或换一个空间充足的保存位置（可用 --download-dir 指定）后重试。",
                                    http_status=507,
                                    retryable=True,
                                ) from None
                            if _is_transient(exc):
                                raise
                            raise ServiceError(
                                "save_failed",
                                "文件保存失败了",
                                "下载到一半时无法继续写入文件，可能是磁盘被占用、空间不足或没有写入权限。",
                                "请检查磁盘空间和文件夹权限后重试。",
                                http_status=500,
                                retryable=True,
                            ) from None
                except DownloadCancelled:
                    raise
                except ServiceError:
                    raise
                except (TimeoutError, ConnectionError, HTTPClientException, URLError, socket.timeout) as exc:
                    if cancel.is_set():
                        raise DownloadCancelled() from None
                    if length and downloaded >= length:
                        pass
                    elif reconnects < DOWNLOAD_RECONNECTS:
                        reconnects += 1
                        self._set(job_id, bytes=downloaded, message=f"网络波动，正在继续下载…（第 {reconnects} 次重连）")
                        if cancel.wait(min(1.0, 0.3 * reconnects)):
                            raise DownloadCancelled() from None
                        continue
                    else:
                        raise _stream_error(exc) from None
                finally:
                    self._unregister_response(job_id, response)
                    response = None

                if cancel.is_set():
                    raise DownloadCancelled()
                if length and downloaded < length:
                    if downloaded == 0:
                        return downloaded, head
                    if reconnects < DOWNLOAD_RECONNECTS:
                        reconnects += 1
                        self._set(job_id, bytes=downloaded, message=f"网络波动，正在继续下载…（第 {reconnects} 次重连）")
                        if cancel.wait(min(1.0, 0.3 * reconnects)):
                            raise DownloadCancelled() from None
                        continue
                    raise ServiceError(
                        "download_incomplete",
                        "安装包没有下载完整",
                        f"服务器标称 {length:,} 字节，实际只收到 {downloaded:,} 字节，连接可能中途中断了。",
                        "已清理不完整的文件，请检查网络后点击重试。",
                        http_status=502,
                        retryable=True,
                    )
                self._set(job_id, bytes=downloaded)
                return downloaded, head
        finally:
            if response is not None:
                self._close_response(job_id, response)

    def _download_segmented(
        self,
        job_id: str,
        url: str,
        part: Path,
        total: int,
        cancel: threading.Event,
        label: str,
    ) -> int:
        count = max(1, min(DOWNLOAD_SEGMENTS, total // DOWNLOAD_SEGMENT_MIN_PART))
        if count <= 1:
            downloaded, _head = self._single_loop(job_id, url, part, None, total, cancel, label)
            return downloaded
        try:
            with open(part, "wb") as handle:
                handle.truncate(total)
        except OSError:
            raise ServiceError(
                "save_failed",
                "文件保存失败了",
                "无法在保存位置创建临时文件，可能是磁盘空间不足或没有写入权限。",
                "请检查磁盘空间和文件夹权限后重试。",
                http_status=500,
                retryable=True,
            ) from None

        ranges: list[tuple[int, int, int]] = []
        base = total // count
        start = 0
        for index in range(count):
            end = total - 1 if index == count - 1 else start + base - 1
            ranges.append((index, start, end))
            start = end + 1

        progress = {"bytes": 0}
        progress_lock = threading.Lock()
        errors: list[ServiceError] = []
        stop = threading.Event()
        self._set(
            job_id,
            total_bytes=total,
            connections=count,
            status="downloading",
            message=f"正在多线程下载{label}…（{count} 个连接）",
        )

        def note_progress(delta: int) -> None:
            with progress_lock:
                progress["bytes"] += delta

        def worker(index: int, seg_start: int, seg_end: int) -> None:
            pos = seg_start
            reconnects = 0
            seg_mark = seg_start
            try:
                while pos <= seg_end:
                    if cancel.is_set() or stop.is_set():
                        raise DownloadCancelled()
                    response = self._open_stream(job_id, url, pos, cancel, end=seg_end)
                    transient: BaseException | None = None
                    try:
                        with response:
                            self._prepare_stream_timeout(response)
                            status = getattr(response, "status", 200)
                            if status == 200:
                                raise ServiceError(
                                    "range_unsupported",
                                    "下载服务器不支持分段下载",
                                    "下载服务器没有按分段返回内容，无法继续多线程下载。",
                                    "请稍后重试。",
                                    http_status=502,
                                    retryable=True,
                                )
                            self._validate_stream_headers(response, status)
                            seg_from, seg_total = _parse_content_range(response.headers.get("Content-Range"))
                            if seg_from is not None and seg_from != pos:
                                raise ServiceError(
                                    "download_unexpected",
                                    "收到的不是安装包",
                                    "下载服务器返回的片段位置不对，无法安全地接着下载。",
                                    "请稍后重试。",
                                    http_status=502,
                                    retryable=True,
                                )
                            if seg_total and seg_total != total:
                                raise ServiceError(
                                    "download_unexpected",
                                    "收到的不是安装包",
                                    "下载服务器返回的文件大小发生了变化，无法继续分段下载。",
                                    "请稍后重试。",
                                    http_status=502,
                                    retryable=True,
                                )
                            with open(part, "r+b") as handle:
                                handle.seek(pos)
                                while pos <= seg_end:
                                    if cancel.is_set() or stop.is_set():
                                        raise DownloadCancelled()
                                    try:
                                        chunk = _read_some(response, DOWNLOAD_CHUNK)
                                    except (socket.timeout, TimeoutError):
                                        if cancel.is_set() or stop.is_set():
                                            raise DownloadCancelled() from None
                                        raise TimeoutError("download stalled") from None
                                    if not chunk:
                                        break
                                    remain = seg_end - pos + 1
                                    if len(chunk) > remain:
                                        chunk = chunk[:remain]
                                    handle.write(chunk)
                                    pos += len(chunk)
                                    note_progress(len(chunk))
                                    if pos - seg_mark >= DOWNLOAD_PROGRESS_STEP:
                                        seg_mark = pos
                                        reconnects = 0
                    except DownloadCancelled:
                        raise
                    except HTTPClientException as exc:
                        partial = getattr(exc, "partial", b"") or b""
                        if partial and pos <= seg_end:
                            take = bytes(partial)[: seg_end - pos + 1]
                            try:
                                with open(part, "r+b") as handle:
                                    handle.seek(pos)
                                    handle.write(take)
                                pos += len(take)
                                note_progress(len(take))
                            except OSError:
                                pass
                        transient = exc
                    except URLError as exc:
                        transient = exc
                    except OSError as exc:
                        if cancel.is_set() or stop.is_set():
                            raise DownloadCancelled() from None
                        errno = getattr(exc, "errno", None)
                        if errno in (28, 112):
                            raise ServiceError(
                                "disk_full",
                                "电脑的磁盘空间不够了",
                                "文件还没有下载完，保存它的位置已经没有足够的空间。",
                                "请清理一些磁盘空间，或换一个空间充足的保存位置（可用 --download-dir 指定）后重试。",
                                http_status=507,
                                retryable=True,
                            ) from None
                        if _is_transient(exc):
                            transient = exc
                        else:
                            raise ServiceError(
                                "save_failed",
                                "文件保存失败了",
                                "下载到一半时无法继续写入文件，可能是磁盘被占用、空间不足或没有写入权限。",
                                "请检查磁盘空间和文件夹权限后重试。",
                                http_status=500,
                                retryable=True,
                            ) from None
                    finally:
                        self._unregister_response(job_id, response)

                    if transient is not None:
                        if cancel.is_set() or stop.is_set():
                            raise DownloadCancelled()
                        reconnects += 1
                        if reconnects > DOWNLOAD_RECONNECTS:
                            raise _stream_error(transient)
                        if stop.wait(min(1.0, 0.3 * reconnects)):
                            raise DownloadCancelled()
                        continue
                    if pos > seg_end:
                        break
                    reconnects += 1
                    if reconnects > DOWNLOAD_RECONNECTS:
                        raise ServiceError(
                            "download_incomplete",
                            "安装包没有下载完整",
                            f"服务器标称 {total:,} 字节，但有一段连接反复中断，暂时只收到 {pos:,} 字节。",
                            "已清理不完整的文件，请检查网络后点击重试。",
                            http_status=502,
                            retryable=True,
                        )
                    if stop.wait(min(1.0, 0.3 * reconnects)):
                        raise DownloadCancelled()
            except DownloadCancelled:
                return
            except ServiceError as exc:
                with progress_lock:
                    errors.append(exc)
                stop.set()
            except Exception as exc:
                if _is_transient(exc):
                    err = _stream_error(exc)
                else:
                    logger.exception("unexpected segmented download failure")
                    err = ServiceError(
                        "download_failed",
                        "下载没有完成",
                        "下载过程中遇到了没有预料到的问题。",
                        "请重试一次；如果仍然失败，可以换一个网络环境或稍后再试。",
                        http_status=500,
                        retryable=True,
                    )
                with progress_lock:
                    errors.append(err)
                stop.set()

        threads = [
            threading.Thread(
                target=worker,
                args=(index, seg_start, seg_end),
                name=f"download-{job_id[:6]}-{index}",
                daemon=True,
            )
            for index, seg_start, seg_end in ranges
        ]
        for thread in threads:
            thread.start()

        last_report = 0.0
        while any(thread.is_alive() for thread in threads):
            if cancel.is_set():
                stop.set()
                with self._lock:
                    active = list(self._responses.get(job_id) or ())
                for response in active:
                    sock = self._socket_of(response)
                    if sock is not None:
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
            now = time.monotonic()
            if now - last_report >= 0.12:
                last_report = now
                with progress_lock:
                    got = progress["bytes"]
                self._set(job_id, bytes=min(total, got))
            time.sleep(0.06)
        for thread in threads:
            thread.join(timeout=0.5)

        if cancel.is_set():
            raise DownloadCancelled()
        if errors:
            if errors[0].code == "range_unsupported":
                self._set(job_id, connections=1, message=f"正在下载{label}…")
                downloaded, _head = self._single_loop(job_id, url, part, None, total, cancel, label)
                return downloaded
            raise errors[0]
        with progress_lock:
            got = progress["bytes"]
        if got != total:
            raise ServiceError(
                "download_incomplete",
                "安装包没有下载完整",
                f"服务器标称 {total:,} 字节，实际只收到 {got:,} 字节，连接可能中途中断了。",
                "已清理不完整的文件，请检查网络后点击重试。",
                http_status=502,
                retryable=True,
            )
        self._set(job_id, bytes=total)
        return total

    def _open_stream(self, job_id: str, url: str, offset: int, cancel: threading.Event, end: int | None = None):
        range_value = f"bytes={offset}-" if end is None else f"bytes={offset}-{end}"
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
            "Accept-Encoding": "identity",
            "Range": range_value,
        }
        request = Request(url, headers=headers, method="GET")
        last_error: Exception | None = None
        for attempt in range(DOWNLOAD_ATTEMPTS):
            if cancel.is_set():
                raise DownloadCancelled()
            try:
                response = urlopen(request, timeout=self.timeout)
                self._register_response(job_id, response)
                return response
            except HTTPError as exc:
                raise self._download_http_error(exc) from None
            except (URLError, TimeoutError, OSError, socket.timeout) as exc:
                if cancel.is_set():
                    raise DownloadCancelled() from None
                last_error = exc
                if attempt < DOWNLOAD_ATTEMPTS - 1:
                    self._set(job_id, message=f"连接不太稳定，正在重新连接…（第 {attempt + 1} 次重试）")
                    if cancel.wait(0.8 * (attempt + 1)):
                        raise DownloadCancelled() from None
        reason = getattr(last_error, "reason", last_error)
        timed_out = isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower()
        if offset > 0:
            if timed_out:
                raise ServiceError(
                    "download_timeout",
                    "下载过程中超时了",
                    "继续下载时，GitHub 的下载服务器长时间没有回应。",
                    "已清理不完整的文件，请检查网络后点击重试。",
                    http_status=504,
                    retryable=True,
                ) from None
            raise ServiceError(
                "download_network",
                "下载中断了",
                "继续下载时连不上 GitHub 的下载服务器了，可能是网络波动。",
                "已清理不完整的文件，请检查网络后点击重试。",
                http_status=502,
                retryable=True,
            ) from None
        if timed_out:
            raise ServiceError(
                "download_timeout",
                "连接下载服务器超时了",
                "GitHub 的下载服务器太久没有回应，可能是网络不稳定或当前网络连不上它的下载节点。",
                "没有保存不完整的文件，请稍后点击重试。",
                http_status=504,
                retryable=True,
            ) from None
        raise ServiceError(
            "download_network",
            "下载时网络连接断了",
            "还没有开始接收文件，就连接不上 GitHub 的下载服务器了。",
            "请检查网络后点击重试。",
            http_status=502,
            retryable=True,
        ) from None

    def _download_http_error(self, exc: HTTPError) -> ServiceError:
        status = exc.code
        if status == 404:
            return ServiceError(
                "download_not_found",
                "这个安装包已经无法下载",
                "GitHub 上找不到这个安装包了，可能作者刚删除了这个版本，或把它替换成了别的文件。",
                "请关闭后重新查询，换一个版本再试。",
                http_status=404,
                retryable=False,
            )
        if status in (403, 429):
            return ServiceError(
                "download_rate_limited",
                "GitHub 暂时限制了下载",
                "短时间内的下载请求太多，GitHub 暂时拒绝了这次下载。",
                "请等待几分钟后点击重试。",
                http_status=429,
                retryable=True,
            )
        if status >= 500:
            return ServiceError(
                "download_upstream",
                "GitHub 的下载服务暂时不稳定",
                f"下载服务器返回了临时错误（状态码 {status}）。",
                "请稍后点击重试。",
                http_status=502,
                retryable=True,
            )
        return ServiceError(
            "download_failed",
            "下载没有成功",
            f"GitHub 的下载服务器返回了状态码 {status}。",
            "请稍后点击重试。",
            http_status=502,
            retryable=True,
        )
