"""Activate a staged Fluidd UI and its bridge together, retaining the previous pair until verified."""
import argparse
import errno
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import configure_device
import configure_update_manager
import download_build


def restart(service):
    subprocess.run(['/etc/init.d/' + service, 'restart'], check=True)


def verify_started(web):
    # The port can open before Moonraker has initialized its components.
    deadline = time.monotonic() + 60
    while True:
        try:
            configure_device.verify_live(web)
            return
        except (OSError, KeyError, ValueError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


def backup_factory(web, factory):
    """Preserve a factory web root, including a read-only OpenWrt lower layer."""
    try:
        web.rename(factory)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV or not web.is_dir() or web.is_mount():
            raise

    # OverlayFS can reject directory renames even between siblings. Publish
    # only a complete upper-layer backup so a failed copy cannot block retry.
    with tempfile.TemporaryDirectory(prefix='.fluidd-backup-', dir=web.parent) as tmp:
        staged = Path(tmp) / 'factory'
        shutil.copytree(web, staged, symlinks=True)
        staged.rename(factory)

    try:
        shutil.rmtree(web)
    except BaseException:
        # A partial removal may leave lower-layer files and symlinks in place.
        # Restore only missing entries. Keep the backup if recovery itself fails.
        def keep_existing(directory, names):
            dest = web / Path(directory).relative_to(factory)
            return [name for name in names if (dest / name).is_symlink()
                    or ((dest / name).exists() and not (dest / name).is_dir())]

        shutil.copytree(factory, web, symlinks=True, dirs_exist_ok=True, ignore=keep_existing)
        shutil.rmtree(factory)
        raise


def activate(home, web, stage, build, skip_camera, local_archive):
    ui = home / 'fluidd'
    factory = web.with_name('fluidd.before-k2-cards')
    first = home / 'fluidd.before-k2-cards'
    moonraker = home / 'moonraker'
    config = home / 'printer_data/config'
    updater = config / 'updates/fluidd.cfg'
    main = (config / 'moonraker.conf').resolve()
    if build is None and not local_archive:
        download_build.check_replacement(web, stage)
    if build is not None and not download_build.check_installed(build, stage):
        raise ValueError('Staged UI does not match the pinned test build')
    if ui.is_symlink() or (ui.exists() and not ui.is_dir()):
        raise ValueError('Unexpected Fluidd home directory')
    old_link = os.readlink(web) if web.is_symlink() else None
    if old_link is None and web.exists() and (factory.exists() or factory.is_symlink()):
        raise ValueError('Existing factory Fluidd backup requires review')
    if ui.exists() and not first.exists() and not first.is_symlink():
        shutil.copytree(ui, first, symlinks=True)

    # Keep recovery files outside the shell's staging cleanup in case recovery fails.
    recovery = Path(tempfile.mkdtemp(prefix='fluidd-recovery-', dir=home))
    previous = recovery / 'previous'
    saved = {}
    changes_started = False
    linked = moved_factory = activated = services_touched = False
    try:
        for path in (main, updater, config / 'k2_device.conf',
                     moonraker / 'moonraker/components/k2_device.py'):
            if path.is_symlink():
                raise ValueError('Unexpected managed file link: ' + str(path))
            backup = recovery / path.name
            if path.exists():
                shutil.copy2(path, backup)
            saved[path] = backup
        changes_started = True
        configure_device.configure(moonraker, config)
        configure_update_manager.configure(build, updater, stage)
        include = '[include updates/fluidd.cfg]'
        contents = main.read_text(encoding='utf-8')
        if include not in (line.strip() for line in contents.splitlines()):
            configure_device.atomic_write(main, contents.rstrip() + '\n\n' + include + '\n')
        configure_device.verify(moonraker, config)
        if ui.exists():
            ui.rename(previous)
        stage.rename(ui)
        activated = True
        if old_link is None and web.exists():
            backup_factory(web, factory)
            moved_factory = True
        if old_link is not None and web.resolve() != ui.resolve():
            web.unlink()
        if not web.is_symlink():
            web.symlink_to(ui, target_is_directory=True)
            linked = True
        services_touched = True
        restart('nginx')
        if not skip_camera:
            time.sleep(5)
            subprocess.run([sys.executable, str(Path(__file__).with_name('create_camera.py'))],
                           check=True)
        restart('moonraker')
        verify_started(web)
    except BaseException:
        if not changes_started:
            shutil.rmtree(recovery)
            raise
        print('Fluidd activation failed. Restoring previous files from', recovery, file=sys.stderr)
        if linked:
            web.unlink()
        if moved_factory:
            factory.rename(web)
        if old_link is not None and not web.is_symlink():
            web.symlink_to(old_link, target_is_directory=True)
        if activated:
            ui.rename(stage)
        if previous.exists():
            previous.rename(ui)
        for path, backup in saved.items():
            if backup.exists():
                shutil.copy2(backup, path)
            else:
                path.unlink(missing_ok=True)
        if services_touched:
            for service in ('nginx', 'moonraker'):
                try:
                    restart(service)
                except (OSError, subprocess.CalledProcessError) as exc:
                    print('Recovery restart failed:', exc, file=sys.stderr)
        shutil.rmtree(recovery)
        raise
    shutil.rmtree(recovery)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', type=Path)
    parser.add_argument('--nocam', action='store_true')
    parser.add_argument('--local-archive', action='store_true')
    args = parser.parse_args()
    activate(Path.home(), Path('/usr/share/fluidd'), args.stage,
             download_build.configured_build(), args.nocam, args.local_archive)
