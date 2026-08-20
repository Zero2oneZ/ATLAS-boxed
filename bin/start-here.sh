# ATLAS start-here — sourced from ~/.bashrc.
# Every interactive terminal lands in home base + announces itself.
export ATLAS=/data/Projects/ATLAS
case ":$PATH:" in *":$ATLAS/bin:"*) ;; *) export PATH="$ATLAS/bin:$PATH";; esac

case $- in
  *i*)  # interactive shells only
    export ATLAS_TTY="$(tty 2>/dev/null)"
    # land in home base unless you explicitly opted out (export ATLAS_NO_CD=1)
    [ -z "${ATLAS_NO_CD:-}" ] && [ -d "$ATLAS" ] && cd "$ATLAS"
    atlas here "shell" >/dev/null 2>&1
    # keep the self-organizing asset watcher alive (self-heals on every terminal you open)
    pgrep -f "bin/assets watch" >/dev/null 2>&1 || \
      ( nohup python3 "$ATLAS/bin/assets" watch >/dev/null 2>&1 & )
    # beam `claude` through ATLAS intake (questionnaire → name → route-or-birth) in ANY terminal.
    # `command claude` inside claude-here bypasses this function (no loop). ATLAS_NO_BEAM=1 to opt out.
    claude() {
      if [ -n "${ATLAS_NO_BEAM:-}" ]; then command claude "$@";
      else "$ATLAS/bin/claude-here" "$@"; fi
    }
    # refresh heartbeat + restamp 'doing' from each command you run
    atlas_pre() { [ -n "$BASH_COMMAND" ] && atlas doing "${BASH_COMMAND:0:60}" >/dev/null 2>&1; }
    # deregister this shell on exit
    trap 'atlas gone >/dev/null 2>&1' EXIT
    echo "── ATLAS home base · who's here ──"
    atlas who
  ;;
esac
