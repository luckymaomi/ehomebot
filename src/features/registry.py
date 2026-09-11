from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from features.content import ContentProvider
from features.countdown_day import CountdownDayProvider
from features.daily_hot import DailyHotProvider
from features.food import FoodProvider
from features.fortune import FortuneProvider
from features.history_today import HistoryTodayProvider
from features.kfc_thursday import KfcThursdayProvider
from features.news import DailyNewsProvider
from features.tiangou import LoveDiaryProvider


ENTERTAINMENT_SPECS = (
    ("love_diary", ("舔狗日记", "舔狗", "舔我"), "舔狗日记"),
    ("countdown_day", ("倒数日",), "倒数日"),
    ("kfc_thursday", ("疯狂星期四", "疯狂星期4", "肯德基", "KFC", "kfc"), "疯狂星期四"),
    ("food", ("吃什么",), "吃什么"),
    ("daily_news", ("今日新闻",), "今日新闻"),
    ("history_today", ("历史上的今天",), "历史上的今天"),
    ("daily_hot", ("热榜",), "热榜"),
    ("fortune", ("运势",), "运势"),
)
ENTERTAINMENT_KEYWORDS = frozenset(
    keyword for _route, keywords, _label in ENTERTAINMENT_SPECS for keyword in keywords
)
ENTERTAINMENT_LABELS = {route: label for route, _keywords, label in ENTERTAINMENT_SPECS}


@dataclass(frozen=True, slots=True)
class EntertainmentFeature:
    route: str
    keywords: tuple[str, ...]
    label: str
    provider: ContentProvider
    help_text: str = ""
    argument_prefix: str = ""


class EntertainmentRegistry:
    """Maps exact user keywords to independently implemented content providers."""

    def __init__(self, features: tuple[EntertainmentFeature, ...] = ()):
        self._by_route: dict[str, EntertainmentFeature] = {}
        self._by_keyword: dict[str, EntertainmentFeature] = {}
        for feature in features:
            self.register(feature)

    @classmethod
    def default(
        cls,
        providers: Mapping[str, ContentProvider] | None = None,
        *,
        timeout_seconds: float = 60.0,
    ) -> "EntertainmentRegistry":
        providers = providers or {}
        timeout = max(0.1, float(timeout_seconds))
        defaults = {
            "love_diary": LoveDiaryProvider(timeout=timeout),
            "countdown_day": CountdownDayProvider(timeout=timeout),
            "kfc_thursday": KfcThursdayProvider(timeout=timeout),
            "food": FoodProvider(timeout=timeout),
            "daily_news": DailyNewsProvider(timeout=timeout),
            "history_today": HistoryTodayProvider(timeout=timeout),
            "daily_hot": DailyHotProvider(timeout=timeout),
            "fortune": FortuneProvider(timeout=timeout),
        }
        help_texts = {
            "daily_hot": "热榜；热榜 平台名",
            "fortune": "运势；运势 星座",
        }
        argument_prefixes = {"daily_hot": "热榜", "fortune": "运势"}
        return cls(
            tuple(
                EntertainmentFeature(
                    route,
                    keywords,
                    label,
                    providers.get(route, defaults[route]),
                    help_texts.get(route, ""),
                    argument_prefixes.get(route, ""),
                )
                for route, keywords, label in ENTERTAINMENT_SPECS
            )
        )

    def register(self, feature: EntertainmentFeature) -> None:
        if (
            not feature.route.strip()
            or not feature.label.strip()
            or not feature.keywords
            or any(not keyword.strip() for keyword in feature.keywords)
        ):
            raise ValueError("娱乐功能的 route、keywords 和 label 不能为空")
        if (
            len(set(feature.keywords)) != len(feature.keywords)
            or feature.route in self._by_route
            or any(keyword in self._by_keyword for keyword in feature.keywords)
        ):
            raise ValueError("娱乐功能 route 或关键词重复")
        self._by_route[feature.route] = feature
        for keyword in feature.keywords:
            self._by_keyword[keyword] = feature

    @property
    def keyword_routes(self) -> Mapping[str, str]:
        return {keyword: feature.route for keyword, feature in self._by_keyword.items()}

    def match(self, text: str) -> tuple[str, str] | None:
        """Return a route and optional argument for exact or parameterized commands."""
        text = str(text or "").strip()
        feature = self._by_keyword.get(text)
        if feature is not None:
            return feature.route, ""
        for feature in self._by_route.values():
            prefix = feature.argument_prefix.strip()
            if not prefix or not text.startswith(prefix) or len(text) == len(prefix):
                continue
            if not text[len(prefix)].isspace():
                continue
            argument = text[len(prefix):].strip()
            if argument:
                return feature.route, argument
        return None

    @property
    def keywords(self) -> tuple[str, ...]:
        return tuple(self._by_keyword)

    @property
    def help_lines(self) -> tuple[str, ...]:
        return tuple(
            f"关键词：{feature.help_text or '、'.join(feature.keywords)}"
            for feature in self._by_route.values()
        )

    def has_route(self, route: str) -> bool:
        return route in self._by_route

    def label(self, route: str) -> str:
        return self._by_route[route].label

    def fetch(self, route: str, argument: str = "") -> str:
        provider = self._by_route[route].provider
        if argument and hasattr(provider, "fetch_for"):
            return provider.fetch_for(argument)  # type: ignore[attr-defined]
        return provider.fetch()
