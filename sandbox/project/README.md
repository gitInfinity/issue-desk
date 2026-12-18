# taskpad

A tiny to-do list for the terminal.

```
python -m taskpad add "Send report" --due 2026-12-20
python -m taskpad list
python -m taskpad list --due-by 2026-12-20
python -m taskpad done 1
```

`--due-by` lists tasks due on or before the date: the date itself is included. Tasks without a due date
are left out.
