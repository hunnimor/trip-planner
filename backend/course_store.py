"""Durable storage for course workflows, using PostgreSQL or local SQLite."""
import os

from sqlalchemy import JSON, Column, MetaData, String, Table, Text, delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

schema = MetaData()
users = Table("users", schema, Column("id", String(36), primary_key=True),
              Column("email", String(254), unique=True, nullable=False), Column("password", Text, nullable=False),
              Column("role", String(12), nullable=False))
evaluation_results = Table(
    "evaluation_results", schema, Column("id", String(36), primary_key=True),
    Column("owner", String(36), nullable=False, index=True), Column("state", String(12), nullable=False),
    Column("created_at", String(40), nullable=False), Column("configuration", JSON, nullable=False),
    Column("completed", JSON, nullable=False), Column("report", JSON), Column("error", Text),
)
comparisons = Table("model_comparisons", schema, Column("id", String(36), primary_key=True),
                    Column("owner", String(36), nullable=False, index=True), Column("payload", JSON, nullable=False))
review_queue = Table("uncertain_examples", schema, Column("id", String(36), primary_key=True),
                     Column("state", String(12), nullable=False), Column("payload", JSON, nullable=False))
knowledge = Table("course_knowledge", schema, Column("id", String(160), primary_key=True),
                  Column("kind", String(12), nullable=False), Column("payload", JSON, nullable=False))

reasoning_logs = Table("reasoning_logs", schema, Column("request_id", String(36), primary_key=True),
                       Column("payload", JSON, nullable=False))
llm_calls = Table("course_llm_calls", schema, Column("id", String(36), primary_key=True),
                  Column("request_id", String(36), nullable=False, index=True), Column("payload", JSON, nullable=False))


class CourseStore:
    def __init__(self, path):
        self.engine = create_async_engine(os.getenv("DATABASE_URL") or f"sqlite+aiosqlite:///{path}")

    async def initialize(self):
        async with self.engine.begin() as connection:
            await connection.run_sync(schema.create_all)

    async def one(self, table, *where):
        async with self.engine.connect() as connection:
            row = (await connection.execute(select(table).where(*where))).mappings().first()
            return dict(row) if row else None

    async def list(self, table, *where, order=None, limit=100):
        statement = select(table).where(*where)
        if order is not None:
            statement = statement.order_by(order)
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement.limit(limit))).mappings()
            return [dict(row) for row in rows]

    async def insert(self, table, **values):
        async with self.engine.begin() as connection:
            await connection.execute(insert(table).values(**values))

    async def update(self, table, *where, **values):
        async with self.engine.begin() as connection:
            result = await connection.execute(update(table).where(*where).values(**values))
            return result.rowcount

    async def decide(self, review, state, entry):
        async with self.engine.begin() as connection:
            cursor = await connection.execute(update(review_queue).where(
                review_queue.c.id == review["id"], review_queue.c.state == "pending"
            ).values(state=state))
            if cursor.rowcount != 1:
                return False
            if state == "approved":
                await connection.execute(insert(knowledge).values(id=review["id"], kind="example", payload=entry))
            return True

    async def import_catalog(self, rows):
        async with self.engine.begin() as connection:
            existing = set((await connection.execute(select(knowledge.c.id))).scalars())
            fresh = [row for row in rows if row["id"] not in existing]
            for offset in range(0, len(fresh), 200):
                await connection.execute(insert(knowledge), fresh[offset:offset + 200])
        return len(fresh)

    async def replace_knowledge(self, rows):
        async with self.engine.begin() as connection:
            for key, kind, data in rows:
                await connection.execute(delete(knowledge).where(knowledge.c.id == key))
                await connection.execute(insert(knowledge).values(id=key, kind=kind, payload=data))

    async def complete_evaluation(self, job_id, report, comparison):
        async with self.engine.begin() as connection:
            result = await connection.execute(update(evaluation_results).where(
                evaluation_results.c.id == job_id, evaluation_results.c.state == "running"
            ).values(state="complete", report=report))
            if result.rowcount and comparison:
                owner = (await connection.execute(select(evaluation_results.c.owner).where(
                    evaluation_results.c.id == job_id))).scalar_one()
                await connection.execute(insert(comparisons).values(id=job_id, owner=owner, payload=comparison))


route_batches = Table("route_batches", schema, Column("id", String(36), primary_key=True),
                      Column("owner", String(36), nullable=False), Column("state", String(12), nullable=False),
                      Column("payload", JSON))

catalog_imports = Table("catalog_imports", schema, Column("id", String(36), primary_key=True),
                        Column("owner", String(36), nullable=False), Column("state", String(12), nullable=False),
                        Column("payload", JSON))
