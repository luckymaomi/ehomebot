"""休假叫法只归一到当前云端选项，绝不凭别名构造不存在的类型。"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import re
import unicodedata

from .client import UniversalQueryError
from .formatter import format_lock_options


_ALIASES = {
    "ALV_FD": (
        "公休", "公休假", "年假公休", "年假公休假", "飞行员公休", "飞行员公休订座", "飞行员公休(订座)",
        "ALV-年假(公休假)", "ALV-年假(ALV_FD-飞行员公休(订座))",
    ),
    "RECU_LVE": ("疗养", "疗养假", "健康疗养", "健康疗养假"),
    "CHILD_LVE": ("育儿", "育儿假"),
    "MAT_FA_LVE": ("陪产", "陪产假"),
}


def _key(value: object) -> str:
    return re.sub(r"[\s()（）]", "", unicodedata.normalize("NFKC", str(value or ""))).casefold()


def _names(option: Mapping[str, object]) -> set[str]:
    value = str(option.get("value") or "").strip()
    names = {_key(value), _key(option.get("label")), _key(option.get("displayLabel"))}
    names.update(_key(f"{value}-{option.get(field) or ''}") for field in ("label", "displayLabel"))
    names.update(_key(alias) for alias in _ALIASES.get(value, ()))
    return names - {""}


def extract_lock_type(
    options: Iterable[Mapping[str, object]], text: str,
) -> tuple[Mapping[str, object], str, str]:
    """Find one actual type anywhere; return the surrounding text for validation."""
    options = list(options)
    aliases = {_key(alias): code for code, items in _ALIASES.items() for alias in items}
    # Retain source positions while matching names with optional whitespace and
    # parentheses. The span is removed from the original text, preserving notes.
    characters, positions = [], []
    for index, character in enumerate(text):
        for normalized in _key(character):
            characters.append(normalized)
            positions.append(index)
    target = "".join(characters)
    if target in aliases or any(target in _names(option) for option in options):
        return resolve_lock_type(options, text), "", ""
    matches = []
    for option in options:
        code = str(option.get("value") or "").strip()
        if not code:
            continue
        for name in _names(option):
            if name in aliases and aliases[name] != code:
                continue
            for match in re.finditer(re.escape(name), target):
                begin, end = positions[match.start()], positions[match.end() - 1] + 1
                if name[0].isascii() and name[0].isalnum() and begin and re.match(r"[a-zA-Z0-9_]", text[begin - 1]):
                    continue
                if name[-1].isascii() and name[-1].isalnum() and end < len(text) and re.match(r"[a-zA-Z0-9_]", text[end]):
                    continue
                matches.append((match.start(), match.end(), code, option))
    matches = [item for item in matches if not any(
        other[0] <= item[0] and item[1] <= other[1] and other[1] - other[0] > item[1] - item[0]
        for other in matches
    )]
    if not matches:
        return resolve_lock_type(options, text), "", ""
    if len({item[2] for item in matches}) != 1:
        raise UniversalQueryError("识别到多个不同的锁班类型，请保留一个类型；备注内容请用“备注：”标明。")
    selected = [option for option in options if str(option.get("value") or "").strip() == matches[0][2]]
    if len(selected) != 1:
        raise UniversalQueryError(f"未找到唯一的锁班类型“{text}”。\n\n{format_lock_options(options)}")
    first = min(item[0] for item in matches)
    last = max(item[1] for item in matches)
    # Separate repeated equivalent names may have meaningful text between them.
    between = list(text[positions[first]:positions[last - 1] + 1])
    for begin, end, _code, _option in matches:
        for index in range(positions[begin], positions[end - 1] + 1):
            between[index - positions[first]] = " "
    return matches[0][3], text[:positions[first]], "".join(between) + text[positions[last - 1] + 1:]


def resolve_lock_type(options: Iterable[Mapping[str, object]], label: str) -> Mapping[str, object]:
    options = list(options)
    target = _key(label)
    code = next((code for code, aliases in _ALIASES.items() if target in {_key(item) for item in aliases}), "")
    matches = []
    for option in options:
        value = str(option.get("value") or "").strip()
        names = _names(option)
        if (code and value == code) or (not code and target and target in names):
            matches.append(option)
    if len(matches) != 1 or not str(matches[0].get("value") or "").strip():
        raise UniversalQueryError(f"未找到唯一的锁班类型“{label}”。\n\n{format_lock_options(options)}")
    return matches[0]
