from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)
async_session_maker = AsyncSessionLocal


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def ensure_roadmap_exam_schema() -> None:
    """Idempotently ensures Roadmap Final Assessment, Remediation, User Avatar, and Flashcard Deck columns exist in PostgreSQL."""
    async with engine.connect() as conn:
        check_res = await conn.execute(
            text(
                "SELECT table_name, column_name, is_nullable "
                "FROM information_schema.columns "
                "WHERE table_name IN ('users', 'roadmaps', 'quizzes', 'quiz_questions', 'flashcard_decks')"
            )
        )
        rows = check_res.fetchall()
        existing = {(row[0], row[1]) for row in rows}
        deck_subject_nullable = any(
            row[0] == "flashcard_decks"
            and row[1] == "subject_id"
            and row[2] == "YES"
            for row in rows
        )

    required = {
        ("users", "avatar_url"),
        ("users", "current_streak"),
        ("users", "longest_streak"),
        ("users", "total_checkin_days"),
        ("users", "last_checkin_date"),
        ("users", "equipped_milestone"),
        ("roadmaps", "exam_status"),
        ("roadmaps", "latest_exam_score"),
        ("roadmaps", "iteration"),
        ("roadmaps", "parent_roadmap_id"),
        ("roadmaps", "weak_topics"),
        ("quizzes", "roadmap_id"),
        ("quiz_questions", "source_document_id"),
        ("quiz_questions", "source_document_title"),
    }
    if not (required.issubset(existing) and deck_subject_nullable):
        ddl_statements = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_url TEXT NULL;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS current_streak INTEGER NOT NULL DEFAULT 0;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS longest_streak INTEGER NOT NULL DEFAULT 0;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS total_checkin_days INTEGER NOT NULL DEFAULT 0;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_checkin_date DATE NULL;",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS equipped_milestone INTEGER NULL;",
            "ALTER TABLE roadmaps ADD COLUMN IF NOT EXISTS exam_status VARCHAR(20) NOT NULL DEFAULT 'locked';",
            "ALTER TABLE roadmaps ADD COLUMN IF NOT EXISTS latest_exam_score DOUBLE PRECISION NULL;",
            "ALTER TABLE roadmaps ADD COLUMN IF NOT EXISTS iteration INTEGER NOT NULL DEFAULT 1;",
            "ALTER TABLE roadmaps ADD COLUMN IF NOT EXISTS parent_roadmap_id UUID NULL REFERENCES roadmaps(id) ON DELETE SET NULL;",
            "ALTER TABLE roadmaps ADD COLUMN IF NOT EXISTS weak_topics JSONB NOT NULL DEFAULT '[]'::jsonb;",
            "ALTER TABLE quizzes ALTER COLUMN document_id DROP NOT NULL;",
            "ALTER TABLE quizzes ADD COLUMN IF NOT EXISTS roadmap_id UUID NULL REFERENCES roadmaps(id) ON DELETE CASCADE;",
            "CREATE INDEX IF NOT EXISTS ix_quizzes_roadmap_id ON quizzes (roadmap_id);",
            "ALTER TABLE quiz_questions ADD COLUMN IF NOT EXISTS source_document_id UUID NULL;",
            "ALTER TABLE quiz_questions ADD COLUMN IF NOT EXISTS source_document_title VARCHAR(255) NULL;",
            "ALTER TABLE flashcard_decks ALTER COLUMN subject_id DROP NOT NULL;",
        ]
        async with engine.begin() as conn:
            for stmt in ddl_statements:
                await conn.execute(text(stmt))

    # Idempotently promote the earliest user to admin if no admin account exists yet
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_token_usage_user_created "
                "ON token_usage_logs (user_id, created_at);"
            )
        )
        await conn.execute(
            text(
                "UPDATE users "
                "SET role = 'admin' "
                "WHERE id = (SELECT id FROM users ORDER BY created_at ASC LIMIT 1) "
                "AND NOT EXISTS (SELECT 1 FROM users WHERE role = 'admin');"
            )
        )
