# Host units

The lab runs beside production on the same host, so anything that decides whether the lab may start
heavy work has to live on the host, outside the containers.

## `ve-visual-resource-status`

`scripts/publish_visual_resource_status.py` writes `visual-resource/status.json`, the file the API's
resource gate reads (`VE_VISUAL_RESOURCE_STATUS_FILE`). The document's `production_busy` key is what
the gate acts on, and the `production` block beside it is the evidence: the sampled CPU share, the
thresholds, the containers that were read and any that could not be. The document says whether the
production containers are working, and carries the host's memory, disk and pressure figures. The gate refuses
to start visual asset work when the file is missing, unreadable, older than
`VE_VISUAL_RESOURCE_STATUS_MAX_AGE_SECONDS` (300 by default) or says production is busy.

Production activity is measured from the CPU accounting of the `video-engines-prod-*` containers'
cgroups, sampled over two seconds. Idle production on the Dell host stays between five and thirty
percent of one core; a render takes whole cores, so the default threshold is 75 percent of a core,
with CPU pressure above 50 percent as a second signal. When the measurement fails, the published
status says busy: a lab that cannot tell must keep out of the way.

Install on the host that runs both stacks:

```bash
sudo install -m 0644 ve-visual-resource-status.service ve-visual-resource-status.timer \
  /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ve-visual-resource-status.timer
systemctl list-timers ve-visual-resource-status.timer
```

Check the published document and its age, which is what the gate looks at:

```bash
sudo -u mahyuddin python3 /srv/video.udienz.web.id/preprod/repo/scripts/publish_visual_resource_status.py \
  --status-file /srv/video.udienz.web.id/preprod/data/visual-resource/status.json
stat -c '%y %n' /srv/video.udienz.web.id/preprod/data/visual-resource/status.json
```

The service runs as `mahyuddin` because it calls the docker CLI to map container ids to names; it
reads only cgroup accounting and `/proc`, writes only the status file, and touches neither
production nor its database.

The lab mounts the directory read-only (`compose.visual-lab.yaml`), so the container cannot change
what the host published.
