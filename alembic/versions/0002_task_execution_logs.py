"""Record task execution events and attempt counts.

Revision ID: 0002_task_execution_logs
Revises: 0001_create_tasks
"""

from alembic import op
import sqlalchemy as sa


revision = "0002_task_execution_logs"
down_revision = "0001_create_tasks"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tasks", sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "task_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.UUID(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("event", sa.String(80), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_task_logs_task_created", "task_logs", ["task_id", "created_at"])
    op.execute("""
        INSERT INTO task_logs (task_id, attempt, event, details, created_at)
        SELECT id, 0, 'historical_snapshot',
               json_build_object('status', lower(status::text)), updated_at
        FROM tasks
    """)


def downgrade():
    op.drop_index("ix_task_logs_task_created", table_name="task_logs")
    op.drop_table("task_logs")
    op.drop_column("tasks", "attempt_count")
