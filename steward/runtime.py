"""What the background process (steward run) has running, for the panel and the other parts in the same process.
All None when Steward isn't running in this process (the steward command, tests)."""
bridge = None          # steward.bridge.service.Bridge
watchdog = None        # steward.control.watchdog.Watchdog
scheduler = None       # steward.control.scheduler.Scheduler
started_at = None      # time.time() when steward run started
stop_event = None      # threading.Event set when it is shutting down
