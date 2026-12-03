"""Forecast schedules table for automatic, season-aware forecast updates.

Additive only: creates the ``forecast_schedules`` table and its lookup indexes
without modifying any existing tables.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "forecast_schedules",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("workspace_id", sa.Text()),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("source_forecast_id", sa.Text()),
        sa.Column("blend_id", sa.Text()),
        sa.Column("model_source_ids", sa.JSON()),
        sa.Column("init_source", sa.Text(), nullable=False, server_default="gfs"),
        sa.Column("cadence_kind", sa.Text(), nullable=False),
        sa.Column("cadence_weekdays", sa.JSON()),
        sa.Column("lead_day", sa.Integer(), nullable=False, server_default="45"),
        sa.Column("season_window_json", sa.JSON()),
        sa.Column("season_year", sa.Integer()),
        sa.Column("start_date", sa.Text(), nullable=False),
        sa.Column("end_date", sa.Text()),
        sa.Column("params_json", sa.JSON(), nullable=False),
        sa.Column("next_issue_date", sa.Text()),
        sa.Column("next_due_at", sa.Text()),
        sa.Column("active_job_id", sa.Text()),
        # Lease a fire holds while it submits, so two processes never submit the same slot.
        sa.Column("claimed_at", sa.Text()),
        sa.Column("last_job_id", sa.Text()),
        sa.Column("last_run_issue_date", sa.Text()),
        sa.Column("last_checked_at", sa.Text()),
        sa.Column("waiting_since", sa.Text()),
        sa.Column("waiting_reason", sa.Text()),
        sa.Column("last_error", sa.Text()),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_index("ix_forecast_schedules_user", "forecast_schedules", ["user_id"])
    op.create_index("ix_forecast_schedules_workspace", "forecast_schedules", ["workspace_id"])
    op.create_index("ix_forecast_schedules_due", "forecast_schedules", ["status", "next_due_at"])


def downgrade() -> None:
    op.drop_index("ix_forecast_schedules_due", table_name="forecast_schedules")
    op.drop_index("ix_forecast_schedules_workspace", table_name="forecast_schedules")
    op.drop_index("ix_forecast_schedules_user", table_name="forecast_schedules")
    op.drop_table("forecast_schedules")
