# Memory diagnostics

This optional recorder tracks short-lived Klippy children and camera helpers
alongside the supply of contiguous memory. It works with stock probes and
Cartographer. It does not change memory policy, camera settings or motion.

Install **memory-diagnostics** from the individual component menu while idle.
Existing installations receive the refresh through **Update installer / apply
updates**. Both paths require a protected Klippy code restart.

The log is on UDISK.

```text
/mnt/UDISK/printer_data/logs/memory-diagnostics.log
```

By default the log rotates at 2 MiB and retains three backups. Uninstalling
keeps the logs. After a failure, save all four files before a power cycle,
along with the kernel OOM report, Klippy and Moonraker logs.

## Reading a run

- Regular snapshots default to every 10 seconds. Once per minute and on
  observed print state changes they include the largest processes and the
  Normal zone's free lists by migration type.
- A single background worker samples free lists about every 250 ms and checks
  for new PIDs about every 500 ms. It follows direct Klippy children and
  `capture`, `ai_capture` and `ffmpeg`. For the first 30 seconds of an observed
  task it targets 100 ms free-list and task samples. It backs off under load.
  Fast readings stay in memory. Only summaries and events go to disk.
- Match `reason=start`, `exit` and `recovery` by PID, start ticks, name and
  first-seen time within a boot. Exit means the observed identity disappeared.
  Compare `pre_cap16` from up to two seconds earlier with `low_cap16` and
  `cap16` around 10, 60 and 300 seconds after exit. Check `elapsed_s` for delays.
  A restart ends pending observations.
- `reason=drop` flags a fall by at least half from 32 or more pieces, or a
  fall to zero. Alerts are rate limited for 10 seconds, with a separate first
  zero alert. If no worker is being tracked, follow-ups start at the drop.
  PID 0 on these lines identifies a system event. `watched` lists concurrent
  tasks as name[pid]@start_ticks:peak_RSS_KiB.
- `cap16` counts potential 16 KiB pieces in the Normal zone. One 32 KiB block
  counts as two. `gt16` counts blocks strictly larger than 16 KiB. Compare
  similar `buddy_kb` totals. An increase after cache reclaim alone cannot
  establish better contiguity. Allocation restrictions still apply.
- Memory sizes are KiB. RSS can double-count shared pages. Use peak private
  memory and proportional set size (PSS) when available from smaps_rollup.
  `peak_anon_kb` is system-wide. Missing counters are -1. Compare changes in
  cumulative vmstat counters within one boot. Timestamps ending in `_at`
  use monotonic seconds like `uptime`.

The recorder samples activity and cannot prove allocation ownership. Short
tasks and dips can fall between polls. Check `max_gap_ms`, `samples`, `zeros`
and `skipped`. Work is limited to 32 candidate PIDs per scan, eight active
tasks and eight pending recovery sequences. Older pending sequences can be
evicted. Sampling and writing use some CPU and memory inside Klippy.
