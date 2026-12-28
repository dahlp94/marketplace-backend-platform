# Marketplace migrations

Alembic revisions for the `marketplace` schema live in this package. The
script location is the installed package resource `marketplace:migrations`,
configured by `[tool.alembic]` in `pyproject.toml`. There is no `alembic.ini`
and no database URL in tracked configuration.

`env.py` is the Alembic environment. `runtime.py` holds schema filters,
version-table options, and the online connection. `script.py.mako` is the
revision template. `versions/` holds revision scripts.

The baseline revision is empty. It does not create the schema, roles, or
tables. The bootstrap administrator creates the `marketplace` schema,
owned by `marketplace_migrator`, before an online upgrade. Alembic then
creates `marketplace.alembic_version`, also owned by that role. The next
revision creates `marketplace.customers`, owned by the migration login,
and grants `marketplace_app` `SELECT` and `INSERT` on that table. The
following revision creates `marketplace.sellers`, owned by the migration
login, and grants `marketplace_app` `SELECT` and `INSERT` on that table.
The next revision creates `marketplace.products`, owned by the migration
login, with a foreign key to `marketplace.sellers` and an index on
`seller_id`, and grants `marketplace_app` `SELECT` and `INSERT` on that
table.

Import domain model modules from `register_models()` in
`marketplace.db.base`. That function currently imports the customer,
seller, and product models. Autogenerate output is a draft and needs
review before it is committed.

Online commands need a reachable database and the migration login. The
migration engine sets that session's `search_path` to `public` before
schema discovery so `marketplace` is never the connection default schema.
That session setting does not change the role or the database. Offline
SQL generation does not open a connection. See the repository README for
commands and credential rules.
