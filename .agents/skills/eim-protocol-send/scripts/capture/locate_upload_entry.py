"""只读定位图片上传高层入口候选，并可选旁路观察调用者。

维护性路线：不逆向 sign、不深钩上传网络层；先找出客户端
`eIMFragmentUploadFileAndImageTask` 相关函数入口，再在人工发图时看是谁调用它们。

模式：
  --locate         扫描字符串交叉引用与函数序言（默认，不发图）
  --watch-callers  对候选入口挂只读调用观察（需人工发图）
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import frida

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
SCRIPT = Path(__file__).with_name("locate_upload_entry.js")


def _pid(device: frida.core.Device) -> int:
    matches = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(matches) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(matches)} 个")
    return int(matches[0].pid)


def _research_output(path: Path | None, prefix: str) -> Path:
    output = (path or ROOT / "research-output" / f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}.json").resolve()
    research = (ROOT / "research-output").resolve()
    if research not in output.parents:
        raise SystemExit("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)
    return output


def _load_candidates(path: Path) -> list[str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get("candidate_entries")
    if not isinstance(entries, list) or not entries:
        # tolerate raw locate_result nested under records
        for record in payload.get("records") or []:
            if isinstance(record, dict) and record.get("event") == "locate_result":
                entries = record.get("candidate_entries")
                break
    if not isinstance(entries, list) or not entries:
        raise RuntimeError("定位结果中没有 candidate_entries")
    offsets: list[str] = []
    for item in entries:
        if isinstance(item, dict) and isinstance(item.get("offset"), str):
            offsets.append(item["offset"])
    if not offsets:
        raise RuntimeError("candidate_entries 缺少 offset")
    return offsets


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=["locate", "watch-callers"],
        default="locate",
        help="locate=字符串交叉引用；watch-callers=旁路观察候选函数调用者",
    )
    parser.add_argument("--duration", type=float, default=120.0, help="watch-callers 窗口秒数，默认 120")
    parser.add_argument(
        "--from-locate",
        type=Path,
        help="watch-callers 时读取的 locate JSON（默认用最近一次 research-output/upload-entry-locate-*.json）",
    )
    parser.add_argument(
        "--offsets",
        nargs="+",
        help="watch-callers 时直接指定 eIM.exe 偏移，例如 0x348b75 0x280060（优先于 --from-locate）",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.mode == "watch-callers" and args.duration <= 0:
        parser.error("--duration 必须大于零")

    device = frida.get_local_device()
    pid = _pid(device)
    watch_offsets: list[str] = []
    if args.mode == "watch-callers":
        if args.offsets:
            watch_offsets = [str(item) for item in args.offsets]
        else:
            locate_path = args.from_locate
            if locate_path is None:
                candidates = sorted((ROOT / "research-output").glob("upload-entry-locate-*.json"))
                if not candidates:
                    raise RuntimeError("没有找到 upload-entry-locate-*.json，请先跑 --mode locate")
                locate_path = candidates[-1]
            watch_offsets = _load_candidates(Path(locate_path).resolve())

    mode_token = "locate" if args.mode == "locate" else "watch_callers"
    source = (
        SCRIPT.read_text(encoding="utf-8")
        .replace("__MODE__", json.dumps(mode_token))
        .replace("__WATCH_OFFSETS__", json.dumps(watch_offsets))
    )
    prefix = "upload-entry-locate" if args.mode == "locate" else "upload-entry-watch"
    output = _research_output(args.output, prefix)

    session = device.attach(pid)
    script = session.create_script(source)
    records: list[dict[str, object]] = []
    errors: list[str] = []

    def on_message(message: dict[str, object], _data: bytes | None) -> None:
        if message.get("type") == "error":
            detail = str(message.get("stack") or message)
            errors.append(detail)
            print(json.dumps({"event": "frida_error", "detail": detail}, ensure_ascii=False), flush=True)
            return
        if message.get("type") != "send" or not isinstance(message.get("payload"), dict):
            return
        payload = {str(key): value for key, value in message["payload"].items()}
        records.append(payload)
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)

    script.on("message", on_message)
    started = datetime.now().isoformat(timespec="seconds")
    stopped_early = False
    try:
        script.load()
        print(
            json.dumps(
                {
                    "attached_pid": pid,
                    "mode": args.mode,
                    "watch_offsets": watch_offsets,
                    "started_at": started,
                    "probe": "locate_upload_entry",
                    "read_only": True,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            flush=True,
        )
        if args.mode == "watch-callers":
            print(
                json.dumps(
                    {
                        "instruction": "请在窗口内向私聊刘俊霖手动发送 1 张新图；探针只观察调用者，不自动发送",
                        "duration": args.duration,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            try:
                time.sleep(args.duration)
            except KeyboardInterrupt:
                stopped_early = True
                print(json.dumps({"event": "stopped_early"}, ensure_ascii=False), flush=True)
        else:
            # locate mode finishes after script emits; give it a moment for large scans
            time.sleep(0.5)
    finally:
        try:
            script.unload()
        finally:
            session.detach()

    locate_result = next((item for item in records if item.get("event") == "locate_result"), None)
    call_events = [item for item in records if item.get("event") == "upload_candidate_call"]
    result: dict[str, object] = {
        "status": "ok" if not errors else "error",
        "probe": "locate_upload_entry",
        "mode": args.mode,
        "attached_pid": pid,
        "started_at": started,
        "stopped_early": stopped_early,
        "record_count": len(records),
        "records": records,
        "errors": errors,
    }
    if locate_result is not None:
        result["candidate_entries"] = locate_result.get("candidate_entries")
        result["eim_base"] = locate_result.get("eim_base")
        result["results"] = locate_result.get("results")
    if args.mode == "watch-callers":
        result["watch_offsets"] = watch_offsets
        result["call_count"] = len(call_events)
        result["calls"] = call_events
        # summarize unique caller chains by entry offset + top frames
        summary: list[dict[str, object]] = []
        seen: set[str] = set()
        for item in call_events:
            frames = item.get("backtrace") if isinstance(item.get("backtrace"), list) else []
            top = []
            for frame in frames[:6]:
                if not isinstance(frame, dict):
                    continue
                module = frame.get("module") if isinstance(frame.get("module"), dict) else {}
                top.append(f"{module.get('name')}+{module.get('offset')}")
            key = f"{item.get('entry_offset')}|{'|'.join(top)}"
            if key in seen:
                continue
            seen.add(key)
            summary.append(
                {
                    "entry_offset": item.get("entry_offset"),
                    "caller": item.get("caller"),
                    "top_frames": top,
                    "at": item.get("at"),
                    "this_pointer": item.get("this_pointer"),
                    "arg0": item.get("arg0"),
                    "path_hits": item.get("path_hits"),
                    "arg0_qstring": item.get("arg0_qstring"),
                    "arg1_qstring": item.get("arg1_qstring"),
                }
            )
        result["caller_summary"] = summary
        result["path_hit_count"] = sum(
            1
            for item in call_events
            if isinstance(item.get("path_hits"), list) and item["path_hits"]
        )

    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary_print: dict[str, object] = {"output": str(output), "record_count": len(records), "error_count": len(errors)}
    if locate_result is not None:
        summary_print["candidate_entry_count"] = len(locate_result.get("candidate_entries") or [])
    if args.mode == "watch-callers":
        summary_print["call_count"] = len(call_events)
        summary_print["unique_caller_chains"] = len(result.get("caller_summary") or [])
        summary_print["path_hit_count"] = result.get("path_hit_count")
    print(json.dumps(summary_print, ensure_ascii=False), flush=True)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
