from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Case, Count, F, Q, When
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe
from django.views.generic import ListView

from campus.models import Dormitory

from .authentication import may_sign_in
from .forms import FoodShopForm, QuickFoodProductForm
from .models import Ad, Category, FoodShop, FoodShopEngagement
from .selectors import FOOD_CATEGORY, food_shop_products, public_food_shops
from .services import record_food_shop_view, save_ad, save_food_shop


@method_decorator(require_safe, name="dispatch")
class FoodShopListView(ListView):
    template_name = "ads/food_shops.html"
    context_object_name = "shops"
    paginate_by = 12

    def get_queryset(self):
        dormitory = self.request.GET.get("dormitory", "")
        query = self.request.GET.get("q", "").strip()[:80]
        shops = public_food_shops(query)
        if dormitory:
            if not dormitory.isascii() or not dormitory.isdecimal() or len(dormitory) > 10:
                return shops.none()
            shops = shops.filter(dormitory_id=int(dormitory), dormitory__is_active=True)
        sort = self.request.GET.get("sort")
        if sort == "price":
            return shops.order_by(F("min_price").asc(nulls_last=True), "-like_count", "pk")
        if sort == "popular":
            return shops.order_by("-like_count", "-viewer_count", "-product_count", "pk")
        profile = getattr(self.request.user, "profile", None)
        if profile and profile.dormitory_id:
            shops = shops.annotate(nearby=Case(When(dormitory_id=profile.dormitory_id, then=0), default=1))
            return shops.order_by("nearby", "-product_count", "pk")
        return shops.order_by("-product_count", "pk")

    def get_context_data(self, **kwargs):
        params = self.request.GET.copy()
        params.pop("page", None)
        return super().get_context_data(
            food_mode=True,
            shop_tab=True,
            dormitories=Dormitory.objects.filter(is_active=True),
            shop_query=self.request.GET.get("q", "").strip()[:80],
            querystring=params.urlencode(),
            **kwargs,
        )


@method_decorator(require_safe, name="dispatch")
@method_decorator(never_cache, name="dispatch")
class FoodShopDetailView(ListView):
    template_name = "ads/food_shop.html"
    context_object_name = "ads"
    paginate_by = 12

    def get_queryset(self):
        self.shop = get_object_or_404(
            FoodShop.objects.select_related("dormitory", "owner__profile"), pk=self.kwargs["pk"],
        )
        self.own_shop = self.request.user.pk == self.shop.owner_id
        if not self.own_shop and (not self.shop.is_public or not may_sign_in(self.shop.owner)):
            raise Http404
        return food_shop_products(self.request.user).filter(author_id=self.shop.owner_id)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(food_mode=True, shop=self.shop, own_shop=self.own_shop, **kwargs)
        user = self.request.user
        if user.is_authenticated and not self.own_shop and self.request.method == "GET":
            record_food_shop_view(self.shop, user)
        stats = self.shop.engagements.aggregate(
            viewer_count=Count("pk", filter=Q(viewed=True)),
            like_count=Count("pk", filter=Q(liked=True)),
        )
        user_liked = self.shop.engagements.filter(user=user, liked=True).exists() if user.is_authenticated else False
        context.update(shop_stats=stats, user_liked=user_liked)
        return context


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def edit_food_shop(request):
    shop = getattr(request.user, "food_shop", None)
    editing = shop is not None
    initial = {}
    if not editing:
        initial["dormitory"] = getattr(getattr(request.user, "profile", None), "dormitory_id", None)
    form = FoodShopForm(
        request.POST if request.method == "POST" else None, request.FILES or None, instance=shop, initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        changes = form.cleaned_data.copy()
        if "cover" not in form.changed_data:
            changes.pop("cover", None)
        try:
            return redirect(save_food_shop(owner=request.user, changes=changes))
        except ValidationError as exc:
            form.add_error("cover", exc)
        except (OSError, ValueError):
            form.add_error("cover", "Не удалось сохранить фото. Выберите другой файл.")
    return render(request, "ads/food_shop_form.html", {"form": form, "shop": shop, "food_mode": True})


@login_required
@require_POST
def like_food_shop(request, pk):
    shop = get_object_or_404(FoodShop.objects.select_related("owner"), pk=pk, is_open=True, moderation_hidden=False)
    if not may_sign_in(shop.owner):
        raise Http404
    if shop.owner_id == request.user.pk:
        raise PermissionDenied
    action = request.POST.get("action")
    if action not in {"like", "unlike"}:
        return HttpResponseBadRequest("Выберите действие с лайком.")
    if action == "like":
        FoodShopEngagement.objects.update_or_create(shop=shop, user=request.user, defaults={"liked": True})
    else:
        FoodShopEngagement.objects.filter(shop=shop, user=request.user).update(liked=False)
    return redirect(f"{shop.get_absolute_url()}#shop-engagement")


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def add_food_product(request):
    shop = get_object_or_404(FoodShop.objects.select_related("dormitory"), owner=request.user)
    form = QuickFoodProductForm(request.POST if request.method == "POST" else None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        category = Category.objects.filter(name=FOOD_CATEGORY, is_active=True).first()
        if category is None:
            form.add_error(None, "Раздел продуктов сейчас недоступен.")
        else:
            data = form.cleaned_data
            ad = Ad(
                author=request.user, category=category, title=data["title"],
                description=data["description"] or data["title"], price=data["price"], image=data["image"],
                kind=Ad.Kind.SELL if data["price"] else Ad.Kind.GIVE,
                price_type=Ad.PriceType.FIXED if data["price"] else Ad.PriceType.FREE,
                condition="na", status=Ad.Status.ACTIVE,
                dormitory=shop.dormitory if shop.dormitory and shop.dormitory.is_active else None,
            )
            try:
                save_ad(ad=ad, author=request.user)
            except ValidationError as exc:
                field_errors = getattr(exc, "message_dict", {None: exc.messages})
                for field, errors in field_errors.items():
                    form.add_error(field if field in form.fields else None, errors)
            else:
                messages.success(request, "Товар опубликован.")
                return redirect(shop)
    return render(request, "ads/food_product_form.html", {"form": form, "shop": shop, "food_mode": True})
