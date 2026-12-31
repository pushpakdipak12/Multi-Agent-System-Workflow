"""Write the Postgres DDL to schema_postgres.sql (for reading, or for a DBA)."""
from pathlib import Path

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.models import Base

out = []
for table in Base.metadata.sorted_tables:
    out.append(str(CreateTable(table).compile(dialect=postgresql.dialect())).strip() + ";")
    for idx in table.indexes:
        out.append(str(CreateIndex(idx).compile(dialect=postgresql.dialect())).strip() + ";")
path = Path(__file__).resolve().parents[1] / "schema_postgres.sql"
path.write_text("-- Generated from app/models.py by scripts/export_schema.py\n\n" + "\n\n".join(out) + "\n", encoding="utf-8")
print(f"wrote {path}")
