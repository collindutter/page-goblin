In order to squash all DB migrations into just one initial, here are the steps:
1. `uv run python src/manage.py squashmigrations core 0001 XXXX` where XXXX is the most recent migration (e.g. `0032`)
  * This will create a single squashed migration file
2. Run it through Claude to remove any RunPython and RunSQL data operations which no longer need to be applied (since the data models won't need to have migrations applied)
3. The resulting migration should have a `replaces` list showing that it replaces all of the migrations you've planning to delete
4. Validate by running `mise run migrate --check`
5. Deploy this change and make sure everything is working as expected
6. Remove all old migration files, and remove the `replaces` list from your new 0001 migration
