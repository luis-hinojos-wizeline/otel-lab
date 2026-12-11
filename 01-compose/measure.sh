#!/usr/bin/env bash
# File: 01-compose/measure.sh
# usage: ./measure.sh 60 'otelcol_(receiver_accepted|exporter_sent)_(spans|log_records)'
SECS=${1:-60}; PATTERN=${2:-'otelcol_(receiver_accepted|exporter_sent|processor_(incoming|outgoing)_items)'}
snap() { curl -s localhost:8888/metrics | grep -E "^($PATTERN)" | sort; }
snap > /tmp/m0; sleep "$SECS"; snap > /tmp/m1
join -j1 <(awk '{print $1" "$2}' /tmp/m0) <(awk '{print $1" "$2}' /tmp/m1) \
  | awk -v s="$SECS" '{d=$3-$2; if (d>0) printf "%-110s %10.0f  (%.1f/s)\n", $1, d, d/s}'
