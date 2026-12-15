# vetoracul-lk
# Python 3.14.7

0 9 * * * cd /path/to/project && /path/to/venv/bin/python manage.py send_reminder_notifications
0 8 * * *  ... manage.py notify_upcoming_renewals   # предупреждаем
0 9 * * *  ... manage.py renew_subscriptions        # списываем
*/10 * * * * ... manage.py sync_payments            # сверяемся