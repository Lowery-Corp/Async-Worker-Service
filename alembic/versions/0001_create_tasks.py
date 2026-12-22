"""create task records

Revision ID: 0001_create_tasks
Revises:
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision="0001_create_tasks"
down_revision=None
branch_labels=None
depends_on=None
def upgrade():
    status = postgresql.ENUM("QUEUED", "RUNNING", "CANCELLATION_REQUESTED", "SUCCEEDED", "FAILED", "CANCELLED", "DISPATCH_FAILED", name="task_status", create_type=False)
    op.execute("DO $func$ BEGIN CREATE TYPE task_status AS ENUM ('QUEUED', 'RUNNING', 'CANCELLATION_REQUESTED', 'SUCCEEDED', 'FAILED', 'CANCELLED', 'DISPATCH_FAILED'); EXCEPTION WHEN duplicate_object THEN NULL; END $func$;")
    op.create_table("tasks", sa.Column("id", sa.UUID(), nullable=False), sa.Column("task_type", sa.String(120), nullable=False), sa.Column("owner_id", sa.String(120), nullable=False), sa.Column("owner_username", sa.String(255), nullable=False), sa.Column("status", status, nullable=False), sa.Column("input_data", sa.JSON(), nullable=False), sa.Column("result_data", sa.JSON()), sa.Column("error_code", sa.String(80)), sa.Column("error_message", sa.Text()), sa.Column("progress_percent", sa.Integer(), nullable=False), sa.Column("progress_message", sa.String(500)), sa.Column("progress_metadata", sa.JSON(), nullable=False), sa.Column("idempotency_key", sa.String(255)), sa.Column("celery_task_id", sa.String(255)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False), sa.Column("started_at", sa.DateTime(timezone=True)), sa.Column("finished_at", sa.DateTime(timezone=True)), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False), sa.PrimaryKeyConstraint("id"))
    op.create_index("ix_tasks_owner_created", "tasks", ["owner_id", "created_at"])
    op.create_index("ix_tasks_status_updated", "tasks", ["status", "updated_at"])
    op.create_unique_constraint("uq_tasks_owner_idempotency", "tasks", ["owner_id", "idempotency_key"])
def downgrade():
    op.drop_table("tasks")
    postgresql.ENUM(name="task_status").drop(op.get_bind(), checkfirst=True)
