# vetoracul-lk
# Python 3.14.7

0 9 * * *    ... manage.py send_reminder_notifications - пока не надо
0 8 * * *    ... manage.py notify_upcoming_renewals   # предупреждаем
0 9 * * *    ... manage.py renew_subscriptions        # списываем
*/10 * * * * ... manage.py sync_payments            # сверяемся