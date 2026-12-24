#!/bin/sh
# Stop the bot: double-click this in Finder. It finishes the open game first; `--now` leaves at once, which can lose it.
cd "$(dirname "$0")" || exit 1
pid=$(cat games/session.lock 2>/dev/null)
case $pid in '' | *[!0-9]*) pid= ;; esac

# the lock may be left from a crash, and its number may belong to another program by now
running() {
	[ -n "$pid" ] && ps -ww -o command= -p "$pid" 2>/dev/null | grep -q "showdown-live start"
}

if ! running; then
	echo "The bot is not running."
	exit 0
fi
# a hangup asks it to finish and stop, however often it comes; a second kind of signal ends it at once (run.py)
kill -HUP "$pid"
if [ "$1" = --now ]; then
	sleep 1
	running && kill -TERM "$pid"
	echo "Stopping the bot now."
else
	echo "Stopping the bot. An open game is finished first, which can take up to 20 minutes (an hour for a best of three)."
	echo "You can close this window: the bot still stops."
fi
while running; do sleep 1; done
echo "The bot has stopped."
