from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from features.content import ContentProvider
from features.countdown_day import CountdownDayProvider
from features.food import FoodProvider
from features.kfc_thursday import KfcThursdayProvider
from features.tiangou import LoveDiaryProvider


ENTERTAINMENT_SPECS = (
    ("love_diary", ("舔狗日记", "舔狗", "舔我"), "舔狗日记"),
    ("countdown_day", ("倒数日",), "倒数日"),
    ("kfc_thursday", ("疯狂星期四", "疯狂星期4", "肯德基", "KFC", "kfc"), "疯狂星期四"),
    ("food", ("吃什么",), "吃什么"),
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


class EntertainmentRegistry:
    """Maps exact user keywords to independently implemented content providers."""

    def __init__(self, features: tuple[EntertainmentFeature, ...] = ()):
        self._by_route: dict[str, EntertainmentFeature] = {}
        self._by_keyword: dict[str, EntertainmentFeature] = {}
        for feature in features:
            self.register(feature)

    @classmethod
    def default(cls, providers: Mapping[str, ContentProvider] | None = None) -> "EntertainmentRegistry":
        providers = providers or {}
        defaults = {
            "love_diary": LoveDiaryProvider(),
            "countdown_day": CountdownDayProvider(),
            "kfc_thursday": KfcThursdayProvider(),
            "food": FoodProvider(),
        }
        return cls(
            tuple(
                EntertainmentFeature(route, keywords, label, providers.get(route, defaults[route]))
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

    @property
    def keywords(self) -> tuple[str, ...]:
        return tuple(self._by_keyword)

    @property
    def help_lines(self) -> tuple[str, ...]:
        return tuple(f"关键词：{'、'.join(feature.keywords)}" for feature in self._by_route.values())

    def has_route(self, route: str) -> bool:
        return route in self._by_route

    def label(self, route: str) -> str:
        return self._by_route[route].label

    def fetch(self, route: str) -> str:
        return self._by_route[route].provider.fetch()
