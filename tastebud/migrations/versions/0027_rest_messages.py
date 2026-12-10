"""rest messages: the headings and messages timed mode's "Time's up" screen picks from

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-11 15:00:00.000000
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

# The ones the app shipped with (v0.1.51). Super admins edit them on the admin page.
DEFAULTS = [
    ("Time's up", "Tastebud is resting. Go and cook something!"),
    ("That's a wrap", "The feed's having a lie-down. Your kitchen isn't."),
    ("Pens down", "Time to stop watching and start chopping."),
    ("Kitchen's open", "You've seen enough recipes for now. Go make one."),
    ("Screens off, stove on", "That last video won't cook itself."),
    ("Out of time", "The best recipe is the one you actually make."),
    ("Break time", "Stretch your legs. Maybe in the direction of the fridge."),
    ("Time's up", "Somewhere a pan is waiting for you."),
    ("Let it rest", "Like a good steak, Tastebud needs a rest too."),
    ("All done for now", "Go and see what's in the pantry."),
    ("Enough scrolling", "Your chopping board misses you."),
    ("Time for real food", "The videos will still be here. Dinner might not."),
    ("Step away from the feed", "Nobody ever regretted making a cuppa."),
    ("Time's up", "Pick one thing you saw and give it a go."),
    ("Resting", "Tastebud is simmering on low. Back soon."),
    ("Off you go", "Go get some fresh air. Or some fresh herbs."),
    ("That's your lot", "Have a glass of water. Chef's orders."),
    ("Last call", "The kitchen's calling, and it's not on mute."),
    ("Time to cook", "Watching someone else cook doesn't count as dinner."),
    ("Phew", "That was a lot of food. Time to digest it."),
    ("Proving", "Like good dough, you need some time to rise. Back soon."),
    ("Time's up", "Write down one recipe you want to try this week."),
    ("Taking five", "Tastebud's on a smoko. Back shortly."),
    ("Bon appetit", "Now go and make something worth watching."),
]


def upgrade() -> None:
    table = op.create_table(
        "rest_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(length=60), nullable=False),
        sa.Column("body", sa.String(length=200), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    op.bulk_insert(
        table,
        [
            {"title": title, "body": body, "sort_order": i, "created_at": now}
            for i, (title, body) in enumerate(DEFAULTS)
        ],
    )


def downgrade() -> None:
    op.drop_table("rest_messages")
