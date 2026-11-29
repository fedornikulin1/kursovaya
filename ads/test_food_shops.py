from io import BytesIO

from PIL import Image
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from campus.models import Dormitory

from .authentication import APPROVED_STUDENTS
from .models import Ad, Category, FoodShop, FoodShopEngagement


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

    def test_views_and_likes_are_unique_and_popularity_uses_both(self):
        first = FoodShop.objects.create(owner=self.seller, title="Чайная")
        second = FoodShop.objects.create(owner=self.buyer, title="Сладкая полка")
        self.product("Чай")
        self.product("Сладости", author=self.buyer)
        visitor = get_user_model().objects.create_user("shop_visitor")
        self.client.get(second.get_absolute_url())
        self.assertFalse(second.engagements.exists())
        self.client.force_login(self.buyer)
        self.client.get(second.get_absolute_url())
        self.assertFalse(second.engagements.exists())
        self.assertEqual(self.client.post(reverse("ads:food_shop_like", args=[second.pk]), {"action": "like"}).status_code, 403)

        self.client.force_login(visitor)
        self.client.head(second.get_absolute_url())
        self.assertFalse(second.engagements.exists())
        self.client.get(second.get_absolute_url())
        stats = self.client.get(second.get_absolute_url()).context["shop_stats"]
        self.assertEqual(stats, {"viewer_count": 1, "like_count": 0})
        like = reverse("ads:food_shop_like", args=[second.pk])
        for _ in range(2):
            self.assertEqual(self.client.post(like, {"action": "like"}).status_code, 302)
        response = self.client.get(self.directory, {"sort": "popular"})
        self.assertEqual(list(response.context["shops"]), [second, first])
        self.assertEqual(response.context["shops"][0].like_count, 1)
        self.client.post(like, {"action": "unlike"})
        engagement = FoodShopEngagement.objects.get(shop=second, user=visitor)
        self.assertTrue(engagement.viewed)
        self.assertFalse(engagement.liked)

    def test_price_order_compares_only_products_that_match_search(self):
        first = FoodShop.objects.create(owner=self.seller, title="Чайная")
        second = FoodShop.objects.create(owner=self.buyer, title="Сладкая полка")
        tea = self.product("Чай с мятой", price="140.50")
        cheap = self.product("чай с мятой", author=self.buyer, price="90.25")
        duplicate = self.product("чай с мятой", author=self.buyer, price="105.00")
        self.product("Булочка", price="10.00")
        self.product("Чай архивный", price="5.00", status=Ad.Status.ARCHIVED)

        response = self.client.get(self.directory, {"sort": "price", "q": "ЧАЙ"})
        self.assertEqual(list(response.context["shops"]), [second, first])
        self.assertContains(response, "90,25 ₽")
        self.assertNotContains(response, "от 10 ₽")
        detail = self.client.get(tea.get_absolute_url())
        self.assertTemplateUsed(detail, "ads/food_product.html")
        self.assertContains(detail, cheap.get_absolute_url())
        self.assertNotContains(detail, duplicate.get_absolute_url())
        self.assertContains(detail, "Сладкая полка")
        self.assertContains(detail, "140,50 ₽")

    def test_photo_upload_and_short_form_reuse_listing_flow(self):
        def photo(name="photo.png"):
            data = BytesIO()
            Image.new("RGB", (32, 24), "blue").save(data, format="PNG")
            return SimpleUploadedFile(name, data.getvalue(), content_type="image/png")

        self.client.force_login(self.seller)
        add = reverse("ads:food_shop_add_product")
        self.assertEqual(self.client.get(add).status_code, 404)
        shop_data = {"title": "Чайная", "theme": "blue", "is_open": "on", "dormitory": self.dormitory.pk}
        self.client.post(self.edit, {**shop_data, "cover": photo()})
        shop = FoodShop.objects.get(owner=self.seller)
        self.assertTrue(shop.cover.name.endswith(".jpg"))
        self.assertContains(self.client.get(shop.get_absolute_url()), shop.cover.url)

        response = self.client.post(add, {"title": "Продаю поддельные паспорта", "price": "10"})
        self.assertFormError(response.context["form"], "title", "В объявлениях нельзя предлагать или искать запрещённые товары и документы.")
        response = self.client.post(add, {"title": "Чай с ромашкой", "price": "89.99", "image": photo()})
        self.assertRedirects(response, shop.get_absolute_url())
        product = self.seller.ads.get()
        self.assertEqual(product.category, self.food)
        self.assertEqual(product.dormitory, self.dormitory)
        self.assertTrue(product.image.name.endswith(".jpg"))
        self.assertContains(self.client.get(product.get_absolute_url()), "89,99 ₽")

        self.client.post(self.edit, {**shop_data, "cover-clear": "on"})
        shop.refresh_from_db()
        self.assertFalse(shop.cover)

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
