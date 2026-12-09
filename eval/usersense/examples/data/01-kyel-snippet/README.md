# Kyel desktop recording excerpts

These are two short stretches of actual screen and accessibility capture from the simulated Kyel persona. Together they contain about 2½ minutes of activity and 1.3 MB of data. On Day 1, Kyel moves through Thunderbird’s Sent and Drafts folders and opens Calendar. On Day 2, the foreground is a note in Mousepad. [Source recording](https://huggingface.co/buckets/collaborative-agents/proactive-agent-data-engine-trajectories/tree/01-kyel)

| Clip | Source window IDs (inclusive) | Duration | Accessibility snapshots | Support labels |
| --- | --- | ---: | ---: | --- |
| [Day 1 video](simulation/day-1/session/raw/video.mp4) | `w_0023`–`w_0027` | 55.8 s | 3 | 1 positive, 4 quiet |
| [Day 2 video](simulation/day-2/session/raw/video.mp4) | `w_0048`–`w_0050` | 97.4 s | 7 | 1 positive, 2 quiet |

## Inspect a window

From the repository root, preview the second bundled Day 1 window with its last available screen frame. The command requires FFmpeg. It prints the trigger ID and frame index without printing the JPEG.

```sh
DATA=eval/usersense/examples/data
uv run --locked --project eval/usersense usersense \
  --data "$DATA" --persona 01-kyel-snippet --day day-1 --point 2 --screen --preview \
  | jq '{id, app: .payload.activity.app, frame: .payload.activity.screen.frame_index}'
```

The accessibility trees are available separately under each day's `session/derived/`. Each compressed JSON line contains one original linearized AT-SPI snapshot, including its nodes, parent links and capture bounds. For example, inspect window titles that were observable before `w_0024` closed:

```sh
DAY="$DATA/01-kyel-snippet/simulation/day-1"
CLOSE=$(jq -r 'select(.window_id == "w_0024") | .end_ns' "$DATA/01-kyel-snippet/label/day-1/labels/need_support_steps.jsonl")
zstd -dc "$DAY/session/derived/a11y_linearized.jsonl.zst" |
  jq -c --argjson close "$CLOSE" 'select(.capture_time_bounds_ns[1] < $close) |
    {snapshot_id, windows: [.nodes[] | select(.source_tag == "attributes") |
      (.text | fromjson) | select(.role == "frame" and .name != "") | .name] | unique}'
```

## Timing and coverage

Window IDs, labels and day-relative nanoseconds come from the source recording. Foreground rows include the last observation before the excerpt so the first window can recover the active app. The videos retain the original 10 fps and are downscaled to 1280 × 720. In `video_frames.parquet`, `frame_index` and `pts_ns` locate a frame in the bundled MP4, while `source_frame_index` and `source_pts_ns` locate it in the original. The session-time estimates and uncertainty bounds use the original day clock.

The excerpt includes snapshots whose capture started and finished inside the selected period. Use the capture **end** bound when joining a tree to a window. Day 2 contains partial accessibility captures, so the video can show activity beyond what the tree exposes. Workflow IDs are scoped to each day.
