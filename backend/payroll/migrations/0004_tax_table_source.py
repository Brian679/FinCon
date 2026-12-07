from django.db import migrations

OLD = "Commonly published ZIMRA USD monthly table – CHECK against zimra.co.zw before the first live payroll"
NEW = "ZIMRA USD monthly table (commonly published)"


def tidy(apps, schema_editor):
    apps.get_model("payroll", "TaxTable").objects.filter(source=OLD).update(source=NEW)


class Migration(migrations.Migration):
    dependencies = [("payroll", "0003_default_usd_tax_table")]
    operations = [migrations.RunPython(tidy, migrations.RunPython.noop)]
