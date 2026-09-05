from __future__ import annotations

import sys
import time
from pathlib import Path

from app.allowlist_export import export_account_allowlist
from app.application import build_application
from app.config.loader import load_config
from app.lifecycle import LifecycleState
from app.presentation.banner import render_banner
from app.presentation.console import ConsolePresenter
from app.state.account import AccountStore
from app.state.home import ApplicationHome
from channels.eim.client import (
    SUPPORTED_CLIENT_VERSION,
    active_client,
    supports_client_version,
)
from channels.eim.errors import EimUnavailableError
from channels.eim.errors import EimSessionError
from channels.eim.session import EimSession
from channels.eim.stream import EimMessageSource
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.sender import EimOutboundSender
from core.errors import AIError
from history.eim.directory import ConversationDirectory
from history.eim.provider import EimLocalHistoryProvider
from history.providers import CompositeHistoryProvider, InMemoryHistoryProvider
from observability.logger import EventLogger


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
    initial_config = load_config(settings_path, home=home.root)
    print(render_banner())
    print(f"版本：{initial_config.version} | 模型：{initial_config.active_model}")

    client = _wait_for_login(interactive=sys.stdin.isatty())
    if client is None:
        return 1
    if not supports_client_version(client.version):
        print(f"当前 E 家版本 {client.version or '未知'} 尚未适配；已验证版本为 {SUPPORTED_CLIENT_VERSION}。")
        return 1
    print(f"[启动检查] 南航 E 家客户端连接成功 | PID：{client.pid} | 版本：{client.version}")

    directory = ConversationDirectory(account_root)
    try:
        account_name, account_id, conversations, _employees, member_names = directory.load_context()
    except Exception as exc:
        print(f"账号信息读取失败：{exc}")
        return 1
    workspace = AccountStore(home.root).bind(
        account_id,
        account_name,
        client_version=client.version or SUPPORTED_CLIENT_VERSION,
    )
    first_account_start = home.initialize_account(workspace)
    presenter = ConsolePresenter(conversations, member_names)
    presenter.account_bound(account_name, str(account_id), workspace)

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

    config = load_config(settings_path, home=home.root, account_id=str(account_id))
    correlation = OutboundCorrelation()
    session = EimSession(
        client.pid,
        account_root=directory.account_root,
        current_account_id=account_id,
    )
    source = EimMessageSource(
        session,
        bot_name=account_name,
        current_account_id=account_id,
        correlation=correlation,
        status_handler=presenter.channel_status,
        message_observer=presenter.message,
    )
    sender = EimOutboundSender(session, correlation=correlation)
    recent = InMemoryHistoryProvider()
    history = CompositeHistoryProvider(EimLocalHistoryProvider(account_root), recent)
    home.logs_dir.mkdir(parents=True, exist_ok=True)
    logger = EventLogger(home.logs_dir / f"{account_id}.ndjson")
    application = build_application(
        config,
        inbound_source=source,
        channel_session=session,
        sender=sender,
        history=history,
        logger=logger,
        activity=presenter.activity,
    )
    exit_code = 0
    try:
        presenter.runtime_connecting()
        application.start(activate=False)
        ready_deadline = time.monotonic() + 60.0
        while not session.ready():
            if not session.online():
                application.disconnect(session.stop_reason or "南航 E 家消息会话启动失败")
                exit_code = 1
                break
            if time.monotonic() >= ready_deadline:
                application.disconnect("实时消息会话启动超时")
                exit_code = 1
                break
            time.sleep(0.2)
        if exit_code:
            return exit_code

        presenter.channel_status({"event": "session_ready"})
        try:
            application.runtime.ai.health_check(model=config.active_model)
        except AIError as exc:
            print(f"[启动检查] AI API 端点检查失败：{exc}")
            application.disconnect(f"AI API 端点检查失败：{exc}")
            exit_code = 1
            return exit_code
        print(f"[启动检查] AI API 端点可达 | 模型：{config.active_model}")

        backlog = application.runtime.delivery.backlog()
        if backlog:
            print(f"[启动检查] 检测到 {len(backlog)} 条遗留普通消息；定时任务记录不会被清除。")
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
        health_check_at = 0.0
        schedule_check_at = 0.0
        while True:
            state = application.refresh()
            if state == LifecycleState.DISCONNECTED:
                break
            if state == LifecycleState.WAITING_FOR_EIM and time.monotonic() >= ready_deadline:
                application.disconnect("实时消息会话启动超时")
                exit_code = 1
                break
            if time.monotonic() >= health_check_at:
                health_check_at = time.monotonic() + 2.0
                reason = _session_stop_reason(client.pid, str(account_id), directory)
                if reason:
                    application.disconnect(reason)
                    break
            if time.monotonic() >= schedule_check_at:
                schedule_check_at = time.monotonic() + 1.0
                application.runtime.run_scheduled()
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


def _wait_for_login(*, interactive: bool):
    while True:
        try:
            return active_client()
        except EimUnavailableError:
            if not interactive:
                print("南航 E 家尚未登录。")
                return None
            try:
                input("南航 E 家尚未登录，请登录后按回车继续：")
            except EOFError:
                return None


def _confirm_clear_backlog(*, interactive: bool) -> bool:
    if not interactive:
        return False
    try:
        answer = input("是否清除这些遗留普通消息？[Y/n]（Y=清除，N=保留并在启动后发送） ").strip().lower()
    except EOFError:
        return False
    return answer in {"", "y", "yes", "是"}


def _session_stop_reason(initial_pid: int, account_id: str, directory: ConversationDirectory) -> str:
    try:
        current = active_client()
        _name, current_account_id = directory.identity()
    except (EimUnavailableError, OSError, RuntimeError):
        return "检测到南航 E 家已退出登录"
    if current.pid != initial_pid:
        return "检测到南航 E 家客户端已重新启动"
    if str(current_account_id) != account_id:
        return "检测到南航 E 家账号已切换"
    return ""
