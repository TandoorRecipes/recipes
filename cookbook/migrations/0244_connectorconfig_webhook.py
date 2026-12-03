from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('cookbook', '0243_auto_20261018_1149'),
    ]

    operations = [
        migrations.AlterField(
            model_name='connectorconfig',
            name='type',
            field=models.CharField(choices=[('HomeAssistant', 'HomeAssistant'), ('Webhook', 'Webhook')], default='HomeAssistant', max_length=128),
        ),
        migrations.AddField(
            model_name='connectorconfig',
            name='webhook_events',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='connectorconfig',
            name='webhook_payload',
            field=models.CharField(choices=[('full', 'Full'), ('minimal', 'Minimal')], default='full', max_length=16),
        ),
        migrations.AddField(
            model_name='connectorconfig',
            name='webhook_secret',
            field=models.CharField(blank=True, help_text='Used to sign each request (X-Tandoor-Signature)', max_length=512, null=True),
        ),
        migrations.AddField(
            model_name='connectorconfig',
            name='webhook_headers',
            field=models.JSONField(blank=True, default=dict, help_text='Additional HTTP headers sent with each request'),
        ),
    ]
