"""Add sample food shops without replacing the local catalogue."""

from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from ads.authentication import APPROVED_STUDENTS
from ads.demo_data import DEMO_PASSWORD
from ads.models import Ad, Category, FoodShop, FoodShopEngagement
from ads.selectors import FOOD_CATEGORY
from ads.services import save_ad, save_food_shop
from campus.models import Dormitory

ROOT = Path(__file__).resolve().parents[3]
SHOWCASE = ROOT / "ads" / "static" / "ads" / "img" / "showcase"
COVER = ROOT / "demo_assets" / "kettle.jpg"
SHOPS = (
    ("alina", "Алина", "Перекус на этаже", 2, FoodShop.Theme.HONEY, "Чипсы и шоколад после пар."),
    ("lena", "Лена", "Сладкая полка", 1, FoodShop.Theme.MINT, "Сладости к чаю."),
    ("sasha", "Саша", "Холодильник Саши", 3, FoodShop.Theme.BLUE, "Прохладные напитки и немного шоколада."),
)
PRODUCTS = (
    ("Шоколад молочный, 90 г", "chocolate.webp", ("119.90", "89.50", "105.00"), "Плитка в закрытой упаковке."),
    ("Кола, 0,33 л", "cola.webp", ("85.00", None, "75.00"), "Охлаждённая банка."),
    ("Картофельные чипсы, 140 г", "snacks.webp", ("125.00", "110.00", None), "Запечатанная пачка."),
)


class Command(BaseCommand):
    help = "Добавить три демонстрационные лавки и товары в локальную базу."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG or connection.vendor != "sqlite":
            raise CommandError("Демо-лавки доступны только локально с DEBUG и SQLite.")
        for path in (COVER, *(SHOWCASE / photo for _, photo, _, _ in PRODUCTS)):
            if not path.is_file():
                raise CommandError(f"Нет фотографии для демо: {path.name}")

        User = get_user_model()
        students, _ = Group.objects.get_or_create(name=APPROVED_STUDENTS)
        food, _ = Category.objects.get_or_create(name=FOOD_CATEGORY)
        if not food.is_active:
            raise CommandError("Категория «Продукты» отключена.")

        shops = []
        added = 0
        for index, (key, name, title, room, theme, description) in enumerate(SHOPS):
            username = f"demo_food_{key}"
            email = f"{username}@demo.example"
            seller = User.objects.filter(username=username).first()
            if seller is None:
                seller = User.objects.create_user(username, email, DEMO_PASSWORD, first_name=name)
                seller.groups.add(students)
            elif seller.email != email or seller.is_staff:
                raise CommandError(f"Имя {username} занято другим аккаунтом.")

            dormitory, _ = Dormitory.objects.get_or_create(name=f"Общежитие № {room}")
            shop = FoodShop.objects.filter(owner=seller).first()
            if shop is None:
                changes = dict(title=title, description=f"Демо-витрина. {description}", dormitory=dormitory, theme=theme)
                if index == 0:
                    with COVER.open("rb") as upload:
                        shop = save_food_shop(owner=seller, changes={**changes, "cover": File(upload)})
                else:
                    shop = save_food_shop(owner=seller, changes=changes)
            shops.append(shop)

            for product, photo, prices, detail in PRODUCTS:
                price = prices[index]
                if price is None or Ad.objects.filter(author=seller, category=food, title=product).exists():
                    continue
                with (SHOWCASE / photo).open("rb") as upload:
                    ad = Ad(
                        author=seller, category=food, dormitory=dormitory, title=product,
                        description=detail, price=price, condition="na", image=File(upload),
                    )
                    save_ad(ad=ad, author=seller)
                added += 1

        for index, shop in enumerate(shops):
            for visitor_index, visitor in enumerate(shops[:index] + shops[index + 1:]):
                FoodShopEngagement.objects.get_or_create(
                    shop=shop, user=visitor.owner,
                    defaults={"viewed": True, "liked": visitor_index < 2 - index},
                )
        self.stdout.write(self.style.SUCCESS(f"Демо-лавок: {len(shops)}. Новых товаров: {added}."))
