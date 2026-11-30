#!/bin/sh
# stats-glitchtip's start (→ /opt/stats/glitchtip-start.sh, deploy/compose.yml).
#
# The deploy writes its files root-only (mode 600), so this starts as root just long enough to
# hand the bootstrap to the image's own user (app), then runs everything else as app:
#   1. GlitchTip's own init (migrations, its cache table, partitions), which its start would run
#      too, but the bootstrap needs it first: so here, and the server starts with SKIP_INIT;
#   2. the admin from DJANGO_SUPERUSER_EMAIL / _PASSWORD, once (later starts: it exists);
#   3. glitchtip/bootstrap.py: organization, projects, keys, scrubbing;
#   4. GlitchTip itself: one process serving HTTP and running its task queue.
set -eu
install -m 644 -o app -g app /stats/bootstrap.py /tmp/stats-bootstrap.py

as_app() {
  setpriv --reuid=app --regid=app --init-groups "$@"
}

as_app ./manage.py init_database
as_app ./manage.py createsuperuser --noinput >/dev/null 2>&1 || true
as_app ./manage.py shell -c "exec(open('/tmp/stats-bootstrap.py').read())"
SKIP_INIT=true exec setpriv --reuid=app --regid=app --init-groups ./bin/start.sh
