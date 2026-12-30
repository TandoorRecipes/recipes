from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('cookbook', '0243_auto_20261018_1149'),
    ]

    operations = [
        migrations.AddField(
            model_name='searchpreference',
            name='meilisearch',
            field=models.ManyToManyField(blank=True, related_name='meilisearch_fields', to='cookbook.searchfields'),
        ),
        migrations.AlterField(
            model_name='searchpreference',
            name='search',
            field=models.CharField(choices=[('plain', 'Simple'), ('phrase', 'Phrase'), ('websearch', 'Web'), ('raw', 'Raw'), ('meilisearch', 'Meilisearch')], default='plain', max_length=32),
        ),
    ]
