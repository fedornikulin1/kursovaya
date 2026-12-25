"""Private Telegram conversations. Only the linked user can confirm a write."""
import base64
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone

from config.abuse import take_request_slot
from .authentication import may_sign_in
from .forms import AdForm
from .models import Ad, Category, TelegramAccount
from .selectors import conversations
from .services import save_ad, send_message


MENU = (
    (("🔎 Каталог", "/catalog"), ("✉️ Сообщения", "/messages")),
    (("➕ Разместить", "/sell"), ("🔔 Уведомления", "/settings")),
    (("🤝 Пригласить друга", "/invite"), ("💡 Помощь", "/help")),
)
MENU_COMMANDS = {label: command for row in MENU for label, command in row}


def main_menu(text):
    return {"text": text, "reply_markup": {
        "keyboard": [[{"text": label} for label, _ in row] for row in MENU],
        "resize_keyboard": True,
        "is_persistent": True,
        "input_field_placeholder": "Выбери действие ниже",
    }}


def prompt(text, choices=()):
    rows = [[{"text": item} for item in choices[i:i + 2]] for i in range(0, len(choices), 2)]
    rows.append([{"text": "Отмена"}])
    return {"text": text, "reply_markup": {
        "keyboard": rows, "resize_keyboard": True, "one_time_keyboard": True,
        "input_field_placeholder": "Выбери вариант" if choices else "Введи ответ или нажми «Отмена»",
    }}


def finish(account, text):
    account.bot_state = {}
    return main_menu(text)


def thread_for(user, pk):
    return conversations(user, include_direct=True).filter(pk=pk).first()


def thread_label(thread, user):
    peer = thread.other_participant(user)
    topic = thread.ad.title if thread.ad_id else "Личная переписка"
    return f"{peer.username[:32]} · {topic[:46]} (№{thread.pk})"


def inbox(account, text):
    user, state = account.user, account.bot_state
    if state["step"] == "threads":
        threads = list(conversations(user, include_direct=True).order_by("-updated_at", "-pk")[:10])
        labels = {thread_label(thread, user): thread for thread in threads}
        if not labels:
            return finish(account, "Диалогов пока нет. Открой «Каталог», выбери объявление и нажми «Написать продавцу».")
        thread = labels.get(text)
        if not thread:
            return prompt("Выбери диалог из последних десяти. Последнее сообщение появится в этом чате Telegram.", list(labels))
        state.update(step="reply", thread=thread.pk)
        last = thread.last_message_text or "Сообщений пока нет"
        who = "Ты" if thread.last_sender_id == user.pk else thread.other_participant(user).username
        return prompt(f"{text}\n\n{who}: {last[:3000]}\n\nНапиши ответ. Перед отправкой я попрошу подтверждение.")
    thread = thread_for(user, state["thread"])
    if not thread or not may_sign_in(thread.other_participant(user)):
        return finish(account, "Этот диалог больше недоступен.")
    if state["step"] == "reply":
        if not text or len(text) > 3600:
            return prompt("Пришли текст от 1 до 3600 символов.")
        state.update(step="send", text=text)
    elif text == "Изменить":
        state.update(step="reply")
        return prompt("Напиши новый ответ.")
    elif text == "Отправить":
        if take_request_slot("direct-message", user.pk, 30, 60):
            return prompt("Слишком много сообщений. Повтори через минуту.", ["Отправить"])
        send_message(conversation=thread, sender=user, text=state["text"])
        return finish(account, "Ответ отправлен на Доску. Чтобы продолжить переписку, нажми «Сообщения».")
    return prompt(f"Кому: {thread_label(thread, user)}\n\n{state['text'][:3600]}\n\nОтправить ответ?", ["Отправить", "Изменить"])


def listing(account, text, message):
    state = account.bot_state
    data = state["ad"]
    step = state["step"]
    if step == "title":
        if not text or len(text) > 200:
            return prompt("Напиши название до 200 символов.")
        data["title"] = text
        state["step"] = "kind"
        return prompt("Что хочешь сделать?", list(Ad.Kind.labels))
    if step == "kind":
        kinds = {label: value for value, label in Ad.Kind.choices}
        if text not in kinds:
            return prompt("Выбери тип объявления.", list(kinds))
        data["kind"] = kinds[text]
        state["step"] = "category"
        text = ""
    if state["step"] == "category":
        categories = dict(Category.objects.filter(is_active=True).values_list("name", "pk"))
        if not categories:
            return finish(account, "Сейчас нет доступных категорий.")
        if text not in categories:
            return prompt("Выбери категорию.", list(categories))
        data["category"] = categories[text]
        state["step"] = "description"
        return prompt("Расскажи о товаре или услуге. Укажи важные детали и недостатки.")
    if step == "description":
        if not text or len(text) > 3000:
            return prompt("Пришли описание текстом до 3000 символов.")
        data["description"] = text
        state["step"] = "condition"
        return prompt("В каком состоянии?", ["Новое", "Б/у", "Не применимо"])
    if step == "condition":
        conditions = {label: key for key, label in Ad._meta.get_field("condition").choices}
        if text not in conditions:
            return prompt("Выбери состояние.", list(conditions))
        data["condition"] = conditions[text]
        state["step"] = "price"
        if data["kind"] not in (Ad.Kind.GIVE, Ad.Kind.EXCHANGE, Ad.Kind.LEND):
            return prompt("Укажи цену в рублях.", ["Бесплатно", "Договорная"])
        text = "Бесплатно"
    if state["step"] == "price":
        if text in ("Бесплатно", "Договорная"):
            free = text == "Бесплатно"
            data.update(price_type="free" if free else "negotiable", price="0" if free else "")
        else:
            value = text.replace(",", ".").replace(" ", "").removesuffix("₽")
            try:
                amount = Ad._meta.get_field("price").clean(value, None)
                if amount is None or amount <= 0:
                    raise ValidationError("price")
            except ValidationError:
                return prompt("Укажи положительную цену, например 350 или 99,50.", ["Бесплатно", "Договорная"])
            data.update(price_type="fixed", price=str(amount))
        state["step"] = "photo"
        return prompt("Отправь одну фотографию как фото в Telegram или пропусти этот шаг.", ["Без фото"])
    if step == "photo":
        photo = message.get("photo")
        if isinstance(photo, list) and photo:
            sizes = [p for p in photo if isinstance(p, dict) and isinstance(p.get("file_id"), str)
                     and 0 < p.get("file_size", 0) <= 700 * 1024]
            if not sizes:
                return prompt("Пришли фото поменьше или продолжи без него.", ["Без фото"])
            state["file"] = max(sizes, key=lambda p: p["file_size"])["file_id"]
        elif text != "Без фото":
            return prompt("Пришли фотографию или нажми «Без фото».", ["Без фото"])
        state["step"] = "publish"
    if text == "Опубликовать" and step == "publish":
        files = {}
        if state.get("file"):
            if "image_data" not in message:
                return {"download_photo": state["file"]}
            try:
                raw = base64.b64decode(message["image_data"], validate=True)
            except ValueError:
                raw = b""
            if not raw or len(raw) > 700 * 1024:
                state.pop("file")
                state["step"] = "photo"
                return prompt("Фото не загрузилось. Отправь его ещё раз или продолжи без фото.", ["Без фото"])
            files["image"] = SimpleUploadedFile("photo.jpg", raw, content_type="image/jpeg")
        form = AdForm(data, files, instance=Ad(author=account.user))
        if not form.is_valid():
            errors = " ".join(str(error) for group in form.errors.values() for error in group)
            return finish(account, f"Объявление не опубликовано. {errors[:700]}\nЧтобы начать заново, нажми «Разместить».")
        if take_request_slot("new-ad", account.user_id, 8, 3600):
            return prompt("Достигнут лимит публикаций. Попробуй позже.", ["Опубликовать"])
        ad = save_ad(ad=form.save(commit=False), author=account.user)
        return finish(account, f"Опубликовано! {ad.title}\nhttps://doska.imi.s-vfu.ru{ad.get_absolute_url()}")
    preview = Ad(**{key: value for key, value in data.items() if key != "category"})
    price = data["price"] + " ₽" if data["price_type"] == "fixed" else preview.get_price_type_display()
    category = Category.objects.filter(pk=data["category"]).values_list("name", flat=True).first()
    photo = "С фотографией" if state.get("file") else "Без фото"
    return prompt(f"{data['title']}\n{preview.get_kind_display()} · {category} · {preview.get_condition_display()}\n"
                  f"{price} · {photo}\n\n{data['description'][:3000]}\n\nОпубликовать на Доске?", ["Опубликовать"])


@transaction.atomic
def handle_dialog(chat_id, message, command):
    account = TelegramAccount.objects.select_for_update().select_related("user").filter(telegram_id=chat_id).first()
    if not account or not may_sign_in(account.user):
        return None
    message_id = message.get("message_id")
    if type(message_id) is not int or message_id < 1:
        return None
    if message_id <= account.last_bot_message:
        return {}
    text = (message.get("text") or "").strip()
    state = account.bot_state
    now = int(timezone.now().timestamp())
    expired = state and state["expires"] < now
    if expired:
        state = account.bot_state = {}
    if command == "/messages":
        account.bot_state = {"step": "threads"}
        reply = inbox(account, "")
    elif command == "/sell":
        account.bot_state = {"step": "title", "ad": {"status": "active"}}
        reply = prompt("Как назовём объявление? Например, «Учебник по физике».\n\n"
                       "Дальше выберем категорию, добавим описание и фото. В конце ты проверишь объявление и подтвердишь публикацию.")
    elif command == "/cancel" or text == "Отмена":
        reply = finish(account, "Действие отменено.")
    elif command.startswith("/"):
        account.bot_state = {}
        reply = None
    elif expired:
        reply = finish(account, "Прошло больше 30 минут. Выбери действие заново.")
    elif not state:
        reply = None
    else:
        try:
            if "ad" in state:
                reply = listing(account, text, message)
            else:
                reply = inbox(account, text)
        except ValidationError as error:
            reply = finish(account, " ".join(error.messages)[:700] + " Выбери действие заново.")
    if reply and "download_photo" in reply:
        return reply
    if account.bot_state:
        account.bot_state["expires"] = now + int(timedelta(minutes=30).total_seconds())
    account.last_bot_message = message_id
    account.save(update_fields=["bot_state", "last_bot_message"])
    if reply:
        reply["chat_id"] = chat_id
    return reply
