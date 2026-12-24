from __future__ import annotations

import sys
import time
from pathlib import Path
from threading import Event

from app.allowlist_export import export_account_allowlist
from app.application import build_application
from app.config.loader import load_config
from app.lifecycle import LifecycleState
from app.presentation.banner import render_banner
from app.presentation.console import ConsolePresenter
from app.state.account import AccountStore
from app.state.home import ApplicationHome
from channels.eim.client import (
    SUPPORTED_CLIENT_VERSIONS,
    active_client,
    detect_client,
    require_client_session,
    supports_client_version,
)
from channels.eim.errors import EimUnavailableError
from channels.eim.errors import EimSessionError
from channels.eim.session import EimSession
from channels.eim.stream import EimMessageSource
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.sender import EimOutboundSender
from core.contracts import ConversationKey, RuntimeEvent
from core.errors import AIError
from history.authentication import CloudAuthenticationService, CloudAuthenticationStore
from history.eim.directory import ConversationDirectory
from history.eim.errors import HistoryError
from history.eim.provider import EimCloudHistoryProvider
from observability.logger import EventLogger
from observability.events import RuntimeEventHub
from universal_query.roster import CrewRosterError, DEFAULT_ROSTER_SOURCE, sync_crew_roster


def run_bot(
    settings_path: Path | None,
    home_path: Path,
    account_root: Path | None,
    *,
    export_only: bool = False,
) -> int:
    home = ApplicationHome(home_path)
    if settings_path is None:
        home.initialize_settings()
    home.initialize_models()
    initial_config = load_config(settings_path, home=home.root)
    print(render_banner())
    print(f"版本：{initial_config.version} | 模型：{initial_config.active_model}")
    if initial_config.runtime.universal_query_enabled:
        try:
            roster_result = sync_crew_roster(
                DEFAULT_ROSTER_SOURCE,
                initial_config.runtime.crew_roster_path,
            )
            print(f"[启动检查] 机组花名册已同步 | 映射：{roster_result.entry_count} 条")
        except CrewRosterError as exc:
            fallback = "；将继续使用上次映射。" if initial_config.runtime.crew_roster_path.is_file() else "；姓名查询暂不可用。"
            print(f"[启动检查] 机组花名册同步失败：{exc}{fallback}")

    interactive = sys.stdin.isatty()
    client = _wait_for_supported_client(interactive=interactive)
    if client is None:
        return 1
    client = _wait_for_client_session(client, interactive=interactive)
    if client is None:
        return 1

    directory = ConversationDirectory(account_root)
    while True:
        try:
            identity, conversations, employees, member_names = directory.load_context()
            break
        except Exception as exc:
            if not _retry_startup("E 家账号识别", str(exc), interactive=interactive):
                return 1
            client = _wait_for_supported_client(interactive=interactive)
            if client is None:
                return 1
            client = _wait_for_client_session(client, interactive=interactive)
            if client is None:
                return 1
    print(
        "[启动检查] 南航 E 家账号登录成功 | "
        f"账号：{identity.display_name}（工作区 {identity.workspace_id}，协议用户 {identity.protocol_user_id}）"
    )
    workspace = AccountStore(home.root).bind(
        identity.workspace_id,
        identity.display_name,
        client_version=client.version,
    )
    first_account_start = home.initialize_account(workspace)
    presenter = ConsolePresenter(conversations, member_names)
    presenter.account_bound(identity.display_name, identity.workspace_id, workspace)

    should_export = export_only
    if first_account_start and not export_only and sys.stdin.isatty():
        answer = input("是否导出当前账号的个人和群聊列表？[Y/n] ").strip().lower()
        should_export = answer not in {"n", "no", "否"}
    if should_export:
        personal_count, group_count = export_account_allowlist(workspace, conversations)
        print(f"会话列表已更新：{workspace.allowlist_path}")
        print(f"个人会话：{personal_count} 个；群聊：{group_count} 个")
        if first_account_start and not export_only and sys.stdin.isatty():
            input("请把需要使用机器人的会话 enabled 改为 true，保存后按回车继续：")
    if export_only:
        return 0

    config = load_config(settings_path, home=home.root, account_id=identity.workspace_id)

    authentication_path = workspace.cloud_authentication_path(client.session_id)
    had_authentication = authentication_path.is_file()
    print(
        "[启动检查] 正在读取当前账号的云端历史认证。"
        if had_authentication
        else "[启动检查] 当前账号缺少云端历史认证，正在等待 E 家产生历史请求以完成一次捕获。"
    )
    try:
        authentication_result = CloudAuthenticationService(
            CloudAuthenticationStore(authentication_path, identity.workspace_id),
        ).acquire(Event())
    except (HistoryError, InterruptedError) as exc:
        print(f"[启动检查] 云端历史认证失败：{exc}")
        return 1
    print(
        "[启动检查] 云端历史认证捕获并保存成功。"
        if authentication_result.captured
        else "[启动检查] 已复用当前账号保存的云端历史认证。"
    )
    if authentication_result.captured:
        client = _wait_for_supported_client(interactive=interactive)
        if client is None:
            return 1
        client = _wait_for_client_session(client, interactive=interactive)
        if client is None:
            return 1
        refreshed_identity, conversations, employees, member_names = directory.load_context()
        if refreshed_identity.workspace_id != identity.workspace_id:
            print("[启动检查] 捕获历史认证期间当前账号发生变化，请重新启动机器人。")
            return 1
        identity = refreshed_identity
        print(f"[启动检查] 捕获后已重新确认南航 E 家客户端与账号 | PID：{client.pid}")

    history = EimCloudHistoryProvider(
        identity,
        conversations,
        employees,
        member_names,
        authentication_result.authentication,
    )
    home.logs_dir.mkdir(parents=True, exist_ok=True)
    logger = EventLogger(home.logs_dir / f"{identity.workspace_id}.ndjson")
    event_sink = RuntimeEventHub((logger, presenter))

    def build_channel_application(pid: int, client_version: str, client_sha256: str):
        correlation = OutboundCorrelation()
        session = EimSession(
            pid,
            client_version=client_version,
            client_sha256=client_sha256,
            account_root=directory.account_root,
            protocol_user_id=identity.protocol_user_id,
        )
        source = EimMessageSource(
            session,
            bot_name=identity.display_name,
            protocol_user_id=identity.protocol_user_id,
            employees=employees,
            member_names=member_names,
            correlation=correlation,
            event_sink=event_sink,
        )
        sender = EimOutboundSender(session, correlation=correlation)
        application = build_application(
            config,
            inbound_source=source,
            channel_session=session,
            sender=sender,
            history=history,
            event_sink=event_sink,
            conversation_names={
                f"{item.conversation_type}:{item.conversation_id}": item.conversation_title
                for item in conversations
            },
            mirror_conversation=ConversationKey("personal", identity.protocol_user_id),
            bot_name=identity.display_name,
            bot_user_id=identity.protocol_user_id,
        )
        return session, application

    session, application = build_channel_application(client.pid, client.version, client.file_sha256)
    exit_code = 0
    try:
        while True:
            presenter.runtime_connecting()
            failure = ""
            try:
                application.start(activate=False)
                failure = _wait_for_eim_ready(session, timeout=60.0)
            except EimSessionError as exc:
                failure = str(exc)
            if not failure:
                break
            application.close(failure)
            if not _retry_startup("南航 E 家收发通道", failure, interactive=interactive):
                exit_code = 1
                return exit_code
            client = _wait_for_supported_client(interactive=interactive)
            if client is None:
                exit_code = 1
                return exit_code
            client = _wait_for_client_session(client, interactive=interactive)
            if client is None:
                exit_code = 1
                return exit_code
            session, application = build_channel_application(client.pid, client.version, client.file_sha256)

        event_sink.publish(RuntimeEvent("channel_status", state="session_ready", data={"event": "session_ready"}))
        ai_available = True
        ai_reason = ""
        if config.policy.ai_enabled:
            try:
                application.runtime.ai.health_check(model=config.active_model)
            except AIError as exc:
                ai_available = False
                ai_reason = str(exc)
                print(f"[启动检查] AI 功能不可用：{ai_reason}；机器人仍将继续运行。")
        else:
            print("[启动检查] AI 功能已关闭；菜单、万能查询和历史功能仍可用。")
        if hasattr(application.runtime, "set_ai_availability"):
            application.runtime.set_ai_availability(ai_available, ai_reason)
        if ai_available:
            print(f"[启动检查] AI API 端点可达 | 模型：{config.active_model}")

        backlog = application.runtime.delivery.backlog()
        if backlog:
            print(f"[启动检查] 检测到 {len(backlog)} 条遗留消息。")
            if _confirm_clear_backlog(interactive=sys.stdin.isatty()):
                removed = application.runtime.delivery.clear_backlog()
                print(f"[启动检查] 已清除 {removed} 条遗留普通消息。")
            else:
                print("[启动检查] 保留遗留普通消息，机器人就绪后按队列顺序发送。")
        if not application.activate():
            application.disconnect("消息会话尚未就绪，拒绝激活机器人")
            exit_code = 1
            return exit_code
        application.runtime.flush()
        presenter.runtime_online(config.active_model)
        presenter.allowlist_summary(config.policy)
        presenter.startup_checked(ai_available)
        health_check_at = 0.0
        while True:
            state = application.refresh()
            if state == LifecycleState.DISCONNECTED:
                break
            if time.monotonic() >= health_check_at:
                health_check_at = time.monotonic() + 2.0
                reason = _session_stop_reason(client.pid)
                if reason:
                    application.disconnect(reason)
                    break
            time.sleep(0.2)
    except KeyboardInterrupt:
        application.close("收到终端停止信号")
    except EimSessionError as exc:
        application.disconnect(str(exc))
        exit_code = 1
    finally:
        application.close("机器人已正常停止")
        presenter.lifecycle_stopped(application.lifecycle.stop_reason)
    return exit_code


def _wait_for_supported_client(*, interactive: bool):
    while True:
        try:
            client = detect_client()
        except EimUnavailableError as exc:
            if not _retry_startup("南航 E 家客户端检测", str(exc), interactive=interactive):
                return None
            continue
        if not supports_client_version(client.version, client.file_sha256):
            supported = "、".join(SUPPORTED_CLIENT_VERSIONS)
            reason = f"当前版本 {client.version or '未知'} 尚未适配，已验证版本为 {supported}"
            if not _retry_startup("南航 E 家客户端版本检测", reason, interactive=interactive):
                return None
            continue
        print(f"[启动检查] 南航 E 家客户端进程可达 | PID：{client.pid} | 版本：{client.version}")
        return client


def _wait_for_client_session(client, *, interactive: bool):
    while True:
        try:
            return require_client_session(client)
        except EimUnavailableError as exc:
            if not _retry_startup("南航 E 家登录检测", str(exc), interactive=interactive):
                return None
            client = _wait_for_supported_client(interactive=interactive)
            if client is None:
                return None


def _retry_startup(stage: str, reason: str, *, interactive: bool) -> bool:
    print(f"[启动检查] {stage}失败：{reason}")
    if not interactive:
        return False
    try:
        answer = input("按 Enter 重新检测，输入 Q 退出：").strip().lower()
    except EOFError:
        return False
    return answer not in {"q", "quit", "退出"}


def _wait_for_eim_ready(session: EimSession, *, timeout: float) -> str:
    deadline = time.monotonic() + max(0.1, float(timeout))
    while not session.ready():
        if not session.online():
            return session.stop_reason or "E 家消息会话启动失败"
        if time.monotonic() >= deadline:
            return "实时消息会话启动超时"
        time.sleep(0.2)
    return ""


def _confirm_clear_backlog(*, interactive: bool) -> bool:
    if not interactive:
        return False
    try:
        answer = input("是否清除这些遗留普通消息？[Y/n]（Y=清除，N=保留并在启动后发送） ").strip().lower()
    except EOFError:
        return False
    return answer in {"", "y", "yes", "是"}


def _session_stop_reason(initial_pid: int) -> str:
    try:
        current = active_client()
    except (EimUnavailableError, OSError, RuntimeError):
        return "检测到南航 E 家已退出登录"
    if current.pid != initial_pid:
        return "检测到南航 E 家客户端已重新启动"
    return ""
