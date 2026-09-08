import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from features.content import ContentProviderError
from features.countdown_day import CountdownDayProvider
from features.food import FoodProvider
from features.kfc_thursday import KfcThursdayProvider
from features.qinghua import QinghuaProvider
from features.registry import EntertainmentFeature, EntertainmentRegistry
from features.tiangou import LoveDiaryProvider


class Response:
    def __init__(self, body: str):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body.encode("utf-8")


class ContentSourceTests(unittest.TestCase):
    def test_tiangou_accepts_xxapi_json_data(self):
        with patch(
            "features.tiangou.urllib.request.urlopen",
            return_value=Response('{"code":200,"data":"新的舔狗日记"}'),
        ) as request:
            self.assertEqual(LoveDiaryProvider().fetch(), "新的舔狗日记")
            self.assertEqual(request.call_args.args[0].full_url, "https://v2.xxapi.cn/api/dog")

    def test_tiangou_rejects_non_success_json(self):
        with patch(
            "features.tiangou.urllib.request.urlopen",
            return_value=Response('{"code":500,"data":"错误"}'),
        ):
            with self.assertRaisesRegex(ContentProviderError, "舔狗日记服务返回异常"):
                LoveDiaryProvider().fetch()

    def test_qinghua_keeps_the_separate_plain_text_endpoint(self):
        with patch(
            "features.qinghua.urllib.request.urlopen",
            return_value=Response("撤回后情话"),
        ) as request:
            self.assertEqual(QinghuaProvider().fetch(), "撤回后情话")
            self.assertEqual(request.call_args.args[0].full_url, "https://api.pearapi.ai/api/jdyl/qinghua.php")

    def test_food_accepts_the_real_json_food_field(self):
        with patch(
            "features.food.urllib.request.urlopen",
            return_value=Response('{"code":200,"food":"水果"}'),
        ) as request:
            self.assertEqual(FoodProvider().fetch(), "水果")
            self.assertEqual(request.call_args.args[0].full_url, "https://api.pearapi.ai/api/today/food.php")

    def test_food_rejects_missing_food_field(self):
        with patch(
            "features.food.urllib.request.urlopen",
            return_value=Response('{"code":200,"msg":"获取成功"}'),
        ):
            with self.assertRaisesRegex(ContentProviderError, "吃什么服务暂无推荐"):
                FoodProvider().fetch()

    def test_countdown_accepts_documented_string_data(self):
        with patch(
            "features.countdown_day.urllib.request.urlopen",
            return_value=Response('{"code":200,"data":"教师节 5天"}'),
        ):
            self.assertEqual(CountdownDayProvider().fetch(), "教师节 5天")

    def test_countdown_rejects_a_non_success_response(self):
        with patch(
            "features.countdown_day.urllib.request.urlopen",
            return_value=Response('{"code":500,"data":["错误内容"]}'),
        ):
            with self.assertRaisesRegex(ContentProviderError, "倒数日服务返回异常"):
                CountdownDayProvider().fetch()

    def test_kfc_accepts_documented_success_codes(self):
        for code in (0, 1):
            with self.subTest(code=code), patch(
                "features.kfc_thursday.urllib.request.urlopen",
                return_value=Response(f'{{"code":{code},"text":"文案"}}'),
            ):
                self.assertEqual(KfcThursdayProvider().fetch(), "文案")

    def test_kfc_rejects_a_missing_text_field(self):
        with patch(
            "features.kfc_thursday.urllib.request.urlopen",
            return_value=Response('{"code":200,"msg":"获取成功"}'),
        ):
            with self.assertRaisesRegex(ContentProviderError, "疯狂星期四服务暂无文案"):
                KfcThursdayProvider().fetch()

    def test_registry_rejects_duplicate_product_metadata(self):
        registry = EntertainmentRegistry.default()
        with self.assertRaisesRegex(ValueError, "重复"):
            registry.register(
                EntertainmentFeature("love_diary", ("另一个词",), "重复功能", CountdownDayProvider())
            )

        with self.assertRaisesRegex(ValueError, "重复"):
            EntertainmentRegistry(
                (EntertainmentFeature("duplicate", ("重复", "重复"), "重复功能", CountdownDayProvider()),)
            )

    def test_registry_maps_every_alias_to_its_single_feature_route(self):
        registry = EntertainmentRegistry.default()
        self.assertEqual(registry.keyword_routes["舔狗日记"], "love_diary")
        self.assertEqual(registry.keyword_routes["舔狗"], "love_diary")
        self.assertEqual(registry.keyword_routes["舔我"], "love_diary")
        self.assertEqual(registry.keyword_routes["倒数日"], "countdown_day")
        self.assertEqual(registry.keyword_routes["疯狂星期四"], "kfc_thursday")
        self.assertEqual(registry.keyword_routes["疯狂星期4"], "kfc_thursday")
        self.assertEqual(registry.keyword_routes["肯德基"], "kfc_thursday")
        self.assertEqual(registry.keyword_routes["KFC"], "kfc_thursday")
        self.assertEqual(registry.keyword_routes["kfc"], "kfc_thursday")
        self.assertEqual(registry.keyword_routes["吃什么"], "food")


if __name__ == "__main__":
    unittest.main()
