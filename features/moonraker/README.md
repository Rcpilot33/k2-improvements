# Moonraker

Replaces the limited factory Moonraker installation with the K2-compatible
build used by this project.

Benefits include:

- log rotation for manageable `klippy.log` and `moonraker.log` files;
- service control through Fluidd;
- Home Assistant compatibility; and
- support for integrations such as [SimplyPrint](https://simplyprint.io/).

The installer creates a dedicated virtual environment, updates the service
configuration, and preserves the K2-specific service integrations.

During a full install, pip stages temporary files in `/mnt/UDISK/tmp` and
skips its download and wheel caches. It discards the verbose pip file log
while keeping normal installer output and errors visible. This avoids filling
the printer's RAM-backed `/tmp` without editing `pip.conf` or removing existing
files. **Update installer / apply updates** brings in this behavior for future
installs. Service restoration and source-only updates skip pip.

## Maintained K2 source

New installs use `https://github.com/Rcpilot33/moonraker.git`, branch `k2`.
Do not use upstream `master` on a K2: the K2 compatibility changes are retained
in the maintained fork. Jacob's contributions and upstream history remain intact.

Existing installations receive the **Moonraker maintained K2 fork** recommended
update. Apply only while idle. It checks for a recognized origin, clean `k2`
checkout, fast-forward ancestry, and matching fork updater metadata. Unknown,
modified, detached or diverged checkouts are left alone. Dependency/install-script
changes require a full installation instead of this source-only migration.

The migration backs up Git configuration and records old/new commits beneath
`~/.k2-improvements/repository-recovery/moonraker-source-*`. It preserves
`moonraker.conf`, includes, database, virtualenv and Klipper configuration. Only
Moonraker is restarted when this update is applied alone; no Klipper firmware
restart is requested. Never apply maintenance during a print.

The fork must first publish its matching `common.py` updater defaults: origin
`https://github.com/Rcpilot33/moonraker.git`, primary branch `k2`, channel `dev`.
The installer refuses migration if these are missing, so update/recovery cannot
silently point back to upstream master. `dev` follows this compatibility branch;
it does not select upstream's development branch. This change does not pull
future changes from Jacob automatically or replace any printer firmware.

## Dashboard subscriptions

The K2 build keeps Klipper's configuration and parsed settings in memory for
one Klipper connection. Warnings, pending saves and CFS status remain live.
If startup misses the snapshot, a full dashboard response can supply it.
Moonraker also retries after five seconds, doubling the delay up to five
minutes. It skips extra queries while printing or servicing a subscription.
Disconnecting a dashboard releases fields that no remaining client needs.

Publish the matching Moonraker `k2` revision before the installer update.
Fresh installations check the subscription version in that revision.
Existing managed installations receive `moonraker-dashboard-subscriptions-v1`
through **Update installer / apply updates**, including printers that already
completed the fork migration. A modified checkout must be reconciled before
updating. A failed refresh or restart leaves the update pending.

## G-code metadata queue

If metadata becomes current while a file waits in the queue, Moonraker
removes that request before waking its waiters so the next file can run.
Publish the Moonraker `k2` fix first. Fresh installs and upgrades check for
`K2_METADATA_QUEUE_VERSION` in the selected Git revision.

Existing managed installations receive `moonraker-metadata-queue-v1` through
**Update installer / apply updates**, even after both earlier Moonraker
updates. This update keeps the configuration and Python environment intact.
It restarts only Moonraker and stays pending if the restart or verification fails.

Local checks: `python -m unittest discover -s features/moonraker -p 'test_*.py'`.
