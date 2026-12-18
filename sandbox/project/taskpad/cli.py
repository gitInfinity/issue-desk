import argparse
from datetime import date

from taskpad import filters, store


def main() -> None:
    parser = argparse.ArgumentParser(prog="taskpad")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="add a task")
    add.add_argument("title")
    add.add_argument("--due", type=date.fromisoformat)
    show = commands.add_parser("list", help="list open tasks")
    show.add_argument("--due-by", type=date.fromisoformat)
    done = commands.add_parser("done", help="mark a task as done")
    done.add_argument("number", type=int)
    args = parser.parse_args()

    tasks = store.load()
    if args.command == "add":
        tasks.append(store.Task(args.title, args.due))
        store.save(tasks)
    elif args.command == "done":
        if not 1 <= args.number <= len(tasks):
            parser.error("no such task")
        tasks[args.number - 1].done = True
        store.save(tasks)
    else:
        shown = filters.open_only(tasks)
        if args.due_by:
            shown = filters.due_by(shown, args.due_by)
        for task in shown:
            print(
                f"{tasks.index(task) + 1}. {task.title}"
                + (f" (due {task.due})" if task.due else "")
            )
