from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('planning', '0029_alter_registrationpayment_id_and_more')]
    operations = [migrations.AlterField(model_name='seasoncourseoffering', name='registration_open', field=models.BooleanField('Toon op website', default=False))]
