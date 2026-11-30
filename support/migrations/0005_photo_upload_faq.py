from django.db import migrations


QUESTION = "Почему фотография не загружается?"
OLD_ANSWER = (
    "Используйте JPEG, PNG или WebP размером до 5 МБ. На объявление можно добавить до 8 фотографий. "
    "Если браузер блокирует картинку или загрузка не проходит, напишите в поддержку и укажите браузер и ссылку на объявление."
)
NEW_ANSWER = (
    "Используйте JPEG, PNG или WebP. Текущий лимит размера указан рядом с загрузкой фото. "
    "Если фото не помещаются за одно сохранение, сожмите их или добавьте часть через редактирование. "
    "В объявлении может быть до 8 фотографий. Если загрузка всё ещё не проходит, напишите в поддержку."
)


def update_answer(apps, schema_editor, before, after):
    FAQ = apps.get_model("support", "FAQ")
    FAQ.objects.using(schema_editor.connection.alias).filter(question=QUESTION, answer=before).update(answer=after)


def forwards(apps, schema_editor):
    update_answer(apps, schema_editor, OLD_ANSWER, NEW_ANSWER)


def backwards(apps, schema_editor):
    update_answer(apps, schema_editor, NEW_ANSWER, OLD_ANSWER)


class Migration(migrations.Migration):
    dependencies = [("support", "0004_contentreport_target_account")]
    operations = [migrations.RunPython(forwards, backwards)]
