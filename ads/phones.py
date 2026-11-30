import re

from django.core.exceptions import ValidationError


def normalize_phone(value):
    phone = value.strip()
    if not phone:
        return ""
    invalid = ValidationError("Введите телефон, например +7 (999) 123-45-67.", code="invalid_phone")
    if not re.fullmatch(r"\+?[0-9\s().–-]+", phone):
        raise invalid
    digits = re.sub(r"[^0-9]", "", phone)
    if not phone.startswith("+"):
        if digits.startswith("00"):
            digits = digits[2:]
        elif len(digits) == 10:
            digits = "7" + digits
        elif len(digits) == 11 and digits.startswith("8"):
            digits = "7" + digits[1:]
    if not 7 <= len(digits) <= 15:
        raise invalid
    return "+" + digits


def display_phone(value):
    try:
        phone = normalize_phone(value)
    except ValidationError:
        return value
    if len(phone) == 12 and phone.startswith("+7"):
        return f"+7 ({phone[2:5]}) {phone[5:8]}-{phone[8:10]}-{phone[10:12]}"
    return phone
