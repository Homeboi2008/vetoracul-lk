# Data-миграция: стартовые тарифы. Правятся потом через Django-admin.

from decimal import Decimal

from django.db import migrations


def create_initial_plans(apps, schema_editor):
    Plan = apps.get_model('vetoracul_app', 'Plan')
    initial = [
        {'name': '1 месяц', 'description': 'Полный доступ на 30 дней',
         'duration_days': 30, 'price': Decimal('299.00'), 'badge': '', 'sort_order': 1},
        {'name': '6 месяцев', 'description': 'Выгоднее, чем 6 месяцев по отдельности',
         'duration_days': 180, 'price': Decimal('1499.00'), 'badge': '', 'sort_order': 2},
        {'name': '1 год', 'description': 'Максимальная выгода — почти 2 месяца бесплатно',
         'duration_days': 365, 'price': Decimal('3000.00'), 'badge': 'Выгодно', 'sort_order': 3},
    ]
    for p in initial:
        Plan.objects.get_or_create(name=p['name'], defaults=p)


def remove_initial_plans(apps, schema_editor):
    Plan = apps.get_model('vetoracul_app', 'Plan')
    Plan.objects.filter(name__in=['1 месяц', '6 месяцев', '1 год']).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('vetoracul_app', '0007_plan_and_subscription_access'),
    ]

    operations = [
        migrations.RunPython(create_initial_plans, remove_initial_plans),
    ]
