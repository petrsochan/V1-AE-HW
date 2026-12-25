"""PostToolUse / PostToolUseFailure hook: zapíše každé volání nástroje do logs/tool_calls.jsonl."""

from _common import log_event, read_input


def main() -> None:
    data = read_input()
    failed = data.get("hook_event_name") == "PostToolUseFailure"
    log_event(data, "error" if failed else "ok", data.get("error") if failed else None)


if __name__ == "__main__":
    main()
