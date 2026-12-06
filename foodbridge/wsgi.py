import fcntl
import logging
import os
import sys

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "foodbridge.settings")
application = get_wsgi_application()


def _apply_pending_migrations():
    """Apply pending Django migrations once at WSGI startup (safe across workers)."""
    if "test" in sys.argv:
        return
    logger = logging.getLogger("django")
    lock_path = "/tmp/foodbridge_migrate.lock"
    try:
        with open(lock_path, "w") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                from django.core.management import call_command
                from django.db import connections
                from django.db.migrations.executor import MigrationExecutor

                conn = connections["default"]
                executor = MigrationExecutor(conn)
                targets = executor.loader.graph.leaf_nodes()
                if executor.migration_plan(targets):
                    logger.info("Applying pending database migrations on WSGI startup...")
                    call_command("migrate", interactive=False, verbosity=1)
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    except Exception:
        logger.exception("Startup migration check failed.")


if os.environ.get("AUTO_MIGRATE_ON_START", "true").lower() in {"1", "true", "yes", "on"}:
    _apply_pending_migrations()
