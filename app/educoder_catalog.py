#!/usr/bin/env python3
"""Read-only catalog scan for the pilot (P2, server-side).

Builds the P0 catalog shape (courses -> homeworks -> tasks) from a
live source. Task enumeration follows the platform pointer, exactly
like the blueforst plugin's ``inspect``:

* one homework's entry point is its myshixun ``game_identifier``
  (read-only GET /myshixuns/{id}.json -- this call does not open
  anything, it only reads the pointer);
* from the pointer, walk ``prev_game`` links back to the first task,
  then walk ``next_game`` links forward, collecting one adapter row
  per task. A visited set stops loops; ``max_tasks`` bounds the walk.

A homework that was never opened has no pointer: its tasks cannot
be listed without opening it, so it contributes no task rows (the
panel still shows its homework-level counts). That is reported, not
guessed.

The scanner only reads. It never saves code, never evaluates, never
enqueues. Each scanned task also seeds the source's per-task context
cache, which ``get_task`` / ``save_code`` / ``start_evaluation`` /
``read_score`` need later.
"""

from __future__ import annotations

MAX_TASKS_PER_HOMEWORK = 1000


def scan_homework_tasks(source, course_id, homework_row, *, max_tasks=MAX_TASKS_PER_HOMEWORK):
    """Scan one homework's tasks. Returns a list of adapter rows."""
    homework_id = str(homework_row.get("homework_id", ""))
    pointer = source.get_homework_pointer(homework_row)
    if not pointer:
        return []
    # Walk prev_game back to the first task.
    first = str(pointer)
    visited = set()
    while True:
        raw = source._raw_detail(first, int(homework_id))
        prev = raw.get("prev_game")
        if not prev or str(prev) in visited or str(prev) == first:
            break
        visited.add(first)
        first = str(prev)
    # Walk next_game forward, collecting rows.
    rows = []
    current = first
    visited = set()
    while current and len(rows) < max_tasks and current not in visited:
        visited.add(current)
        detail = source._detail(current, int(homework_id))
        raw = source._raw_detail(current, int(homework_id))
        source.cache_task_context(current, detail, raw, course_id, homework_id)
        row = source.get_task(current)
        row["deadline"] = homework_row.get("end_time", "") or ""
        rows.append(row)
        nxt = raw.get("next_game")
        current = str(nxt) if nxt else ""
    return rows


def scan_catalog(source, account, *, max_tasks_per_homework=MAX_TASKS_PER_HOMEWORK):
    """Scan all courses/homeworks/tasks for one account.

    Returns (catalog, report) where catalog is the P0 shape and
    report counts scanned rows plus homeworks without a pointer.
    """
    catalog = []
    scanned_tasks = 0
    unopened = []
    for course in source.list_courses(account):
        course_id = str(course.get("course_id", ""))
        homeworks = []
        for homework in source.list_homeworks(course_id):
            tasks = scan_homework_tasks(
                source, course_id, homework,
                max_tasks=max_tasks_per_homework)
            if not tasks and not homework.get("myshixun_identifier"):
                unopened.append({
                    "course_id": course_id,
                    "homework_id": str(homework.get("homework_id", "")),
                    "name": homework.get("name", ""),
                })
            scanned_tasks += len(tasks)
            homeworks.append(dict(homework, tasks=tasks))
        catalog.append(dict(course, homeworks=homeworks))
    return catalog, {
        "courses": len(catalog),
        "homeworks": sum(len(course["homeworks"]) for course in catalog),
        "tasks": scanned_tasks,
        "unopened_homeworks": unopened,
    }
