"""Export normalized eIM cloud history from a current-login capture.

This mitmdump addon is disabled unless EIM_HISTORY_OUTPUT is set. It recovers
authentication from an offline capture in memory, enumerates current personal
and group sessions from read-only SQLite snapshots, and calls only the two
confirmed history-query endpoints. Sensitive output is accepted only outside
the repository or under its Git-ignored research-output directory.
"""

import base64
import hashlib
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from urllib.error import HTTPError, URLError
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from eim_cloud_protocol import (
    BASE_URL,
    configured_public_key,
    decode_content,
    decode_form,
    fresh_random_string,
    recover_authentication,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[5]
RESEARCH_OUTPUT_ROOT = (REPOSITORY_ROOT / "research-output").resolve()
LOCAL_TIMEZONE = timezone(timedelta(hours=8))
LOGIN_TEXT_BASE64 = "55m75b2V"


class LoggedOutError(RuntimeError):
    pass


class LoginChangedError(RuntimeError):
    pass


def sensitive_output_path_allowed(path):
    if path == REPOSITORY_ROOT:
        return False
    if REPOSITORY_ROOT not in path.parents:
        return True
    return path == RESEARCH_OUTPUT_ROOT or RESEARCH_OUTPUT_ROOT in path.parents


def assert_eim_logged_in():
    command = (
        "$p=Get-Process -Name eIM -ErrorAction SilentlyContinue;"
        f"$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{LOGIN_TEXT_BASE64}'));"
        "if($null -eq $p -or $p.MainWindowTitle.Contains($t)){exit 2}"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise LoggedOutError("eIM is logged out")


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def encrypt_request(plaintext, random_string):
    padding = 16 - len(plaintext) % 16
    padded = plaintext + bytes([padding]) * padding
    encryptor = Cipher(algorithms.AES(random_string), modes.ECB()).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def decrypt_response(value, random_string):
    ciphertext = base64.b64decode(value, validate=True)
    key = hashlib.md5(random_string).digest()
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    padding = padded[-1]
    if padding < 1 or padding > 16 or padded[-padding:] != bytes([padding]) * padding:
        raise ValueError("invalid response PKCS#7 padding")
    return padded[:-padding]


class CloudClient:
    def __init__(self, authentication, user_agent):
        self.authentication = authentication
        self.user_agent = user_agent
        self.public_key = configured_public_key()

    def post_once(self, endpoint, payload):
        assert_eim_logged_in()
        business = compact_json(payload)
        random_string = fresh_random_string()
        auth = compact_json(self.authentication).encode("utf-8")
        form = {
            "data": base64.b64encode(encrypt_request(auth, random_string)).decode("ascii"),
            "sign": base64.b64encode(
                self.public_key.encrypt(random_string, rsa_padding.PKCS1v15())
            ).decode("ascii"),
            "jsonData": business,
            "signature": hashlib.sha256(business.encode("utf-8") + random_string).hexdigest(),
        }
        body = urllib.parse.urlencode(form).encode("ascii")
        request = urllib.request.Request(
            BASE_URL + endpoint,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": self.user_agent,
                "Accept-Language": "zh-CN,zh;q=0.9",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            envelope = json.loads(response.read().decode("utf-8"))
        if envelope.get("intRes") != 0 or not envelope.get("objRes"):
            message = str(envelope.get("msgRes") or "")
            if any(
                marker in message.lower()
                for marker in ("device", "token", "login", "设备", "登录", "认证")
            ):
                raise LoginChangedError("the current cloud authentication is no longer valid")
            raise RuntimeError(
                f"{endpoint} failed: intRes={envelope.get('intRes')} msgRes={envelope.get('msgRes')}"
            )
        return json.loads(decrypt_response(envelope["objRes"], random_string))

    def post(self, endpoint, payload):
        attempts = 4
        for attempt in range(1, attempts + 1):
            try:
                result = self.post_once(endpoint, payload)
                time.sleep(0.1)
                return result
            except HTTPError as error:
                if error.code == 401:
                    raise LoggedOutError("cloud history request returned HTTP 401") from error
                if error.code not in {429, 502, 503, 504} or attempt == attempts:
                    raise
            except (URLError, TimeoutError, ConnectionError):
                if attempt == attempts:
                    raise
            print(
                "EIM_HISTORY_RETRY "
                + compact_json(
                    {
                        "endpoint": endpoint,
                        "attempt": attempt + 1,
                        "max_attempts": attempts,
                    }
                ),
                flush=True,
            )
            time.sleep(2 ** (attempt - 1))


def load_local_context(path):
    with Path(path).open(encoding="utf-8") as stream:
        context = json.load(stream)
    return (
        str(context["account_username"]),
        int(context["current_user_id"]),
        context["employees"],
        context["group_names"],
        context["sessions"],
    )


def index_payload(session, current_user_id, cursor, size):
    is_group = session["session_type"] == 1
    other_user = int(session["sid"]) if not is_group else 0
    return {
        "groupId": session["sid"] if is_group else "0",
        "roleId": session["role_id"],
        "roleType": session["role_type"],
        "sessionTime": cursor,
        "sessionType": session["session_type"],
        "size": size,
        "userId": current_user_id,
        "userIdMax": max(current_user_id, other_user) if not is_group else 0,
        "userIdMin": min(current_user_id, other_user) if not is_group else 0,
    }


def detail_payload(session, current_user_id, indexes):
    return {
        "dwDstUserId": current_user_id,
        "msgParams": [
            {"msgId": str(item["msgId"]), "msgTime": int(item["msgTime"])}
            for item in indexes
        ],
        "receiverRoleId": session["role_id"],
        "receiverRoleType": session["role_type"],
    }


def normalized_record(record, session, employees, group_names):
    sender_id = str(record["dwSrcUserId"])
    is_group = session["session_type"] == 1
    sender_name = group_names.get(session["sid"], {}).get(sender_id, "") if is_group else ""
    if not sender_name:
        sender_name = employees.get(sender_id, "")
    text = decode_content(record)
    return {
        "conversation_type": "group" if is_group else "personal",
        "conversation_id": session["sid"],
        "conversation_title": session["title"],
        "sender_id": sender_id,
        "sender_name": sender_name,
        "sent_at": datetime.fromtimestamp(record["dwSendTime"], LOCAL_TIMEZONE).isoformat(),
        "message_id": str(record["dwMsgId"]),
        "message_type": record["cmsgType"],
        "text": text or "",
    }


class CloudHistoryExporter:
    def __init__(self):
        self.output = os.environ.get("EIM_HISTORY_OUTPUT")
        self.context = os.environ.get("EIM_HISTORY_CONTEXT")
        self.conversation_id = os.environ.get("EIM_HISTORY_CONVERSATION_ID")
        self.conversation_title = os.environ.get("EIM_HISTORY_CONVERSATION_TITLE")
        self.page_size = int(os.environ.get("EIM_HISTORY_PAGE_SIZE", "15"))
        self.detail_batch_size = int(os.environ.get("EIM_HISTORY_DETAIL_BATCH_SIZE", "20"))
        self.max_pages = int(os.environ.get("EIM_HISTORY_MAX_PAGES", "0"))
        self.latest_auth = None
        self.user_agent = "Mozilla/5.0"

    def response(self, flow):
        if not self.output:
            return
        form = decode_form(flow.request.get_text(strict=False) or "")
        required = {"data", "sign", "jsonData", "signature"}
        if not required.issubset(form):
            return
        authentication = recover_authentication(form)
        if authentication is not None:
            self.latest_auth = authentication
            self.user_agent = flow.request.headers.get("User-Agent", self.user_agent)

    def selected_sessions(self, sessions):
        selected = sessions
        if self.conversation_id:
            selected = [item for item in selected if item["sid"] == self.conversation_id]
        if self.conversation_title:
            selected = [item for item in selected if item["title"] == self.conversation_title]
        return selected

    def export_session(
        self,
        output,
        client,
        session,
        current_user_id,
        employees,
        group_names,
        session_position,
        selected_sessions,
    ):
        cursor = 0
        boundary_ids = set()
        seen_ids = set()
        page_count = 0
        exported = 0
        missing_details = 0
        duplicate_indexes = 0
        duplicate_details = 0
        end = False

        while not end and (self.max_pages == 0 or page_count < self.max_pages):
            requested_size = self.page_size + len(boundary_ids)
            index_page = client.post(
                "queryMsgSession",
                index_payload(session, current_user_id, cursor, requested_size),
            )
            indexes = index_page.get("msgDetails") or []
            new_index_by_id = {}
            for item in indexes:
                message_id = str(item["msgId"])
                if message_id in seen_ids:
                    duplicate_indexes += 1
                    continue
                if message_id in new_index_by_id:
                    duplicate_indexes += 1
                    continue
                new_index_by_id[message_id] = item
            new_indexes = list(new_index_by_id.values())
            details = []
            if new_indexes:
                for offset in range(0, len(new_indexes), self.detail_batch_size):
                    batch = new_indexes[offset : offset + self.detail_batch_size]
                    batch_details = client.post(
                        "queryRoamingDetail",
                        detail_payload(session, current_user_id, batch),
                    )
                    if not isinstance(batch_details, list):
                        raise RuntimeError("queryRoamingDetail response is not an array")
                    expected_ids = {str(item["msgId"]) for item in batch}
                    unique_batch_details = {}
                    for item in batch_details:
                        message_id = str(item["dwMsgId"])
                        if message_id in unique_batch_details:
                            duplicate_details += 1
                            continue
                        unique_batch_details[message_id] = item
                    if set(unique_batch_details) != expected_ids:
                        raise RuntimeError(
                            "queryRoamingDetail did not return exactly the requested messages"
                        )
                    details.extend(unique_batch_details.values())
            returned_ids = {str(item["dwMsgId"]) for item in details}
            missing_details += len(new_indexes) - len(returned_ids)
            for record in details:
                message_id = str(record["dwMsgId"])
                if message_id in seen_ids:
                    continue
                output.write(
                    compact_json(normalized_record(record, session, employees, group_names)) + "\n"
                )
                seen_ids.add(message_id)
                exported += 1
            for item in new_indexes:
                seen_ids.add(str(item["msgId"]))

            page_count += 1
            end = bool(index_page.get("end"))
            output.flush()
            print(
                "EIM_HISTORY_PAGE "
                + compact_json(
                    {
                        "session": session_position,
                        "selected_sessions": selected_sessions,
                        "page": page_count,
                        "messages": exported,
                        "duplicate_indexes": duplicate_indexes,
                        "duplicate_details": duplicate_details,
                        "end": end,
                    }
                ),
                flush=True,
            )
            if end or not indexes:
                break
            next_cursor = min(int(item["msgTime"]) for item in indexes)
            if cursor and next_cursor > cursor:
                raise RuntimeError("queryMsgSession cursor moved forward")
            if next_cursor < cursor or cursor == 0:
                cursor = next_cursor
                boundary_ids = {
                    str(item["msgId"])
                    for item in indexes
                    if int(item["msgTime"]) == cursor
                }
            else:
                previous_count = len(boundary_ids)
                boundary_ids.update(
                    str(item["msgId"])
                    for item in indexes
                    if int(item["msgTime"]) == cursor
                )
                if len(boundary_ids) == previous_count:
                    raise RuntimeError("queryMsgSession pagination stalled at an inclusive boundary")
            time.sleep(0.05)

        return {
            "conversation_type": "group" if session["session_type"] == 1 else "personal",
            "pages": page_count,
            "messages": exported,
            "missing_details": missing_details,
            "duplicate_indexes": duplicate_indexes,
            "duplicate_details": duplicate_details,
            "end": end,
        }

    def done(self):
        try:
            self.export()
        except LoggedOutError:
            print(
                "EIM_HISTORY_EXPORT " + compact_json({"status": "logged_out"}),
                flush=True,
            )
        except LoginChangedError:
            print(
                "EIM_HISTORY_EXPORT " + compact_json({"status": "login_changed"}),
                flush=True,
            )
        except Exception as error:
            print(
                "EIM_HISTORY_EXPORT "
                + compact_json(
                    {
                        "status": "failed",
                        "error_type": type(error).__name__,
                        "error": str(error),
                    }
                ),
                flush=True,
            )

    def export(self):
        if not self.output:
            print("EIM_HISTORY_EXPORT " + compact_json({"status": "disabled"}))
            return
        if self.latest_auth is None:
            raise RuntimeError("no recoverable authentication object found in capture")
        if not self.context:
            raise RuntimeError("EIM_HISTORY_CONTEXT is required")
        if self.page_size < 1 or self.page_size > 100:
            raise RuntimeError("EIM_HISTORY_PAGE_SIZE must be between 1 and 100")
        if self.detail_batch_size < 1 or self.detail_batch_size > 35:
            raise RuntimeError("EIM_HISTORY_DETAIL_BATCH_SIZE must be between 1 and 35")
        if self.max_pages < 0:
            raise RuntimeError("EIM_HISTORY_MAX_PAGES cannot be negative")

        output_path = Path(self.output).resolve()
        if not sensitive_output_path_allowed(output_path):
            raise RuntimeError(
                "sensitive history output inside the repository must be under research-output"
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)

        account_username, current_user_id, employees, group_names, sessions = load_local_context(
            self.context
        )
        if str(self.latest_auth.get("username", "")) != account_username:
            raise RuntimeError(
                "capture authentication does not match the current account; "
                "capture fresh traffic after switching accounts"
            )
        selected = self.selected_sessions(sessions)
        if not selected:
            raise RuntimeError("no local personal/group session matched the requested filter")

        client = CloudClient(self.latest_auth, self.user_agent)
        summaries = []
        failures = []
        consecutive_failures = 0
        with output_path.open("x", encoding="utf-8", newline="\n") as output:
            for position, session in enumerate(selected, start=1):
                try:
                    summary = self.export_session(
                        output,
                        client,
                        session,
                        current_user_id,
                        employees,
                        group_names,
                        position,
                        len(selected),
                    )
                    summary["conversation_id"] = session["sid"]
                    summary["role_id"] = session["role_id"]
                    summaries.append(summary)
                    consecutive_failures = 0
                    progress_status = "completed" if summary["end"] else "limited"
                except LoggedOutError:
                    raise
                except LoginChangedError:
                    raise
                except Exception as error:
                    failures.append(
                        {
                            "conversation_id": session["sid"],
                            "role_id": session["role_id"],
                            "conversation_type": (
                                "group" if session["session_type"] == 1 else "personal"
                            ),
                            "error": f"{type(error).__name__}: {error}",
                        }
                    )
                    consecutive_failures += 1
                    progress_status = "failed"
                    if consecutive_failures >= 3:
                        print(
                            "EIM_HISTORY_PROGRESS "
                            + compact_json(
                                {
                                    "processed_sessions": position,
                                    "selected_sessions": len(selected),
                                    "status": progress_status,
                                    "consecutive_failures": consecutive_failures,
                                }
                            ),
                            flush=True,
                        )
                        break
                output.flush()
                print(
                    "EIM_HISTORY_PROGRESS "
                    + compact_json(
                        {
                            "processed_sessions": position,
                            "selected_sessions": len(selected),
                            "status": progress_status,
                            "consecutive_failures": consecutive_failures,
                        }
                    ),
                    flush=True,
                )
        all_reached_end = len(summaries) == len(selected) and all(
            item["end"] for item in summaries
        )
        completed = all_reached_end and not failures
        intentionally_limited = (
            self.max_pages > 0
            and len(summaries) == len(selected)
            and not failures
            and not all_reached_end
        )
        status = "completed" if completed else "limited" if intentionally_limited else "partial"
        summary_path = Path(str(output_path) + ".summary.json")
        with summary_path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(
                {
                    "status": status,
                    "selected_sessions": len(selected),
                    "sessions": summaries,
                    "failures": failures,
                },
                stream,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            stream.write("\n")
        print(
            "EIM_HISTORY_EXPORT "
            + compact_json(
                {
                    "status": status,
                    "output": str(output_path),
                    "sessions": len(summaries),
                    "selected_sessions": len(selected),
                    "failed_sessions": len(failures),
                    "pages": sum(item["pages"] for item in summaries),
                    "messages": sum(item["messages"] for item in summaries),
                    "missing_details": sum(item["missing_details"] for item in summaries),
                    "duplicate_indexes": sum(
                        item["duplicate_indexes"] for item in summaries
                    ),
                    "duplicate_details": sum(
                        item["duplicate_details"] for item in summaries
                    ),
                    "all_reached_end": all_reached_end,
                    "conversation_types": {
                        kind: sum(1 for item in summaries if item["conversation_type"] == kind)
                        for kind in ("personal", "group")
                    },
                }
            )
        )


addons = [CloudHistoryExporter()]
