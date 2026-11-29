from django.db import migrations


def credit_main_accounts(apps, schema_editor):
    """Every receipt is credited to a bank account: older receipts without one go to the main account of their currency."""
    Receipt = apps.get_model("finance", "Receipt")
    BankAccount = apps.get_model("finance", "BankAccount")
    for currency in Receipt.objects.filter(bank_account__isnull=True).values_list("currency", flat=True).distinct():
        acc = BankAccount.objects.filter(currency=currency, is_active=True, is_deleted=False).order_by("opening_date", "name").first()
        if acc:
            Receipt.objects.filter(bank_account__isnull=True, currency=currency).update(bank_account=acc)


class Migration(migrations.Migration):
    dependencies = [("finance", "0014_professional_labels")]
    operations = [migrations.RunPython(credit_main_accounts, migrations.RunPython.noop)]
