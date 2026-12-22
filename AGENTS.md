# Архітектурний стандарт metadata-модулів

Цей стандарт є обов'язковим для всього нового прикладного коду. Він орієнтується на підхід 1С 7.7, де кожен об'єкт метаданих має власний модуль поведінки, але не переносить архітектуру 1С буквально, якщо нормальний Django-підхід простіший, надійніший або безпечніший.

## Структура

Для документів, довідників, регістрів та інших прикладних об'єктів використовуй окремі модулі в `metadata/`.

Рекомендована структура:

```text
app/
    models.py
    forms.py
    views.py

    metadata/
        base.py

        documents/
            act.py
            bill.py
            contract.py
            price.py

        directories/
            counterpart.py
            nomenclature.py
            unit.py

        registers/
            prices.py
            stock.py

    services/
```

Не створюй `metadata/` або `services/` наперед без конкретної потреби. Якщо існує старий код із бізнес-логікою у `views.py`, `forms.py`, templates або JavaScript, не роби автоматично великий рефакторинг, але новий код не повинен збільшувати цю проблему.

## Відповідальність шарів

- `models.py` — структура даних, поля, зв'язки, прості методи самого об'єкта.
- `forms.py` — Django `Form`/`ModelForm`, widgets, базова валідація.
- `views.py` — HTTP request/response, permissions, створення форми, виклик metadata/service, redirect/JSON.
- `templates` і JavaScript — тільки UI та взаємодія з backend.
- `metadata/` — поведінка конкретного об'єкта та керування його формами.
- `services/` — складні бізнес-операції, транзакції, проведення, розрахунки, інтеграції та логіка, що працює з кількома моделями.

Не додавай нову бізнес-логіку безпосередньо у `views.py`, templates або JavaScript, якщо ця логіка належить конкретному об'єкту метаданих. JavaScript не повинен приймати бізнес-рішення: він передає подію на backend і відображає результат.

## Базові модулі

Базовий клас для об'єктів метаданих:

```python
class BaseObjectModule:
    def __init__(self, obj=None, user=None, request=None):
        self.obj = obj
        self.user = user
        self.request = request

    def on_form_open(self, form):
        return form

    def before_validate(self, form):
        pass

    def after_validate(self, form):
        pass

    def before_save(self, form, instance):
        return instance

    def after_save(self, instance):
        pass

    def before_delete(self, instance):
        pass

    def after_delete(self, instance):
        pass
```

Для документів передбачай `BaseDocumentModule` з методами:

```python
post()
unpost()
```

## Аналогія з 1С 7.7

```text
ПриОткрытии()          -> on_form_open()
ПередЗаписью()         -> before_save()
ПриЗаписи()            -> after_save()
ПередУдалением()       -> before_delete()
ПолеПриИзменении()     -> <field>_on_change()
ОбработкаПроведения()  -> post()
ОтменаПроведения()     -> unpost()
Заполнить()            -> fill()
Печать()               -> print_document()
```

Головний принцип: модуль об'єкта повинен читатися приблизно як модуль документа або довідника в 1С:

```python
class ActModule(BaseDocumentModule):

    def on_form_open(self, form):
        ...

    def company_on_change(self, company_id):
        ...

    def contract_on_change(self, contract_id):
        ...

    def fill(self):
        ...

    def before_save(self, form, instance):
        ...

    def after_save(self, instance):
        ...

    def post(self):
        ...

    def unpost(self):
        ...

    def print_document(self):
        ...
```

## Події полів

Для подій зміни полів використовуй схему:

```text
JavaScript
    ->
AJAX/fetch
    ->
Django endpoint
    ->
metadata module
    ->
JSON
    ->
оновлення форми
```

Для спеціалізованих подій використовуй зрозумілі назви:

```python
company_on_change()
contract_on_change()
date_on_change()
warehouse_on_change()
```

## Перед реалізацією

Перед реалізацією будь-якої задачі для об'єкта метаданих Codex повинен:

- знайти model;
- знайти form;
- знайти views;
- перевірити templates та JavaScript;
- знайти існуючий metadata module;
- якщо його немає і додається нова поведінка — створити;
- розмістити нову бізнес-логіку у metadata module;
- залишити view тонкою;
- не дублювати бізнес-правила;
- після змін перевірити create/edit/save та пов'язані сценарії.

Якщо стандартний Django-підхід суттєво простіший, надійніший або безпечніший за 1С-подібну структуру, використовуй Django-підхід і коротко пояснюй причину відхилення.
