from django.contrib.auth.decorators import login_required
from django.db.models import Case, Q, When
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe
from django.views.generic import ListView

from campus.models import Dormitory

from .authentication import may_sign_in
from .forms import FoodShopForm
from .models import FoodShop
from .selectors import food_shop_products, public_food_shops


@method_decorator(require_safe, name="dispatch")
class FoodShopListView(ListView):
    template_name = "ads/food_shops.html"
    context_object_name = "shops"
    paginate_by = 12

    def get_queryset(self):
        dormitory = self.request.GET.get("dormitory", "")
        query = self.request.GET.get("q", "").strip()[:80]
        shops = public_food_shops()
        if query:
            shops = shops.filter(Q(title__search_lower__contains=query) | Q(description__search_lower__contains=query))
        if dormitory:
            if not dormitory.isascii() or not dormitory.isdecimal() or len(dormitory) > 10:
                return shops.none()
            shops = shops.filter(dormitory_id=int(dormitory), dormitory__is_active=True)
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
        return super().get_context_data(food_mode=True, shop=self.shop, own_shop=self.own_shop, **kwargs)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def edit_food_shop(request):
    shop = getattr(request.user, "food_shop", None)
    editing = shop is not None
    initial = {}
    if not editing:
        initial["dormitory"] = getattr(getattr(request.user, "profile", None), "dormitory_id", None)
    form = FoodShopForm(request.POST if request.method == "POST" else None, instance=shop, initial=initial)
    if request.method == "POST" and form.is_valid():
        if editing:
            form.save(commit=False).save(update_fields=form.fields)
        else:
            shop, _ = FoodShop.objects.get_or_create(owner=request.user, defaults=form.cleaned_data)
        return redirect(shop)
    return render(request, "ads/food_shop_form.html", {"form": form, "shop": shop, "food_mode": True})
