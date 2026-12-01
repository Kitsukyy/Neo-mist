"""Local next-step advice from declared task metadata, never an executor."""
from collections import Counter
from dataclasses import dataclass

from mist.project_types import Priority, TaskRecord, TaskState


@dataclass(frozen=True)
class NextStep:
    task: TaskRecord | None
    counts: dict[str, int]
    eligible: int


def choose_next(tasks: tuple[TaskRecord, ...]) -> NextStep:
    candidates = tuple(task for task in tasks if task.state in (TaskState.DOING, TaskState.TODO))
    priorities = {Priority.HIGH: 0, Priority.NORMAL: 1, Priority.LOW: 2}
    chosen = min(candidates, key=lambda task: (
        task.state is not TaskState.DOING,
        priorities[task.priority],
        task.due_date is None, task.due_date or '',
        task.position, str(task.id),
    ), default=None)
    return NextStep(chosen, dict(Counter(task.state.value for task in tasks)), len(candidates))
