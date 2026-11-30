# syntax=docker/dockerfile:1
# stats:local — Grafana with this repository's dashboards, data sources and settings baked in,
# plus stats-janitor and stats-board (the same image, other entrypoints; deploy/compose.yml).

# The dashboards and the alerting are generated from grafana/dashboards.py and
# grafana/alerting.py: one source each, no hand-edited JSON.
FROM python:3.12-alpine AS dashboards
WORKDIR /src
COPY grafana/dashboards.py grafana/alerting.py ./
RUN python dashboards.py /out && python alerting.py /alerting

FROM grafana/grafana-oss:13.0.2 AS runtime
USER root
# What rarely changes comes first, so consecutive deploys share these layers (the deploy builds
# with the GitHub Actions cache): the packages, then the plugins (~200 MB, mostly the GA plugin's
# binaries for six platforms; they stay, as its signed manifest lists them all).
RUN apk add --no-cache jq python3 tzdata
# Data source plugins, in the image (not the grafana volume, which would hide a later version):
# Google Analytics 4 (community, signed) and Sentry (Grafana's own). Pinned.
ENV GF_PATHS_PLUGINS=/usr/share/grafana/stats-plugins
RUN grafana cli --pluginsDir /usr/share/grafana/stats-plugins plugins install blackcowmoo-googleanalytics-datasource 0.3.2  && grafana cli --pluginsDir /usr/share/grafana/stats-plugins plugins install grafana-sentry-datasource 2.2.12  && chown -R grafana:root /usr/share/grafana/stats-plugins  && mkdir -p /state && chown grafana:root /state
# From here on: this repository's files, a few hundred KB, whatever changed in a commit.
COPY grafana/grafana.ini /etc/grafana/grafana.ini
COPY grafana/provisioning /etc/grafana/provisioning
COPY --from=dashboards /out /etc/grafana/dashboards
COPY --from=dashboards /alerting /etc/grafana/provisioning/alerting
# The IV mark instead of Grafana's (voronin.app.brand assets/icons): tab icon and menu logo.
COPY grafana/brand/icon-192.png /usr/share/grafana/public/img/fav32.png
COPY grafana/brand/apple-touch-icon.png /usr/share/grafana/public/img/apple-touch-icon.png
COPY grafana/brand/iv-app-icon.svg /usr/share/grafana/public/img/grafana_icon.svg
# A sign-in without the admin role gets this page, not Grafana's login (deploy/site.caddy).
COPY grafana/brand/denied.html /usr/share/grafana/public/stats/denied.html
# stats-janitor and stats-board (deploy/compose.yml); the board reads the GA4/Sentry queries
# from the dashboards' module. /state above is the board's volume, created owned by grafana.
COPY --chmod=755 janitor/stats-janitor.sh /usr/local/bin/stats-janitor
COPY --chmod=755 board/stats_board.py /usr/local/bin/stats-board
COPY grafana/dashboards.py /usr/local/lib/stats/dashboards.py
COPY --chmod=755 grafana/entrypoint.sh /usr/local/bin/stats-grafana
USER grafana
ENTRYPOINT ["/usr/local/bin/stats-grafana"]
