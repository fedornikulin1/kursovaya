from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse

from campus.models import Dormitory

from .authentication import APPROVED_STUDENTS
from .models import Ad, Category, FoodShop


@override_settings(
    STUDENT_ACCESS_ONLY=False,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class FoodShopTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model()
        cls.seller = user.objects.create_user("shop_seller")
        cls.buyer = user.objects.create_user("shop_buyer")
        cls.dormitory = Dormitory.objects.first()
        cls.food = Category.objects.get(name="Продукты")
        cls.edit = reverse("ads:food_shop_edit")
        cls.directory = reverse("ads:food_shops")

    def product(self, title, **overrides):
        values = {
            "author": self.seller, "category": self.food, "title": title,
            "status": Ad.Status.ACTIVE, "kind": Ad.Kind.SELL, "price": 100,
        }
        values.update(overrides)
        return Ad.objects.create(**values)

    def test_storefront_shows_only_published_products_of_the_owner(self):
        shop = FoodShop.objects.create(owner=self.seller, title="Чайная", dormitory=self.dormitory)
        first = self.product("Чай с мятой")
        self.product("Чай в черновике", status=Ad.Status.DRAFT)
        self.product("Чай скрыт", status=Ad.Status.ARCHIVED, moderation_hidden=True)
        self.product("Ищу поставщика", kind=Ad.Kind.BUY)
        self.product("Чужой чай", author=self.buyer)
        self.product("Книга рецептов", category=Category.objects.create(name="Книги"))

        response = self.client.get(shop.get_absolute_url())
        self.assertEqual(list(response.context["ads"]), [first])
        self.assertContains(response, reverse("ads:profile_message", args=[self.seller.username]))
        self.assertContains(self.client.get(first.get_absolute_url()), shop.get_absolute_url())
        self.assertContains(self.client.get(reverse("ads:ad_list"), {"food": 1}), shop.get_absolute_url())
        directory = self.client.get(self.directory, {"q": "ЧАЙНАЯ", "dormitory": self.dormitory.pk})
        self.assertEqual([(item.pk, item.product_count) for item in directory.context["shops"]], [(shop.pk, 1)])

    def test_only_owner_edits_and_pause_cannot_override_moderation(self):
        self.assertEqual(self.client.get(self.edit).status_code, 302)
        data = {"title": "Снеки на этаже", "theme": "mint", "is_open": "on"}
        self.client.force_login(self.seller)
        self.assertEqual(self.client.post(self.edit, {**data, "title": "Поддельные паспорта"}).status_code, 200)
        self.assertFalse(FoodShop.objects.exists())
        response = self.client.post(self.edit, data)
        shop = FoodShop.objects.get(owner=self.seller)
        self.assertRedirects(response, shop.get_absolute_url())
        self.assertNotContains(self.client.get(self.directory), shop.get_absolute_url())
        self.product("Крекеры соседям")
        self.assertContains(self.client.get(self.directory), shop.get_absolute_url())

        self.client.force_login(self.buyer)
        self.client.post(self.edit, {**data, "owner": self.seller.pk, "title": "Моя витрина"})
        shop.refresh_from_db()
        self.assertEqual(shop.title, data["title"])

        self.client.force_login(self.seller)
        self.client.post(self.edit, {**data, "is_open": ""})
        self.assertContains(self.client.get(shop.get_absolute_url()), "Лавка на паузе")
        self.client.logout()
        self.assertEqual(self.client.get(shop.get_absolute_url()).status_code, 404)
        self.assertContains(self.client.get(reverse("ads:ad_list"), {"food": 1}), "Крекеры соседям")

        FoodShop.objects.filter(pk=shop.pk).update(moderation_hidden=True)
        self.client.force_login(self.seller)
        self.client.post(self.edit, {**data, "moderation_hidden": ""})
        shop.refresh_from_db()
        self.assertTrue(shop.is_open)
        self.assertTrue(shop.moderation_hidden)
        self.assertContains(self.client.get(shop.get_absolute_url()), "Модератор скрыл витрину")

    @override_settings(STUDENT_ACCESS_ONLY=True)
    def test_storefront_respects_student_access_and_account_blocks(self):
        shop = FoodShop.objects.create(owner=self.seller, title="Кампусные снеки")
        self.product("Сухарики")
        self.assertEqual(self.client.get(shop.get_absolute_url()).status_code, 404)
        self.assertNotContains(self.client.get(self.directory), shop.get_absolute_url())

        self.seller.groups.add(Group.objects.get_or_create(name=APPROVED_STUDENTS)[0])
        self.assertContains(self.client.get(self.directory), shop.get_absolute_url())
        self.assertContains(self.client.get(shop.get_absolute_url()), "Сухарики")

        self.seller.is_active = False
        self.seller.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(shop.get_absolute_url()).status_code, 404)
        self.assertNotContains(self.client.get(self.directory), shop.get_absolute_url())
