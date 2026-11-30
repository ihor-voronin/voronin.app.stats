"""stats-glitchtip's own setup: glitchtip/start.sh runs it after the migrations, as the app user.

    ./manage.py shell -c "exec(open('/tmp/stats-bootstrap.py').read())"

Idempotent: on every start it makes sure of
  - the organization «voronin.app» (IP addresses scrubbed), owned by the admin from
    DJANGO_SUPERUSER_EMAIL (created just before by `createsuperuser --noinput`);
  - one project per name in STATS_GLITCHTIP_PROJECTS (space separated), each with an active
    client key and the scrubbing below.
stats-janitor reads the projects' DSNs from the database (textfile stats_glitchtip_project).
"""

import os

from django.apps import apps

# By app label, not import path: GlitchTip moves its modules around between releases.
Organization = apps.get_model("organizations_ext", "Organization")
OrganizationUser = apps.get_model("organizations_ext", "OrganizationUser")
OrganizationOwner = apps.get_model("organizations_ext", "OrganizationOwner")
Project = apps.get_model("projects", "Project")
ProjectKey = apps.get_model("projects", "ProjectKey")
Team = apps.get_model("teams", "Team")
User = apps.get_model("users", "User")

# Scrubbing before anything is stored (the brief and voronin.app.brand analytics.md: no emails,
# names, Telegram ids, texts). GlitchTip's own scrubber, off by default: on, emails too (also
# inside messages and exception values), and the keys our services use for people on top of its
# defaults (password, token, auth, session, cookie, …). Not `name`: browser and OS contexts use it.
SCRUB = {
    "enabled": True,
    "scrub_defaults": True,
    "scrub_emails": True,
    "scrub_credit_cards": True,
    "scrub_private_keys": True,
    "sensitive_keys": [
        "email", "e_mail", "username", "user_name", "full_name", "display_name", "first_name",
        "last_name", "phone", "telegram_id", "tg_id", "chat_id", "sub", "user_id", "ip_address",
        "character_name", "player_name", "riot_id", "game_name", "summoner_name",
    ],
}  # fmt: skip

user = User.objects.get(email=os.environ["DJANGO_SUPERUSER_EMAIL"])

# GlitchTip derives the slug from the name (voroninapp), so the name is the key.
org = Organization.objects.filter(name="voronin.app").order_by("id").first()
if org is None:
    org = Organization.objects.create(name="voronin.app")
if not org.scrub_ip_addresses:
    org.scrub_ip_addresses = True
    org.save(update_fields=["scrub_ip_addresses"])
member = OrganizationUser.objects.filter(organization=org, user=user).first()
if member is None:
    owner_role = max(value for value, _ in OrganizationUser._meta.get_field("role").choices)
    member = OrganizationUser.objects.create(organization=org, user=user, email=user.email, role=owner_role)
if not OrganizationOwner.objects.filter(organization=org).exists():
    OrganizationOwner.objects.create(organization=org, organization_user=member)
team, _ = Team.objects.get_or_create(organization=org, slug="voronin")

for name in os.environ.get("STATS_GLITCHTIP_PROJECTS", "").split():
    project, made = Project.objects.get_or_create(organization=org, slug=name, defaults={"name": name})
    if made:
        print(f"stats bootstrap: GlitchTip project {name} created")
    if not project.scrub_ip_addresses or project.scrub_config != SCRUB:
        project.scrub_ip_addresses = True
        project.scrub_config = SCRUB
        project.save(update_fields=["scrub_ip_addresses", "scrub_config"])
    if not project.teams.filter(pk=team.pk).exists():
        project.teams.add(team)
    if not ProjectKey.objects.filter(project=project, is_active=True).exists():
        ProjectKey.objects.create(project=project)
print(f"stats bootstrap: organization {org.slug}, projects {os.environ.get('STATS_GLITCHTIP_PROJECTS', '')}")
